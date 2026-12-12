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


def replay():
    inputs, now = sample()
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


if __name__ == "__main__":
    unittest.main()
