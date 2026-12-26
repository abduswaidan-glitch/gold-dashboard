"""Offline GLD benchmarks and synthetic quote-chain replay."""

import datetime as dt
import unittest
from unittest.mock import patch

import fetch_gold as f
import gamma_engine as e
import gamma_math as m


def sample():
    now = dt.datetime(2026, 12, 14, 13, 55, tzinfo=e.UTC)
    today = now.date()
    cal = {today + dt.timedelta(days=i): dt.time(16) for i in [0, 2, 4, 10, 30]}
    occ, chain = {}, {}
    for date in cal:
        t = (dt.datetime.combine(date, cal[date], e.NY) - now).total_seconds() / (
            365 * 86400
        )
        for k in range(330, 371, 2):
            for side in "CP":
                symbol = f"GLD{date:%y%m%d}{side}{k * 1000:08d}"
                occ[symbol] = 100 + (
                    1500 if (k, side) in [(344, "P"), (356, "C")] else 0
                )
                p = m.greeks(350, k, t, 0.22, 0.04, 0, side)["price"]
                chain[symbol] = {
                    "latestQuote": dict(t=now.isoformat(), bp=p - 0.01, ap=p + 0.01)
                }
    return (
        cal,
        dt.date(2026, 12, 11),
        occ,
        chain,
        dict(t=now.isoformat(), bp=349.99, ap=350.01),
    ), now


def replay(change=None):
    inputs, now = sample()
    if change:
        change(inputs[2], inputs[3])  # OCC open interest, Alpaca quotes
    return e.analyze(
        inputs,
        now,
        "indicative",
        ["2026-12-10", 4],
        dict(price=3800, time=now.isoformat()),
        {},
    )


class Engine(unittest.TestCase):
    def test_benchmark(self):
        for side, price in [("C", 10.45058357), ("P", 5.57352602)]:
            x = m.greeks(100, 100, 1, 0.2, 0.05, 0, side)
            self.assertAlmostEqual(x["price"], price, 6)
            self.assertAlmostEqual(x["gamma"], 0.018762, 6)
            self.assertAlmostEqual(m.implied(price, 100, 100, 1, 0.05, 0, side), 0.2, 6)
            tree = m.american(100, 100, 1, 0.2, 0.05, 0, side)
            self.assertAlmostEqual(
                tree["price"], 10.45 if side == "C" else 6.09, delta=0.03
            )
        self.assertIsNone(m.implied(200, 100, 100, 1, 0.05, 0, "C"))

    def test_derivatives(self):
        for side in "CP":

            def calc(s=101, t=0.3, v=0.32):
                return m.greeks(s, 103, t, v, 0.04, 0.01, side)

            x = calc()
            for field, key, step, scale in [
                ("gamma", "delta", "s", 1),
                ("delta", "price", "s", 1),
                ("vanna", "delta", "v", 1),
                ("charm", "delta", "t", -1 / 365),
                ("theta", "price", "t", -1 / 365),
                ("vega", "price", "v", 0.01),
            ]:
                h = 0.00001
                base = dict(s=101, v=0.32, t=0.3)[step]
                d = (calc(**{step: base + h})[key] - calc(**{step: base - h})[key]) / (
                    2 * h
                )
                self.assertAlmostEqual(d * scale, x[field], 5)

    def test_replay(self):
        x = replay()
        self.assertFalse(x["forecast_use"])
        all_ = x["groups"]["all"]
        v = all_["values"]
        self.assertGreater(all_["used"], 0)
        self.assertGreaterEqual(v["gross"], abs(v["net"]))
        self.assertEqual(v["net"], -v["reverse"])
        self.assertGreaterEqual(v["calls"][0]["strike"], 350)
        self.assertLessEqual(v["puts"][0]["strike"], 350)
        self.assertEqual(
            sum(b["oi"] for k, b in x["groups"].items() if k not in ["all", "near"]),
            all_["oi"],
        )
        self.assertAlmostEqual(
            min(v["profile"], key=lambda pair: abs(pair[0] - 350))[1], v["net"], delta=1
        )
        self.assertTrue(v["roots"])

    def test_outage(self):
        inputs, now = sample()
        inputs[4]["t"] = (now - dt.timedelta(minutes=12)).isoformat()
        lab = e.analyze(inputs, now, "indicative", ["2026-12-11", 4], {}, {})
        self.assertIsNone(lab["groups"]["near"]["values"])
        self.assertIsNone(lab["gc_ratio"])
        data = {
            "gamma_lab": lab,
            "gex": {"spot": 333},
            "direction_filter": {
                "levels": [{"id": "put_wall"}],
                "zones": [{"members": ["put_wall"]}],
                "gex": {"total_m": 300},
            },
        }
        clean, note = e.report_input(data, set(f.LV_GROUPS["gex"]))
        self.assertFalse(
            clean["direction_filter"]["levels"]
            or clean["direction_filter"]["zones"]
            or clean["gex"]
        )
        self.assertEqual(note["status"], "withheld")
        with patch.object(e, "build", side_effect=TimeoutError("secret")):
            f.refresh_gamma(data, {"sources": {}})
        self.assertNotIn("secret", str(data["gamma_lab"]))
        self.assertNotIn("groups", data["gamma_lab"])

    def test_oi(self):
        body = "Series Search Results for GLD\nOpen Interest\nGLD 2026 12 18 350 000 C P 0 80 100\n"
        self.assertEqual(
            e.parse_occ(body, dt.date(2026, 12, 14)),
            {"GLD261218C00350000": 0, "GLD261218P00350000": 80},
        )
        with self.assertRaises(e.ProbeError):
            e.parse_occ(body + body, dt.date(2026, 12, 14))


    @patch.dict("os.environ", ALPACA_API_KEY="fixture", ALPACA_SECRET_KEY="fixture")
    @patch.object(f, "load", return_value={"2026-12-10": 310})
    @patch.object(f.requests, "get")
    def test_exact_session(self, get, load):
        now = dt.datetime(2026, 12, 12, tzinfo=e.UTC)
        self.assertEqual(f.gld_reference("2026-12-10", None, now), (310,"same_session_close"))
        self.assertEqual(f.gld_reference("2026-12-11", 315, now), (315,"tradytics"))
        with self.assertRaises(RuntimeError):
            f.gld_reference("2026-12-11", None, now-dt.timedelta(hours=4))
        get.assert_not_called()
        get.return_value.status_code = 200
        bar = dict(t="2026-12-11T05:00:00Z", c=320, h=330, l=310, v=12)
        get.return_value.json.return_value = dict(symbol="GLD", bars=[bar])
        self.assertEqual(f.gld_reference("2026-12-11",None,now), (320,"alpaca_sip_close"))
        for bad in [dict(t="2026-12-10T05:00:00Z"),dict(v=0),dict(c=400)]:
            get.return_value.json.return_value = dict(symbol="GLD",bars=[{**bar,**bad}])
            with self.assertRaises(RuntimeError):
                f.gld_reference("2026-12-11",None,now)

    def test_market_calendar(self):
        """One holiday table split by market; the daily-report set is their union, unchanged."""
        self.assertEqual(f.REPORT_HOLIDAYS, {
            "2026-12-25", "2026-12-28",
            "2027-01-01", "2027-01-18", "2027-02-15", "2027-03-26", "2027-03-29", "2027-05-03", "2027-05-31",
            "2027-06-18", "2027-07-05", "2027-08-30", "2027-09-06", "2027-10-11", "2027-11-11", "2027-11-25",
            "2027-12-24", "2027-12-27", "2027-12-28"})
        self.assertEqual(f.MARKET_HOLIDAYS, {
            "nyse": {"2026-12-25", "2027-01-01", "2027-01-18", "2027-02-15", "2027-03-26", "2027-05-31", "2027-06-18",
                     "2027-07-05", "2027-09-06", "2027-11-25", "2027-12-24"},
            "us_bank": {"2026-12-25", "2027-01-01", "2027-01-18", "2027-02-15", "2027-05-31", "2027-07-05", "2027-09-06",
                        "2027-10-11", "2027-11-11", "2027-11-25"},
            "uk_bank": {"2026-12-25", "2026-12-28", "2027-01-01", "2027-03-26", "2027-03-29", "2027-05-03", "2027-05-31",
                        "2027-08-30", "2027-12-27", "2027-12-28"}})
        day = dt.date.fromisoformat
        for date, market, want in [
            ("2026-12-24", "nyse", True), ("2026-12-25", "nyse", False), ("2026-12-26", "nyse", False),
            ("2026-12-28", "nyse", True), ("2026-12-28", "uk_bank", False), ("2026-12-28", "us_bank", True),
            ("2027-06-18", "nyse", False), ("2027-06-18", "us_bank", True),      # Juneteenth on a Saturday
            ("2027-10-11", "nyse", True), ("2027-10-11", "us_bank", False),      # Columbus Day
            ("2027-12-24", "nyse", False), ("2027-12-24", "us_bank", True), ("2027-12-27", "uk_bank", False),
        ]:
            self.assertEqual(f.is_session(day(date), market), want, (date, market))
        self.assertTrue(f.is_session(day("2026-12-24")))                        # the default market is NYSE
        self.assertFalse(f.is_session(dt.datetime(2026, 12, 25, 15, tzinfo=e.UTC)))   # a moment of the holiday, not only its date

    def test_upcoming_holidays(self):
        """What the page's holiday strip reads: the next three closures of each market, today included."""
        self.assertEqual(f.upcoming_holidays(dt.date(2026, 12, 26)), {
            "nyse": ["2027-01-01", "2027-01-18", "2027-02-15"], "us_bank": ["2027-01-01", "2027-01-18", "2027-02-15"],
            "uk_bank": ["2026-12-28", "2027-01-01", "2027-03-26"]})
        self.assertEqual(f.upcoming_holidays(dt.date(2026, 12, 25))["nyse"][0], "2026-12-25")
        self.assertEqual(f.upcoming_holidays(dt.date(2028, 1, 1)), {"nyse": [], "us_bank": [], "uk_bank": []})

    @patch.dict("os.environ", TRADYTICS_API_KEY="fixture")
    @patch.object(f, "gld_reference", side_effect=RuntimeError("reached"))
    @patch.object(f.requests, "get")
    def test_holiday_snapshot(self, get, ref):
        """Tradytics recomputes on the evening of a market holiday, under that date and with no price: not a session."""
        rows = [dict(strike=300 + i, call=1e6, put=-1e6) for i in range(12)]
        body = dict(date="2026-12-25", time="2026-12-25T23:05:17Z", total=1e9, unit="usd_per_1pct_move", rows=rows, levels={})
        get.return_value.status_code = 200
        get.return_value.json.return_value = dict(data=body)
        self.assertEqual(f.fetch_gex(), {})                                     # the last session stays, the source does not fail
        self.assertEqual(get.call_count, 1)
        ref.assert_not_called()
        get.return_value.json.return_value = dict(data={**body, "date": "2026-12-24"})
        with self.assertRaisesRegex(RuntimeError, "reached"):                   # a real session still goes on to its price
            f.fetch_gex()

    @patch.object(f.requests, "get")
    def test_holiday_reference(self, get):
        now = dt.datetime(2026, 12, 28, 12, tzinfo=e.UTC)
        with self.assertRaisesRegex(RuntimeError, "GLD invalid session"):
            f.gld_reference("2026-12-25", None, now)
        get.assert_not_called()

    @patch.dict("os.environ", FULL_REFRESH="", GLD_ENGINE="")
    def test_due_on_holiday(self):
        """No half-hourly provider requests during the hours of a session that does not take place."""
        at = lambda day: dt.datetime(2026, 12, day, 16, tzinfo=e.UTC)           # 11:00 New York, an hour after the last check
        checked = lambda day: {"checked": f"2026-12-{day}T15:00:00+00:00"}
        self.assertTrue(f.is_due("gex", checked(24), {}, at(24)))
        self.assertFalse(f.is_due("gex", checked(25), {}, at(25)))
        self.assertTrue(f.is_due("gex", checked(24), {}, at(25)))               # the three-hourly check still runs
        with patch.dict("os.environ", GLD_ENGINE="on"):                         # the refresh before the open, 09:15 New York
            pre = lambda day: f.is_due("gex", {"checked": f"2026-12-{day}T13:30:00+00:00"}, {},
                                       dt.datetime(2026, 12, day, 14, 15, tzinfo=e.UTC))
            self.assertEqual((pre(24), pre(25)), (True, False))

    def test_legacy_market_time(self):
        """Old Cboe snapshots: a holiday is not a session, and the session before it is the last one that closed."""
        self.assertEqual(f.gex_market({"cboe_ts": "2026-12-24T16:00:00"})["session"], "2026-12-24")
        for ts in ("2026-12-25T16:00:00", "2026-12-28T13:00:00"):               # holiday at 10:45, Monday at 07:45 New York
            got = f.gex_market({"cboe_ts": ts})
            self.assertEqual((got["session"], got["phase"]), ("2026-12-24", "close"), ts)


def priced(occ, chain):
    """Tight quotes, and no open interest in contracts with too little time value to carry a volatility."""
    for symbol, snap in chain.items():
        q = snap["latestQuote"]
        p, k = (q["bp"] + q["ap"]) / 2, int(symbol[10:]) / 1000
        if p - max(0, (350 - k) * (1 if symbol[9] == "C" else -1)) < 0.05:
            occ[symbol] = 0
        else:
            q.update(bp=p * 0.999, ap=p * 1.001)


class Robust(unittest.TestCase):
    """Phase 7 of the early-signals plan: which levels survive small changes to their inputs."""

    def test_single_strike_wall_is_fragile(self):
        r = replay()["groups"]["all"]["robust"]
        for side in ("call", "put"):  # sample() piles the open interest on 356C and 344P alone
            self.assertEqual(r[side]["status"], "fragile")
            self.assertIn("top1", r[side]["failed"])
            self.assertEqual(r[side]["of"], 13)
            self.assertEqual(r[side]["held"], 13 - len(r[side]["failed"]))
        self.assertEqual(r["call"]["level"], 356)
        self.assertEqual(r["put"]["level"], 344)

    def test_spread_wall_is_stable(self):
        def spread(occ, chain):
            for symbol in occ:
                k, side = int(symbol[10:]) // 1000, symbol[9]
                occ[symbol] = 100 + (1500 if (side == "C" and k in (354, 356, 358)) or (side == "P" and k in (342, 344, 346)) else 0)

        r = replay(spread)["groups"]["all"]["robust"]
        for side in ("call", "put"):
            self.assertEqual(r[side]["status"], "stable", r[side])
            self.assertNotIn("top1", r[side]["failed"])
            self.assertGreaterEqual(r[side]["held"] / r[side]["of"], m.HOLD)

    def test_tests_counted_and_zero_gamma_has_no_price_test(self):
        x = replay()
        r = x["groups"]["all"]["robust"]
        self.assertEqual(r["zero"]["of"], 7)
        self.assertFalse([k for k in r["zero"]["failed"] if k.startswith("s")])
        one = x["groups"]["1–3"]["robust"]  # one expiry: dropping the nearest expiry leaves nothing to test
        self.assertEqual(one["call"]["of"], 12)
        self.assertNotIn("near", one["call"]["failed"])
        few = x["groups"]["0"]["robust"]["call"]  # three priced call strikes at most: dropping three is no test either
        self.assertEqual(few["of"], 11)
        self.assertNotIn("top3", few["failed"])
        self.assertTrue(0 < r["top5"] <= 1)
        self.assertEqual(r["tol"], m.TOL)

    def test_wall_follows_the_price_and_the_volatility_it_is_tested_at(self):
        rows = [dict(k=352, t=5 / 365, iv=0.2, oi=1000, side="C"), dict(k=358, t=5 / 365, iv=0.2, oi=1500, side="C")]
        wall = lambda **kw: m._walls(rows, 350, 0.04, 0, **kw)[0][0]
        self.assertEqual([wall(), wall(at=357), wall(scale=0.8), wall(scale=1.2)], [352, 358, 352, 358])
        full = lambda at, scale: max(rows, key=lambda x: x["oi"] * m.greeks(at, x["k"], x["t"], x["iv"] * scale, 0.04, 0, "C")["gamma"])["k"]
        self.assertEqual([full(350, 1), full(357, 1), full(350, 0.8), full(350, 1.2)], [352, 358, 352, 358])
        self.assertEqual(m._walls(rows, 350, 0.04, 0)[0][1], None)  # no put at or below spot: no put wall

    def test_verdict_rules(self):
        self.assertEqual(m.verdict(["top1"], 13), "fragile")  # falls with its own strike, whatever else holds
        self.assertEqual(m.verdict(["s+2", "top3"], 13), "stable")  # 11 of 13
        self.assertEqual(m.verdict(["s+2", "s-2", "iv+20"], 13), "fragile")  # 10 of 13 is under 80%
        self.assertEqual(m.verdict(["iv+20"], 7), "stable")
        self.assertEqual(m.verdict(["iv+20", "iv-20"], 7), "fragile")

    def test_zero_gamma_tests_match_a_separate_computation(self):
        s, r = 350, 0.04
        layout = [(k, side, d, 100) for k in range(330, 371, 2) for side in "CP" for d in (3, 30)]
        layout += [(330, "P", 30, 1000), (352, "C", 90, 1000)]
        rows = [dict(k=k, t=d / 365, iv=0.22, oi=oi, side=side, days=d, **m.greeks(s, k, d / 365, 0.22, r, 0, side)) for k, side, d, oi in layout]
        v = m.summarize(rows, s, r, 0)
        z = m.robustness(rows, [], s, r, 0, v)["zero"]
        base = min((p for p, _ in v["roots"]), key=lambda p: abs(p - s))
        self.assertEqual(z["level"], base)
        gross = sorted(v["strikes"], key=lambda x: x[1] + x[2], reverse=True)
        cases = {f"iv{sign}{pct}": (rows, 1 + int(sign + pct) / 100) for sign in "+-" for pct in ("10", "20")}
        cases["near"] = ([x for x in rows if x["days"] > 3], 1)
        for key, n in (("top1", 1), ("top3", 3)):
            cases[key] = ([x for x in rows if x["k"] not in [g[0] for g in gross[:n]]], 1)
        expect = []
        for key, (part, scale) in cases.items():
            roots = [p for p, _ in m.curve(part, s, r, 0, scale)[0]]
            if not roots or abs(min(roots, key=lambda p: abs(p - base)) - base) > m.TOL * s:
                expect.append(key)
        self.assertEqual(sorted(z["failed"]), sorted(expect))
        self.assertEqual(z["of"], 7)
        self.assertTrue({"iv+20", "top1"} <= set(expect) and not {"iv+10", "near"} & set(expect), expect)  # both outcomes occur

    def test_level_absent_from_priced_contracts_is_unknown(self):
        def no_calls(occ, chain):
            for symbol in occ:
                if symbol[9] == "C" and int(symbol[10:]) // 1000 >= 350:
                    chain[symbol] = {}

        g = replay(no_calls)["groups"]["all"]
        self.assertEqual(g["values"]["calls"], [])  # nothing priced on the call side
        self.assertEqual(g["robust"]["call"], dict(level=None, held=0, of=0, failed=[], status="unknown"))

    def test_expiry_on_no_known_session_is_unknown_not_absent(self):
        inputs, now = sample()
        del inputs[0][dt.date(2026, 12, 18)]
        x = e.analyze(inputs, now, "indicative", ["2026-12-10", 4], dict(price=3800, time=now.isoformat()), {})
        self.assertEqual(x["counts"]["unknown_calendar"], 42)
        g = x["groups"]["all"]
        self.assertEqual(g["oi"], replay()["groups"]["all"]["oi"])  # still in the coverage denominator
        self.assertEqual(g["robust"]["lost_oi"], 7200)  # a whole expiry with no volatility to borrow
        self.assertEqual({g["robust"][k]["status"] for k in ("call", "put", "zero")}, {"unknown"})

    def test_price_shift_matches_full_greeks(self):
        x = replay()
        s, rate = x["spot"], x["rate"]
        inputs, now = sample()
        rows = []
        for symbol, oi in inputs[2].items():
            expiry = dt.date(2000 + int(symbol[3:5]), int(symbol[5:7]), int(symbol[7:9]))
            t = (dt.datetime.combine(expiry, dt.time(16), e.NY) - now).total_seconds() / (365 * 86400)
            k, side = int(symbol[10:]) / 1000, symbol[9]
            q = inputs[3][symbol]["latestQuote"]
            if q["bp"] <= 0 or (q["ap"] - q["bp"]) * 2 / (q["ap"] + q["bp"]) > 0.2:
                continue  # the engine does not price these either
            iv = m.implied((q["bp"] + q["ap"]) / 2, s, k, t, rate, 0, side)
            if iv:
                rows.append(dict(k=k, t=t, iv=iv, oi=oi, side=side))
        failed = x["groups"]["all"]["robust"]["call"]["failed"]
        for key, shift in [("s-2", -0.02), ("s+0.5", 0.005), ("s+2", 0.02)]:
            by = {}
            for row in rows:
                if row["side"] == "C" and row["k"] >= s:
                    by[row["k"]] = by.get(row["k"], 0) + row["oi"] * m.greeks(s * (1 + shift), row["k"], row["t"], row["iv"], rate, 0, "C")["gamma"]
            wall = max(by, key=by.get)
            self.assertEqual(abs(wall - 356) > m.TOL * s, key in failed, (key, wall))

    def test_missing_contract_is_unknown_not_zero(self):
        def hide(strike, oi):
            def change(occ, chain):
                for symbol in occ:
                    if symbol[9] == "C" and int(symbol[10:]) // 1000 == strike:
                        occ[symbol] = oi
                        chain[symbol] = {}  # open interest known, no quote to price it
            return change

        big = replay(hide(364, 9000))["groups"]["all"]
        self.assertEqual(big["values"]["calls"][0]["strike"], 356)  # priced as if the unquoted contracts were zero
        self.assertEqual(big["robust"]["call"]["status"], "unknown")
        self.assertEqual(big["robust"]["zero"]["status"], "unknown")  # they would move zero gamma too
        self.assertGreaterEqual(big["robust"]["missing_oi"], 9000 * 5)
        self.assertEqual(big["robust"]["missing_oi"], big["oi"] - big["used"])
        self.assertEqual(big["robust"]["lost_oi"], 0)
        self.assertNotEqual(big["robust"]["put"]["status"], "unknown")  # the put wall does not depend on them
        small = replay(hide(370, 100))["groups"]["all"]["robust"]
        self.assertEqual(small["call"]["status"], "fragile")  # too small to move the wall: the usual verdict stands

        def blind(occ, chain):  # a whole expiry without quotes: nothing to borrow a volatility from
            for symbol in occ:
                if symbol[3:9] == "261218":
                    chain[symbol] = {}

        lost = replay(blind)["groups"]["all"]["robust"]
        self.assertGreater(lost["lost_oi"], 0)
        self.assertEqual({lost[k]["status"] for k in ("call", "put", "zero")}, {"unknown"})

    def test_thin_0dte_shows_when_total_coverage_is_high(self):
        def thin(occ, chain):
            priced(occ, chain)
            for i, symbol in enumerate(sorted(s for s in occ if s[3:9] == "261214" and occ[s])):
                if i % 3 == 0:
                    chain[symbol] = {}

        full = replay(priced)
        self.assertEqual(full["groups"]["0"]["coverage"], 1)
        self.assertFalse({"thin_0dte", "thin_near"} & set(full["reasons"]))
        x = replay(thin)
        self.assertGreaterEqual(x["groups"]["all"]["coverage"], 0.9)
        self.assertGreaterEqual(x["groups"]["near"]["coverage"], 0.9)
        self.assertLess(x["groups"]["0"]["coverage"], 0.9)
        self.assertIn("thin_0dte", x["reasons"])
        self.assertNotIn("thin_near", x["reasons"])

    def test_stays_research_only(self):
        import json

        x = replay()
        json.dumps(x, allow_nan=False)
        self.assertNotIn("robust", x["groups"]["all"]["values"])
        self.assertNotIn("robust", json.dumps(e.history({}, x)))
        clean, note = e.report_input({"gamma_lab": x, "gex": {"spot": 1}, "direction_filter": {}}, set())
        self.assertEqual(set(note), {"status", "asof", "reasons", "note"})  # the report gets no level and no verdict
        self.assertEqual(clean["gex"], {})


if __name__ == "__main__":
    unittest.main()
