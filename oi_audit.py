"""GLD OI only. No raw chains in logs, no imputed dates or zero fills."""
from collections import Counter
import datetime as dt
import hashlib
import json
import re
import requests
from alpaca_gex import client, pages, NY, day, ProbeError

OCC = 'https://marketdata.theocc.com/series-search?symbolType=U&symbol=GLD'


def parse_occ(body, today):
    if 'Series Search Results for GLD' not in body or 'Open Interest' not in body:
        raise ProbeError('occ_header')
    out = {}
    for line in body.splitlines():
        p = line.split()
        if not p or p[0] != 'GLD':
            continue
        if len(p) != 11 or p[6:8] != ['C', 'P'] or len(p[5]) != 3 or not all(
                v.isdigit() for v in p[1:6]+p[8:10]):
            raise ProbeError('occ_row')
        expiry = dt.date(*map(int, p[1:4]))
        if expiry < today:
            continue
        for side, oi in zip('CP', p[8:10]):
            key = f'GLD{expiry:%y%m%d}{side}{int(p[4]+p[5]):08d}'
            if key in out:
                raise ProbeError('duplicate_occ')
            out[key] = int(oi)
    if not out:
        raise ProbeError('occ_empty')
    return out


def alpaca(get, today):
    out, dates = {}, {}
    for batch in pages(get, 'contracts', 'option_contracts', list, underlying_symbols='GLD',
                       status='active', expiration_date_gte=str(today),
                       expiration_date_lte='2099-12-31', limit=1000):
        for row in batch:
            k = row['symbol']
            if not re.fullmatch(r'GLD[0-9]{6}[CP][0-9]{8}', k):
                continue
            expiry = day(row['expiration_date'])
            if (not expiry or expiry < today or k[3:9] != expiry.strftime('%y%m%d')
                    or k in out or row['underlying_symbol'] != 'GLD'
                    or row['type'] != {'C':'call','P':'put'}[k[9]]
                    or round(float(row['strike_price'])*1000) != int(k[10:])):
                raise ProbeError('contract_identity')
            v = row.get('open_interest')
            if v is not None and not str(v).isdigit():
                raise ProbeError('oi_invalid')
            out[k] = None if v is None else int(v)
            dates[k] = day(row.get('open_interest_date'))
    if not out:
        raise ProbeError('empty_alpaca')
    return out, dates


def fingerprint(rows):
    # Constant cohort for Dec 12-16. Positive entries avoid treating null as zero.
    subset = sorted((k,v) for k,v in rows.items() if k[3:9]=='261218'
                    and 300000 <= int(k[10:]) <= 400000 and v)
    return [len(subset), hashlib.sha256(json.dumps(subset).encode()).hexdigest() if subset else None]


def compare(o, a, dates, session):
    both = o.keys() & a.keys()
    known = {k for k in both if a[k] is not None}
    same = {k for k in known if a[k] == o[k]}
    dated = Counter(str(dates[k]) for k in known)
    return dict(occ=len(o), alpaca=len(a), common=len(both), comparable=len(known),
                occ_only=len(o)-len(both), alpaca_only=len(a)-len(both),
                missing_vs_positive=sum(o[k]>0 for k in both-known),
                missing_vs_zero=sum(o[k]==0 for k in both-known),
                exact=len(same), different=len(known-same),
                absolute_delta=sum(abs(o[k]-a[k]) for k in known),
                occ_oi=sum(o.values()), occ_oi_matched=sum(o[k] for k in same),
                date_histogram=dated, prior_close_count=dated[str(session)])


def oi_policy(occ_rows, previous, verified_session=None):
    """Only independent settlement evidence can establish the OCC as-of date.
    Alpaca never fills missing positions. Passing this check alone cannot enable forecasts.
    """
    if not occ_rows:
        reason = 'missing'
    elif verified_session is None:
        reason = 'unverified_session'
    elif verified_session != previous or type(previous) is not dt.date:
        reason = 'wrong_session'
    elif any(type(v) is not int or v < 0 for v in occ_rows.values()):
        reason = 'invalid_oi'
    else:
        reason = 'verified_previous_close'
    return dict(primary='OCC', comparison_only='Alpaca', status=reason,
                occ_asof=str(verified_session) if verified_session else None,
                forecast_use=False)


def run():
    now = dt.datetime.now(dt.timezone.utc)
    today = now.astimezone(NY).date()
    if not dt.date(2026,12,12) <= today <= dt.date(2026,12,16):
        raise ProbeError('outside_window')
    get = client()
    sessions = sorted(day(x['date']) for x in get('calendar',
        start=str(today-dt.timedelta(days=15)), end=str(today)))
    prev = max(d for d in sessions if d < today)
    res = requests.get(OCC, timeout=(6,45), allow_redirects=False)
    if res.status_code != 200:
        raise ProbeError(f'occ_http_{res.status_code}')
    o = parse_occ(res.text, today)
    a, dates = alpaca(get,today)
    print('OI_TIME', json.dumps(dict(start=now.isoformat(), end=dt.datetime.now(dt.timezone.utc).isoformat(),
        trading_day=today in sessions, previous=str(prev), **oi_policy(o, prev),
        occ_fingerprint=fingerprint(o), alpaca_fingerprint=fingerprint(a))))
    for label, days in [('ALL',None),('0DTE',0),('0_14',14)]:
        def select(rows):
            return {k:v for k,v in rows.items() if days is None or
                    k[3:9] <= (today+dt.timedelta(days=days)).strftime('%y%m%d')}
        print('OI_'+label, json.dumps(compare(select(o), select(a), dates, prev)))
    if not any(a[k] is not None for k in o.keys() & a.keys()):
        raise ProbeError('no_pairs')


if __name__ == '__main__':
    try:
        run()
    except Exception as exc:
        print('OI_FAILED', str(exc) if isinstance(exc, ProbeError) else type(exc).__name__)
        raise SystemExit(1)
