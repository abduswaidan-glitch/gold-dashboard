import datetime as dt
import unittest
from oi_audit import compare, parse_occ, alpaca, fingerprint, ProbeError

TODAY = dt.date(2026,12,12)
HEADER = 'Series Search Results for GLD\nStrike Open Interest\n'
ROW = 'GLD 2026 12 18 345 500 C P 0 123 25000000\n'
C = 'GLD261218C00345500'
P = 'GLD261218P00345500'


class Audit(unittest.TestCase):
    def test_series(self):
        data = HEADER + ROW + '2GLD other\n' + ROW.replace('12 18','12 11')
        self.assertEqual(parse_occ(data,TODAY), {C:0,P:123})

    def test_invalid(self):
        for body in [HEADER,ROW,HEADER+ROW+ROW,HEADER+ROW.replace('123','-1')]:
            with self.assertRaises(ProbeError):
                parse_occ(body,TODAY)

    def test_null(self):
        r = compare({C:0,P:123},{C:None,P:120},{P:TODAY},TODAY)
        self.assertEqual((r['exact'],r['missing_vs_zero'],r['absolute_delta']),(0,1,3))
        self.assertNotEqual(fingerprint({P:123}),fingerprint({P:120}))

    def test_join(self):
        row = dict(symbol=C, underlying_symbol='GLD', type='call', strike_price='345.50',
                   expiration_date='2026-12-18',open_interest='0',open_interest_date='2026-12-10')
        get = lambda *args,**kw: {'option_contracts':[row]}
        a,d = alpaca(get,TODAY)
        r = compare({C:0,P:123},a,d,TODAY)
        self.assertEqual((r['exact'],r['prior_close_count'],r['occ_only']),(1,0,1))
        row['type']='put'
        with self.assertRaises(ProbeError):
            alpaca(get,TODAY)

    def test_primary(self):
        from oi_audit import oi_policy
        prior = TODAY - dt.timedelta(days=1)
        for data, stamp, status in [
            ({}, prior, 'missing'),
            ({C:0}, None, 'unverified_session'),
            ({C:1}, TODAY, 'wrong_session'),
            ({C:1}, prior-dt.timedelta(days=1), 'wrong_session'),
            ({C:None}, prior, 'invalid_oi'),
            ({C:0}, prior, 'verified_previous_close'),
        ]:
            with self.subTest(status=status):
                policy = oi_policy(data, prior, stamp)
                self.assertEqual(policy['primary'], 'OCC')
                self.assertEqual(policy['comparison_only'], 'Alpaca')
                self.assertEqual(policy['status'], status)
                self.assertFalse(policy['forecast_use'])
