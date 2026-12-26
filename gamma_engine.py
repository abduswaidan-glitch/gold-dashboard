"""GLD research engine. Only aggregate outputs are persisted."""

import datetime as dt
import math
import os
import time
from collections import Counter
from zoneinfo import ZoneInfo

import requests

import gamma_math as gm

NY = ZoneInfo("America/New_York")
PAPER = "https://paper-api.alpaca.markets/v2/"
DATA = "https://data.alpaca.markets/v1beta1/options/"
URL = {
    "contracts": PAPER + "options/contracts",
    "calendar": PAPER + "calendar",
    "chain": DATA + "snapshots/GLD",
    "bars": DATA + "bars",
}


class ProbeError(Exception):
    pass


def client():
    headers = {
        "APCA-API-KEY-ID": os.getenv("ALPACA_API_KEY"),
        "APCA-API-SECRET-KEY": os.getenv("ALPACA_SECRET_KEY"),
    }
    if not all(headers.values()):
        raise ProbeError("missing_credentials")

    def get(endpoint, **params):
        for attempt in range(3):
            try:
                reply = requests.get(
                    URL[endpoint],
                    headers=headers,
                    params=params,
                    timeout=(5, 25),
                    allow_redirects=False,
                )
                if reply.status_code == 200:
                    return reply.json()
                if reply.status_code not in (429, 500, 502, 503, 504) or attempt == 2:
                    raise ProbeError(f"{endpoint}_http_{reply.status_code}")
            except (requests.RequestException, ValueError):
                if attempt == 2:
                    raise ProbeError(endpoint + "_network_or_json") from None
            time.sleep(2**attempt)

    return get


def pages(get, endpoint, key, kind, **params):
    seen = set()
    for _ in range(100):
        page = get(endpoint, **params)
        if (
            endpoint == "bars"
            and isinstance(page, dict)
            and key in page
            and page[key] is None
            and not page.get("next_page_token")
        ):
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


OCC = "https://marketdata.theocc.com/series-search?symbolType=U&symbol=GLD"


def parse_occ(body, today):
    if "Series Search Results for GLD" not in body or "Open Interest" not in body:
        raise ProbeError("occ_header")
    out = {}
    for line in body.splitlines():
        p = line.split()
        if not p or p[0] != "GLD":
            continue
        if (
            len(p) != 11
            or p[6:8] != ["C", "P"]
            or len(p[5]) != 3
            or not all(v.isdigit() for v in p[1:6] + p[8:10])
        ):
            raise ProbeError("occ_row")
        expiry = dt.date(*map(int, p[1:4]))
        if expiry < today:
            continue
        for side, oi in zip("CP", p[8:10]):
            key = f"GLD{expiry:%y%m%d}{side}{int(p[4] + p[5]):08d}"
            if key in out:
                raise ProbeError("duplicate_occ")
            out[key] = int(oi)
    if not out:
        raise ProbeError("occ_empty")
    return out


URL["spot"] = "https://data.alpaca.markets/v2/stocks/GLD/quotes/latest"
UTC = dt.UTC


def collect(today, feed):
    get = client()
    sessions = get(
        "calendar",
        start=str(today - dt.timedelta(days=16)),
        end=str(today + dt.timedelta(days=15)),
    )
    calendar = {day(x["date"]): dt.time.fromisoformat(x["close"]) for x in sessions}
    previous = max(d for d in calendar if d < today)
    response = requests.get(OCC, timeout=(6, 30), allow_redirects=False)
    if response.status_code != 200:
        raise ProbeError("occ_unavailable")
    occ = parse_occ(response.text, today)
    chain = {}
    for part in pages(
        get,
        "chain",
        "snapshots",
        dict,
        feed=feed,
        limit=1000,
        expiration_date_gte=str(today),
        expiration_date_lte="2099-12-31",
    ):
        if part.keys() & chain.keys():
            raise ProbeError("duplicate_quote")
        chain.update(part)
    spot = get("spot", feed="sip" if feed == "opra" else "iex")["quote"]
    return calendar, previous, occ, chain, spot


def midpoint(quote):
    b, a = number(quote.get("bp"), 0), number(quote.get("ap"), 0)
    if b and a and b <= a:
        return (a + b) / 2, (a - b) * 2 / (a + b)
    return None, None


def analyze(inputs, now, feed, rate, gc, trad):
    calendar, prev, occ, chain, spot = inputs
    ny = now.astimezone(NY)
    today = ny.date()
    s, spread = midpoint(spot)
    st = stamp(spot.get("t"), now)
    if not s or not st or spread > 0.01:
        raise ProbeError("invalid_spot")
    rd, effr = rate
    if not day(rd) or not 0 <= (today - day(rd)).days <= 7 or not -5 < float(effr) < 30:
        raise ProbeError("rate_unavailable")
    r = math.log1p(float(effr) / 100 / 360) * 365
    gt = stamp(gc.get("time"), now)
    age = lambda t: (now - t.astimezone(UTC)).total_seconds() if t else None
    ratio = None
    reasons = ["occ_session_unverified", "dealer_inventory_unknown"]
    if feed != "opra":
        reasons.append("indicative")
    if today not in calendar or age(st) > 300:
        reasons.append("spot_old")
    if (
        gt
        and age(gt) <= 300
        and age(st) <= 300
        and abs(age(gt) - age(st)) <= 60
        and number(gc.get("price"), 0)
    ):
        ratio = float(gc["price"]) / s
    else:
        reasons.append("gc_unsynced")
    counts = Counter()
    groups = {"all": [], "near": []}
    missing = {}  # open interest with no usable quote, by group: unknown, not zero
    totals = Counter()
    for symbol, oi in occ.items():
        if not oi:
            continue
        expiry = dt.date(2000 + int(symbol[3:5]), int(symbol[5:7]), int(symbol[7:9]))
        days = (expiry - today).days
        # GLD trades until 16:15 normally. Use the regular close as a conservative
        # expiry cutoff; never extrapolate a same-day series past that time.
        end = dt.datetime.combine(expiry, calendar.get(expiry, dt.time(16)), NY)
        t = (end.astimezone(UTC) - now.astimezone(UTC)).total_seconds() / (365 * 86400)
        if t <= 0:
            continue
        keys = ["all", gm.bucket(days)] + (["near"] if days <= 14 else [])
        for key in keys:
            totals[key] += oi
            groups.setdefault(key, [])
        snap = chain.get(symbol) or {}
        quote = snap.get("latestQuote") or {}
        qt = stamp(quote.get("t"), now)
        mid, width = midpoint(quote)
        k, side = int(symbol[10:]) / 1000, symbol[9]
        why = (
            "unknown_calendar"  # a near expiry on no known session: its open interest is unknown, not absent
            if days <= 14 and expiry not in calendar
            else "no_sync"
            if not mid
            or not qt
            or age(qt) > 300
            or age(st) > 300
            or abs(age(qt) - age(st)) > 60
            else "wide"
            if width > 0.20
            else None
        )
        iv = None if why else gm.implied(mid, s, k, t, r, 0, side)
        if iv is None:
            counts[why or "iv_unavailable"] += 1
            for key in keys:
                missing.setdefault(key, []).append(dict(k=k, t=t, oi=oi, side=side, days=days))
            continue
        row = dict(
            k=k,
            t=t,
            iv=iv,
            oi=oi,
            side=side,
            days=days,
            mid=mid,
            **gm.greeks(s, k, t, iv, r, 0, side),
        )
        vendor = number((snap.get("greeks") or {}).get("gamma"), 0)
        if vendor is not None:
            counts["gamma_pairs"] += 1
            if abs(vendor - row["gamma"]) > 0.1 * max(row["gamma"], 1e-8):
                counts["gamma_disagreement"] += 1
        for key in keys:
            groups[key].append(row)
    summary = {}
    for key, rows in groups.items():
        used = sum(x["oi"] for x in rows)
        values = gm.summarize(rows, s, r, 0)
        summary[key] = dict(
            contracts=len(rows),
            oi=totals[key],
            used=used,
            coverage=used / totals[key] if totals[key] else None,
            values=values,
            # beside the values, not inside them: history() and the report read `values` only
            robust=gm.robustness(rows, missing.get(key, []), s, r, 0, values) if values else None,
        )
    if not groups["near"] or summary["near"]["coverage"] < 0.9:
        reasons.append("thin_near")
    if totals["0"] and (summary["0"]["coverage"] or 0) < 0.9:
        reasons.append("thin_0dte")  # today's expiry, hidden inside a high overall coverage
    checks = []
    for row in sorted(groups["all"], key=lambda x: x["oi"] * x["gamma"], reverse=True)[
        :12
    ]:
        tree = gm.american(s, row["k"], row["t"], row["iv"], r, 0, row["side"])
        if tree:
            checks.append(abs(tree["gamma"] - row["gamma"]) / max(row["gamma"], 1e-8))
    if not checks or max(checks) > 0.1:
        reasons.append("tree_uncertain")
    session = (trad.get("market") or {}).get("session")
    total = number(trad.get("total_m"))
    local = summary["all"]["values"]
    comparison = "unavailable"
    if total is not None and local and session:
        comparison = (
            "opposite"
            if total * local["net"] < 0
            else "same"
            if total * local["net"] > 0
            else "neutral"
        )
    if comparison == "opposite":
        reasons.append("sign_conflict")
    return dict(
        asof=now.isoformat(),
        spot=s,
        spot_time=st.isoformat(),
        gc_ratio=ratio,
        feed=feed,
        gc_time=gt.isoformat() if gt else None,
        expected_oi=str(prev),
        occ_asof=None,
        rate_date=rd,
        rate=r,
        counts=dict(counts),
        groups=summary,
        tree_n=len(checks),
        tree_max_gap=max(checks, default=None),
        comparison=comparison,
        flow_session=session,
        reasons=reasons,
        forecast_use=False,
    )


def build(data, gc):
    feed = os.getenv("GLD_OPTIONS_FEED", "indicative")
    if feed not in ("opra", "indicative"):
        raise ProbeError("invalid_feed")
    today = dt.datetime.now(NY).date()
    inputs = collect(today, feed)
    now = dt.datetime.now(UTC)
    if now.astimezone(NY).date() != today:
        raise ProbeError("session_changed")
    return analyze(
        inputs, now, feed, data["macro"]["fed"]["effr"], gc, data.get("gex") or {}
    )


def report_input(data, gamma_ids):
    """Strip legacy GEX and derived zones before building the model digest."""
    df = data.get("direction_filter") or {}
    clean = {
        k: v
        for k, v in df.items()
        if k not in ("gex", "zones", "levels", "invalidation", "tv_code", "track")
    }
    clean["levels"] = [
        x for x in df.get("levels") or [] if x.get("id") not in gamma_ids
    ]
    clean["zones"] = [
        z
        for z in df.get("zones") or []
        if not gamma_ids.intersection(z.get("members", []))
    ]
    clean["invalidation"] = df.get("invalidation")
    lab = data.get("gamma_lab") or {}
    return {**data, "gex": {}, "direction_filter": clean}, dict(
        status="withheld",
        asof=lab.get("asof"),
        reasons=lab.get("reasons") or ["unavailable"],
        note="GLD option exposures excluded. No directional or volatility inference from them.",
    )


def history(previous, lab):
    """Last observed research snapshot by NY session, for changes, never forecasts."""
    rows = list((previous or {}).get("history") or [])
    if not lab.get("groups"):
        return rows
    observation = {
        "date": dt.datetime.fromisoformat(lab["asof"])
        .astimezone(NY)
        .date()
        .isoformat(),
        "asof": lab["asof"],
        "feed": lab["feed"],
        "spot": lab["spot"],
    }
    for key, group in lab["groups"].items():
        val = group["values"]
        if val:
            observation[key] = dict(
                net=val["net"],
                gross=val["gross"],
                coverage=group["coverage"],
                call=val["calls"][0] if val["calls"] else None,
                put=val["puts"][0] if val["puts"] else None,
            )
    if "all" not in observation:
        return rows
    return ([x for x in rows if x["date"] < observation["date"]] + [observation])[-60:]
