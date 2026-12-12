"""Read-only GLD coverage probe. No broker orders, persistent quotes or model inputs."""
import datetime as dt
import json
import math
import os
import sys
import time
from zoneinfo import ZoneInfo

import requests

NY = ZoneInfo("America/New_York")
PAPER = "https://paper-api.alpaca.markets/v2/"
DATA = "https://data.alpaca.markets/v1beta1/options/"
URL = {"contracts": PAPER + "options/contracts", "calendar": PAPER + "calendar",
       "chain": DATA + "snapshots/GLD", "bars": DATA + "bars"}
BUCKETS = ((0, "0"), (3, "1-3"), (7, "4-7"), (14, "8-14"), (30, "15-30"),
           (60, "31-60"), (90, "61-90"), (math.inf, "91+"))
FIELDS = ("oi", "oi_date", "bid", "ask", "quote_time", "trade_time", "iv",
          "gamma", "delta", "theta", "vega", "volume")


class ProbeError(Exception):
    pass


def check_access(endpoint, params, headers):
    """One GET. Return only HTTP status and fixed labels, never an exception or body."""
    try:
        response = requests.get(URL[endpoint], headers=headers, params=params,
                                timeout=(5, 20), allow_redirects=False)
    except requests.RequestException:
        return "network_error"
    code = response.status_code
    if code != 200:
        return f"http_{code}"
    try:
        payload = response.json()
    except ValueError:
        return "http_200_invalid_json"
    if endpoint == "calendar":
        rows = payload
        valid = isinstance(rows, list) and all(isinstance(r, dict) and day(r.get("date")) for r in rows)
    elif endpoint == "contracts":
        rows = payload.get("option_contracts") if isinstance(payload, dict) else None
        valid = isinstance(rows, list) and all(isinstance(r, dict) and r.get("underlying_symbol") == "GLD"
                                               for r in rows)
    else:
        rows = payload.get("snapshots") if isinstance(payload, dict) else None
        valid = isinstance(rows, dict) and all(s.startswith("GLD") and isinstance(v, dict) and v
                                               for s, v in rows.items())
    if not valid:
        return "http_200_unexpected_schema"
    return "http_200_present" if rows else "http_200_empty"


def diagnose():
    """Do not modify stored secrets or attempt a different account or key pair."""
    raw = (os.getenv("ALPACA_API_KEY", ""), os.getenv("ALPACA_SECRET_KEY", ""))
    pair = tuple(x.strip() for x in raw)
    if not all(pair):
        print("GLD_FORMAT missing_or_blank")
        return 1
    if any(not x.isascii() or not x.isprintable() or " " in x for x in pair):
        print("GLD_FORMAT embedded_whitespace_or_invalid_character")
        return 1
    if any(x[0] in ("'", '"') or x[-1] in ("'", '"') for x in pair):
        print("GLD_FORMAT stray_quotes")
        return 1
    if pair[0] == pair[1]:
        print("GLD_FORMAT duplicate_entries")
        return 1
    # A paper-style ID is just a hint. Only the server can authenticate the pair.
    print("GLD_FORMAT", "outer_whitespace_trimmed" if pair != raw else "clean",
          "paper_style" if pair[0].startswith("PK") else "unconfirmed_style")
    headers = {"APCA-API-KEY-ID": pair[0], "APCA-API-SECRET-KEY": pair[1]}
    today = dt.datetime.now(NY).date()
    dates = dict(expiration_date_gte=str(today), expiration_date_lte=str(today + dt.timedelta(days=90)),
                 limit=5)
    queries = {
        "calendar": dict(start=str(today - dt.timedelta(days=15)), end=str(today - dt.timedelta(days=1))),
        "contracts": dict(underlying_symbols="GLD", status="active", **dates),
        "chain": dict(feed="indicative", **dates),
    }
    results = []
    for endpoint, params in queries.items():
        try:
            status = check_access(endpoint, params, headers)
        except Exception:
            status = "unexpected_error"
        print("GLD_ACCESS", endpoint, status)
        results.append(status)
    return int(any(status != "http_200_present" for status in results))


def client():
    headers = {"APCA-API-KEY-ID": os.getenv("ALPACA_API_KEY"),
               "APCA-API-SECRET-KEY": os.getenv("ALPACA_SECRET_KEY")}
    if not all(headers.values()):
        raise ProbeError("missing_credentials")

    def get(endpoint, **params):
        for attempt in range(3):
            try:
                reply = requests.get(URL[endpoint], headers=headers, params=params,
                                     timeout=(5, 25), allow_redirects=False)
                if reply.status_code == 200:
                    return reply.json()
                if reply.status_code not in (429, 500, 502, 503, 504) or attempt == 2:
                    raise ProbeError(f"{endpoint}_http_{reply.status_code}")
            except (requests.RequestException, ValueError):
                if attempt == 2:
                    raise ProbeError(endpoint + "_network_or_json") from None
            time.sleep(2 ** attempt)
    return get


def pages(get, endpoint, key, kind, **params):
    seen = set()
    for _ in range(100):
        page = get(endpoint, **params)
        if (endpoint == "bars" and isinstance(page, dict) and key in page
                and page[key] is None and not page.get("next_page_token")):
            # A batch with no bars cannot establish zero daily volume.
            return
        if not isinstance(page, dict) or not isinstance(page.get(key), kind):
            raise ProbeError(endpoint + "_schema")
        yield page[key]
        token = page.get("next_page_token")
        if token is None:
            return
        if not isinstance(token, str) or not token or token in seen:
            raise ProbeError(endpoint + "_pagination")
        seen.add(token)
        params["page_token"] = token
    raise ProbeError(endpoint + "_page_limit")


def number(v, minimum=-math.inf, integer=False):
    if isinstance(v, bool):
        return None
    try:
        n = float(v)
    except (ValueError, TypeError, OverflowError):
        return None
    if math.isfinite(n) and n >= minimum and (not integer or n.is_integer()):
        return int(n) if integer else n


def day(value):
    try:
        return dt.date.fromisoformat(value)
    except (TypeError, ValueError):
        return None


def stamp(value, now):
    try:
        t = dt.datetime.fromisoformat(value.replace("Z", "+00:00"))
        if t.tzinfo and t <= now:
            return t.astimezone(NY)
    except (AttributeError, TypeError, ValueError):
        return None


def quality_counts(rows, session):
    """Dates refer to OI and quotes, not to an independently timestamped Greek."""
    def quoted(r):
        return r["quote_time"] is not None and r["quote_time"].date() == session

    def two_sided(r):
        return bool(r["bid"] and r["ask"] and r["ask"] >= r["bid"])

    def dated_inputs(r):
        return bool(r["oi_date"] == session and r["oi"] is not None and r["size"]
                    and r["gamma"] is not None and r["iv"] and two_sided(r) and quoted(r))

    aligned = [r for r in rows if dated_inputs(r)]
    two_way = [r for r in rows if two_sided(r) and quoted(r)]
    # 10% of the midpoint is solely a descriptive spread bin, not a trading rule.
    return dict(expiry_count=len({r["expiry"] for r in rows}),
                gamma_zero=sum(r["gamma"] == 0 for r in rows),
                oi_positive_any_date=sum(bool(r["oi"]) for r in rows),
                any_oi_gamma=sum(r["oi"] is not None and r["gamma"] is not None for r in rows),
                two_sided=sum(two_sided(r) for r in rows),
                two_sided_previous=len(two_way),
                crossed=sum(r["crossed"] for r in rows),
                spread_le_10pct=sum(20 * (r["ask"]-r["bid"]) <= r["ask"]+r["bid"] for r in two_way),
                dated_positive_oi=sum(bool(r["oi"]) for r in aligned),
                dated_positive_oi_gamma=sum(bool(r["oi"] and r["gamma"]) for r in aligned),
                aligned_calls=sum(r["side"] == "call" for r in aligned),
                aligned_puts=sum(r["side"] == "put" for r in aligned),
                aligned_inputs=len(aligned),
                all_fields=sum(all(r[k] is not None for k in FIELDS) for r in aligned),
                volume_positive=sum(bool(r["volume"]) for r in rows),
                traded_previous=sum(bool(r["trade_time"] and r["trade_time"].date() == session) for r in rows),
                quoted_previous_session=sum(quoted(r) for r in rows))


def collect(get, now):
    today = now.astimezone(NY).date()
    # Previous trading day, never substitute the last trade size for daily volume.
    calendar = get("calendar", start=str(today - dt.timedelta(days=15)), end=str(today - dt.timedelta(days=1)))
    session = max((day(x["date"]) for x in calendar), default=None)
    if not session or session >= today:
        raise ProbeError("calendar_invalid")
    dates = dict(expiration_date_gte=str(today), expiration_date_lte="2099-12-31", limit=1000)
    contracts, chain = {}, {}
    for batch in pages(get, "contracts", "option_contracts", list, underlying_symbols="GLD", status="active", **dates):
        for c in batch:
            symbol = c.get("symbol")
            expiry = day(c.get("expiration_date"))
            strike = number(c.get("strike_price"), 0)
            if (not isinstance(symbol, str) or not symbol.isalnum() or symbol in contracts
                    or c.get("underlying_symbol") != "GLD" or c.get("type") not in ("call", "put")
                    or not expiry or expiry < today or not strike):
                raise ProbeError("invalid_or_duplicate_contract")
            dte = (expiry - today).days
            oi_date = day(c.get("open_interest_date"))
            contracts[symbol] = dict(expiry=expiry, dte=dte, strike=strike, side=c["type"],
                bucket=next(label for upper, label in BUCKETS if dte <= upper),
                size=number(c.get("size"), 1, True), oi=number(c.get("open_interest"), 0, True),
                oi_date=oi_date if oi_date and oi_date <= today else None, volume=None)
    if not contracts:
        raise ProbeError("empty_contracts")
    chain_status = "checked"
    try:
        for batch in pages(get, "chain", "snapshots", dict, feed="indicative", **dates):
            if chain.keys() & batch.keys():
                raise ProbeError("duplicate_snapshot")
            chain.update(batch)
    except ProbeError as error:
        # Keep the independent OI census even if snapshots are unavailable.
        chain_status = str(error)
        chain.clear()
    for symbol, row in contracts.items():
        snap = chain.get(symbol) or {}
        q, greeks = snap.get("latestQuote") or {}, snap.get("greeks") or {}
        bid, ask = number(q.get("bp"), 0), number(q.get("ap"), 0)
        row["crossed"] = bid is not None and ask is not None and bid > ask
        if row["crossed"]:
            bid = ask = None
        row.update(bid=bid, ask=ask, quote_time=stamp(q.get("t"), now),
                   trade_time=stamp((snap.get("latestTrade") or {}).get("t"), now),
                   iv=number(snap.get("impliedVolatility"), 0) or None)
        for k in ("gamma", "delta", "theta", "vega"):
            row[k] = number(greeks.get(k), 0 if k in ("gamma", "vega") else -math.inf)
        if abs(row["delta"] or 0) > 1:
            row["delta"] = None
    symbols = sorted(contracts)
    volume_status = "checked"
    try:
        for i in range(0, len(symbols), 100):
            group = symbols[i:i+100]
            for batch in pages(get, "bars", "bars", dict, symbols=",".join(group), timeframe="1Day",
                               start=str(session), end=str(session) + "T23:59:59Z", limit=10000):
                for symbol, bars in batch.items():
                    if symbol not in group:
                        raise ProbeError("bar_symbol")
                    for bar in bars or []:
                        t = stamp(bar.get("t"), now)
                        if t and t.date() == session:
                            if contracts[symbol]["volume"] is not None:
                                raise ProbeError("duplicate_bar")
                            contracts[symbol]["volume"] = number(bar.get("v"), 0, True)
    except ProbeError as error:
        volume_status = str(error)
        for row in contracts.values():
            row["volume"] = None
    report = dict(source="alpaca", feed="indicative", forecast_use=False, observed_ny=str(today),
                  volume_session=str(session), volume_status=volume_status, chain_status=chain_status, contracts=len(contracts),
                  missing_snapshots=len(contracts.keys()-chain.keys()), unmatched_snapshots=len(chain.keys()-contracts.keys()),
                  expirations=len({r["expiry"] for r in contracts.values()}), buckets={})
    report["oi_days"] = {}
    report["quote_days"] = {}
    for row in contracts.values():
        if row["oi"] is not None:
            key = str(row["oi_date"] or "unknown")
            report["oi_days"][key] = report["oi_days"].get(key, 0) + 1
        if row["quote_time"]:
            key = str(row["quote_time"].date())
            report["quote_days"][key] = report["quote_days"].get(key, 0) + 1
    for field in ("oi_days", "quote_days"):
        # Bound log size without suppressing the population of older observations.
        days = report[field]
        dates = sorted((key for key in days if key != "unknown"), reverse=True)
        if len(dates) > 5:
            days["older"] = sum(days.pop(key) for key in dates[5:])
    for _, label in BUCKETS:
        rows = [r for r in contracts.values() if r["bucket"] == label]
        report["buckets"][label] = dict(count=len(rows), calls=sum(r["side"] == "call" for r in rows),
            puts=sum(r["side"] == "put" for r in rows),
            covered={k: sum(r[k] is not None for r in rows) for k in FIELDS},
            oi_previous_session=sum(r["oi_date"] == session and r["oi"] is not None for r in rows),
            matched_oi_gamma=sum(r["oi_date"] == session and r["oi"] is not None and r["gamma"] is not None
                                 for r in rows),
            positive_oi=sum(r["oi_date"] == session and bool(r["oi"]) for r in rows),
            positive_oi_with_gamma=sum(r["oi_date"] == session and bool(r["oi"]) and r["gamma"] is not None
                                       for r in rows),
            **quality_counts(rows, session))
    report["oi_and_gamma_previous_oi"] = sum(
        r["oi_date"] == session and r["oi"] is not None and r["gamma"] is not None
        for r in contracts.values())
    report["status"] = "partial" if (
        volume_status != "checked" or report["missing_snapshots"] or report["unmatched_snapshots"]
        or report["oi_and_gamma_previous_oi"] != len(contracts)
        or sum(b["all_fields"] for b in report["buckets"].values()) != len(contracts)
    ) else "fields_present"
    return contracts, report


def main():
    try:
        _, summary = collect(client(), dt.datetime.now(dt.timezone.utc))
        buckets = summary.pop("buckets")
        print("GLD_SUMMARY", json.dumps(summary, sort_keys=True))
        for label, stats in buckets.items():
            print("GLD_COVERAGE", json.dumps(dict(dte=label, **stats), sort_keys=True))
        return int(not summary["oi_and_gamma_previous_oi"] or summary["volume_status"] != "checked")
    except ProbeError as error:
        print("probe_failed", str(error))
    except Exception:
        print("probe_failed invalid_payload_or_runtime")
    return 1


if __name__ == "__main__":
    if sys.argv[1:] == ["--diagnose"]:
        raise SystemExit(diagnose())
    if sys.argv[1:]:
        raise SystemExit("unknown mode")
    raise SystemExit(main())
