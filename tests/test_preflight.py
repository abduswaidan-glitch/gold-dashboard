import datetime as dt
from unittest import TestCase
from unittest.mock import Mock
from preflight import before_model, rehearse, metrics, NY

NOW = dt.datetime(2026,12,14,8,55,tzinfo=NY)
K = 'GLD261214C00345000'


def snap(minutes=0,bid=1):
    return {K:dict(latestQuote=dict(t=(NOW-dt.timedelta(minutes=minutes)).isoformat(),bp=bid,ap=2),
                   greeks=dict(gamma=0),impliedVolatility=.2)}


class TestReadiness(TestCase):
    def test_bad_quotes(self):
        for m,b in [(-1,1),(6,1),(1440,1),(0,0),(0,3)]:
            self.assertEqual(metrics({K:20},snap(m,b),NOW)['oi_with_recent_quote'],0)

    def test_weight(self):
        self.assertEqual(metrics({K:20},snap(),NOW)['oi_recent_with_gamma_iv'],20)

    def test_no_read(self):
        for failure in [None,'options','occ','gc','tradytics','gld','calendar']:
            reader, calls = Mock(), []
            def read(k,v):
                calls.append(k)
                if k==failure:
                    raise ValueError('private')
                return v
            data = dict(calendar=(True,dt.date(2026,12,11)),occ={K:20},options=snap(),
                        gc=NOW.isoformat(),gld={'t':NOW.isoformat()},tradytics=dt.date(2026,12,11))
            result = before_model(lambda:rehearse({k:lambda k=k:read(k,data[k]) for k in data},lambda:NOW),reader)
            self.assertEqual(set(calls),set(data))
            self.assertEqual(result['errors'],[failure] if failure else [])
            self.assertFalse(result['forecast_use'])
            self.assertNotIn('private',str(result))
            reader.assert_not_called()

    def test_order_and_isolation(self):
        order = []
        def complete():
            order.append('done')
            return dict(errors=[],blocked=[],forecast_use=True,validated_payload={'test':1},raw='hidden')
        def read(payload):
            order.append('read')
            self.assertEqual(payload,{'test':1})
        before_model(complete, read)
        self.assertEqual(order,['done','read'])
        reader = Mock()
        before_model(lambda:dict(complete(),blocked=['stale']),reader)
        before_model(lambda:dict(complete(),errors=['occ']),reader)
        reader.assert_not_called()
