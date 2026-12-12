import datetime as dt
import io
import json
import unittest
from contextlib import redirect_stdout
from unittest.mock import patch, Mock

import alpaca_gex as a

NOW = dt.datetime.fromisoformat("2026-12-14T13:00:00+00:00")
FRI = "2026-12-11"


def contract(i, dte=0):
    return dict(symbol=f"GLD{i}", expiration_date=str(NOW.date()+dt.timedelta(days=dte)),
                underlying_symbol="GLD", type="call" if i%2 else "put", strike_price="325",
                open_interest="0", open_interest_date=FRI, size="100")


class Probe(unittest.TestCase):
    def setUp(self):
        self.items = [contract(1), contract(2, 31)]
        self.calls = []
        self.snap = dict(latestQuote=dict(bp=2, ap=3, t=FRI+"T20:00:00Z"),
                         latestTrade=dict(s=55, t=FRI+"T20:01:00Z"), impliedVolatility=.14,
                         greeks=dict(gamma=.12, delta=.25, theta=-.5, vega=.1))

    def get(self, endpoint, **p):
        self.calls.append((endpoint, p))
        if endpoint == "calendar":
            return [{"date": FRI}]
        if endpoint == "contracts":
            if "page_token" not in p:
                return dict(option_contracts=self.items[:1], next_page_token="next")
            return dict(option_contracts=self.items[1:])
        if endpoint == "chain":
            if "page_token" not in p:
                return dict(snapshots={"GLD1": self.snap}, next_page_token="again")
            return dict(snapshots={"GLD3": {}})
        if endpoint == "bars":
            return dict(bars={"GLD1": [dict(t=FRI+"T05:00:00Z", v=123)]} if "GLD1" in p["symbols"].split(",") else {})
        self.fail(endpoint)

    def test_pagination(self):
        rows, result = a.collect(self.get, NOW)
        self.assertEqual(len(rows), 2)
        self.assertEqual(result["unmatched_snapshots"], 1)
        self.assertEqual(result["missing_snapshots"], 1)
        self.assertEqual(rows["GLD1"]["oi"], 0)
        self.assertEqual(rows["GLD1"]["gamma"], .12)
        self.assertIsNone(rows["GLD2"]["gamma"])
        self.assertEqual(result["volume_session"], FRI)
        self.assertEqual(rows["GLD1"]["volume"], 123)
        self.assertIsNone(rows["GLD2"]["volume"])
        self.assertEqual(self.calls[3][1]["feed"], "indicative")
        self.assertEqual(self.calls[1][1]["expiration_date_lte"], "2099-12-31")
        self.assertFalse(result["forecast_use"])
        self.assertEqual(result["status"], "partial")
        self.assertEqual(result["oi_and_gamma_previous_oi"], 1)
        self.assertNotIn("GLD1", json.dumps(result))

    def test_joint_coverage(self):
        self.items[0].update(open_interest="9")
        _, summary = a.collect(self.get, NOW)
        bucket = summary["buckets"]["0"]
        self.assertEqual(bucket["positive_oi_with_gamma"], 1)
        self.assertEqual(bucket["aligned_inputs"], 1)
        self.snap["latestQuote"]["t"] = "2026-12-10T20:00:00Z"
        _, summary = a.collect(self.get, NOW)
        self.assertEqual(summary["buckets"]["0"]["aligned_inputs"], 0)

    def test_chain_failure_keeps_independent_census(self):
        def blocked(endpoint, **params):
            if endpoint == "chain":
                raise a.ProbeError("chain_http_403")
            return self.get(endpoint, **params)
        _, summary = a.collect(blocked, NOW)
        self.assertEqual(summary["oi_days"], {FRI: 2})
        self.assertEqual(summary["chain_status"], "chain_http_403")
        self.assertEqual(summary["oi_and_gamma_previous_oi"], 0)

    def test_no_contracts_or_prices_in_log(self):
        with patch.object(a, "client", return_value=self.get), patch.object(a, "collect", return_value=a.collect(self.get, NOW)):
            out = io.StringIO()
            with redirect_stdout(out):
                self.assertEqual(a.main(), 0)
            self.assertEqual(out.getvalue().count("GLD_COVERAGE"), 8)
            for raw in ("GLD1", "GLD2", "0.12", "325", "latestQuote"):
                self.assertNotIn(raw, out.getvalue())

    def test_boundaries(self):
        days = [0,1,3,4,7,8,14,15,30,31,60,61,90,91]
        self.items = [contract(i,d) for i,d in enumerate(days)]
        _, result = a.collect(self.get, NOW)
        self.assertEqual([x["count"] for x in result["buckets"].values()], [1,2,2,2,2,2,2,1])

    def test_batches(self):
        self.items = [contract(i) for i in range(201)]
        a.collect(self.get, NOW)
        self.assertEqual([len(p["symbols"].split(",")) for name,p in self.calls if name=="bars"], [100,100,1])

    def test_malformed(self):
        self.snap["latestQuote"].update(bp=4)
        self.snap["greeks"].update(gamma="nan", delta=3)
        self.items[0].update(open_interest="-1", open_interest_date="2027-01-01")
        rows, _ = a.collect(self.get, NOW)
        for k in ("bid","ask","gamma","delta","oi","oi_date"):
            self.assertIsNone(rows["GLD1"][k])

    def test_wrong_asset_and_expired(self):
        for changes in (dict(underlying_symbol="SPY"), dict(expiration_date=FRI), dict(strike_price=0)):
            self.items[0] = dict(contract(1), **changes)
            with self.assertRaises(a.ProbeError):
                a.collect(self.get, NOW)

    def test_duplicate(self):
        self.items.append(self.items[0])
        with self.assertRaises(a.ProbeError):
            a.collect(self.get, NOW)

    def test_repeated_token(self):
        def bad(*args, **kwargs):
            return dict(snapshots={}, next_page_token="x")
        with self.assertRaises(a.ProbeError):
            list(a.pages(bad, "chain", "snapshots", dict))

    def test_partial(self):
        def blocked(endpoint, **params):
            if endpoint == "bars":
                raise a.ProbeError("bars_http_403")
            return self.get(endpoint, **params)
        rows, summary = a.collect(blocked, NOW)
        self.assertIsNone(rows["GLD1"]["volume"])
        self.assertEqual(summary["volume_status"], "bars_http_403")

    @patch.dict(a.os.environ, {}, clear=True)
    @patch.object(a.requests,"get")
    def test_no_keys(self, get):
        with self.assertRaises(a.ProbeError):
            a.client()
        get.assert_not_called()

    @patch.dict(a.os.environ, {"ALPACA_API_KEY":"fakeid","ALPACA_SECRET_KEY":"private_dummy"})
    @patch.object(a.requests,"get")
    def test_no_leak(self, get):
        get.return_value = Mock(status_code=401, text="private_dummy")
        out = io.StringIO()
        with redirect_stdout(out):
            self.assertEqual(a.main(), 1)
        self.assertEqual(out.getvalue().strip(), "probe_failed calendar_http_401")
        self.assertFalse(get.call_args.kwargs["allow_redirects"])

    @patch.dict(a.os.environ, {"ALPACA_API_KEY":"fakeid","ALPACA_SECRET_KEY":"private_dummy"})
    @patch.object(a.time,"sleep")
    @patch.object(a.requests,"get")
    def test_throttle(self, get, sleep):
        get.side_effect = [Mock(status_code=429), Mock(status_code=200,json=lambda: [])]
        self.assertEqual(a.client()("calendar"), [])
        self.assertEqual(get.call_count, 2)


@patch.dict(a.os.environ, {"ALPACA_API_KEY": "PKdummy", "ALPACA_SECRET_KEY": "dummy_secret"}, clear=True)
@patch.object(a.requests, "get")
class Diagnosis(unittest.TestCase):
    def run_check(self):
        output = io.StringIO()
        with redirect_stdout(output):
            code = a.diagnose()
        log = output.getvalue()
        for item in ("PKdummy", "dummy_secret", "injected", "GLD123"):
            self.assertNotIn(item, log)
        return code, log

    def test_denial_does_not_skip_data(self, get):
        get.side_effect = [Mock(status_code=401, text="injected"), Mock(status_code=403),
                           Mock(status_code=200, json=lambda: {"snapshots": {"GLD123": {"field":"injected"}}})]
        code, log = self.run_check()
        self.assertEqual(code, 1)
        self.assertIn("calendar http_401", log)
        self.assertIn("contracts http_403", log)
        self.assertIn("chain http_200_present", log)
        self.assertEqual([x.args[0] for x in get.call_args_list], [a.URL[k] for k in ("calendar","contracts","chain")])
        for x in get.call_args_list:
            self.assertFalse(x.kwargs["allow_redirects"])
        self.assertEqual(get.call_args_list[-1].kwargs["params"]["feed"], "indicative")

    def test_no_retry_or_error_leak(self, get):
        get.side_effect = [a.requests.Timeout("dummy_secret injected"), Mock(status_code=302), Mock(status_code=429)]
        code, log = self.run_check()
        self.assertEqual(code, 1)
        self.assertEqual(get.call_count, 3)
        self.assertIn("calendar network_error", log)
        self.assertIn("contracts http_302", log)
        self.assertIn("chain http_429", log)

    def test_format_fail_closed(self, get):
        for val in ("", "  ", "dummy_secret\nmore", "dummy_secret\u200b", '"dummy_secret"', "PKdummy"):
            with patch.dict(a.os.environ, {"ALPACA_SECRET_KEY": val}):
                self.assertEqual(self.run_check()[0], 1)
        get.assert_not_called()

    def test_trim_in_memory_only(self, get):
        get.side_effect = [Mock(status_code=200, json=lambda: [{"date": FRI}]),
                           Mock(status_code=200, json=lambda: {"option_contracts":[{"underlying_symbol":"GLD"}]}),
                           Mock(status_code=200, json=lambda: {"snapshots":{"GLD123":{"v":1}}})]
        with patch.dict(a.os.environ, {"ALPACA_SECRET_KEY":" dummy_secret\r\n"}):
            code, log = self.run_check()
            self.assertEqual(a.os.environ["ALPACA_SECRET_KEY"], " dummy_secret\r\n")
        self.assertEqual(code, 0)
        self.assertIn("outer_whitespace_trimmed paper_style", log)
        self.assertEqual(get.call_args.kwargs["headers"]["APCA-API-SECRET-KEY"], "dummy_secret")

    def test_200_not_proof_of_data(self, get):
        get.side_effect = [Mock(status_code=200, json=lambda: []),
                           Mock(status_code=200, json=lambda: {"option_contracts":[{"underlying_symbol":"SPY"}]}),
                           Mock(status_code=200, json=Mock(side_effect=ValueError("injected")))]
        code, log = self.run_check()
        self.assertEqual(code, 1)
        self.assertIn("calendar http_200_empty", log)
        self.assertIn("contracts http_200_unexpected_schema", log)
        self.assertIn("chain http_200_invalid_json", log)


class CoverageQuality(unittest.TestCase):
    def census(self, bid=1, ask=1.05, gamma=0.25, oi_day=FRI, quote_day=FRI, bars=True, size="100"):
        def get(endpoint, **params):
            if endpoint == "calendar":
                return [{"date": FRI}]
            if endpoint == "contracts":
                return dict(option_contracts=[dict(contract(1, 1), size=size, open_interest_date=oi_day,
                                                   open_interest="2")])
            if endpoint == "chain":
                return dict(snapshots={"GLD1": dict(impliedVolatility=.4,
                    latestQuote=dict(t=quote_day+"T18:00:00Z", bp=bid, ap=ask),
                    latestTrade=dict(t=FRI+"T17:00:00Z"),
                    greeks=dict(gamma=gamma, delta=.2, theta=-.5, vega=.1))})
            if endpoint == "bars":
                return dict(bars={"GLD1": [dict(t=FRI+"T05:00:00Z", v=1)]} if bars else None)
            self.fail(endpoint)
        _, summary = a.collect(get, NOW)
        return summary["buckets"]["1-3"]

    def test_quality_counts_joint(self):
        counts = self.census()
        self.assertEqual(counts["aligned_inputs"], 1)
        self.assertEqual(counts["all_fields"], 1)
        self.assertEqual(counts["dated_positive_oi_gamma"], 1)
        self.assertEqual(counts["spread_le_10pct"], 1)
        self.assertEqual(counts["aligned_calls"], 1)
        self.assertEqual(counts["aligned_puts"], 0)

    def test_missing_bar_is_not_zero(self):
        counts = self.census(bars=False)
        self.assertEqual(counts["covered"]["volume"], 0)
        self.assertEqual(counts["aligned_inputs"], 1)
        self.assertEqual(counts["all_fields"], 0)

    def test_nonpositive_crossed_and_wide(self):
        self.assertEqual(self.census(bid=0)["two_sided"], 0)
        self.assertEqual(self.census(bid=2)["crossed"], 1)
        self.assertEqual(self.census(bid=2)["aligned_inputs"], 0)
        self.assertEqual(self.census(ask=2)["spread_le_10pct"], 0)
        self.assertEqual(self.census(ask=2)["aligned_inputs"], 1)

    def test_zero_and_missing(self):
        counts = self.census(gamma=0)
        self.assertEqual(counts["gamma_zero"], 1)
        self.assertEqual(counts["aligned_inputs"], 1)
        self.assertEqual(counts["dated_positive_oi_gamma"], 0)
        self.assertEqual(self.census(gamma=None)["gamma_zero"], 0)
        self.assertEqual(self.census(gamma=None)["aligned_inputs"], 0)

    def test_dates_and_multiplier(self):
        for args in (dict(oi_day="2026-12-10"), dict(quote_day="2026-12-10"), dict(size=None)):
            with self.subTest(args=args):
                counts = self.census(**args)
                self.assertEqual(counts["any_oi_gamma"], 1)
                self.assertEqual(counts["aligned_inputs"], 0)
