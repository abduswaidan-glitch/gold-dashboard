"""Research rehearsal before the daily GLD report. Only non-price diagnostics leave memory."""
import datetime as dt
import json
import os
from collections import Counter

import requests
from alpaca_gex import NY, client, day, number, pages, stamp
from oi_audit import OCC, parse_occ, oi_policy
from fetch_gold import TRADYTICS_URL

UTC = dt.timezone.utc


def read(url, **kwargs):
    r = requests.get(url, timeout=(5, 30), allow_redirects=False, **kwargs)
    if r.status_code != 200:
        raise ValueError('bad response')
    return r


def sources(today):
    get = client()
    def calendar():
        dates = sorted(day(x['date']) for x in get('calendar',
                       start=str(today-dt.timedelta(days=15)), end=str(today)))
        return today in dates, max(d for d in dates if d < today)

    def options():
        out = {}
        for page in pages(get, 'chain','snapshots',dict,feed='indicative',
                          expiration_date_gte=str(today),expiration_date_lte='2099-12-31',limit=1000):
            if out.keys() & page.keys():
                raise ValueError('duplicate')
            out.update(page)
        return out

    def gld():
        h = {'APCA-API-KEY-ID':os.environ['ALPACA_API_KEY'],
             'APCA-API-SECRET-KEY':os.environ['ALPACA_SECRET_KEY']}
        q = read('https://data.alpaca.markets/v2/stocks/GLD/quotes/latest',
                 headers=h, params={'feed':'iex'}).json()['quote']
        if not 0 < float(q['bp']) <= float(q['ap']):
            raise ValueError('invalid GLD')
        return q

    def gc():
        meta = read('https://query1.finance.yahoo.com/v8/finance/chart/GC=F',
                    params={'range':'1d','interval':'1m'}, headers={'User-Agent':'Mozilla/5.0'}
                    ).json()['chart']['result'][0]['meta']
        if not number(meta['regularMarketPrice'],0):
            raise ValueError('invalid GC')
        return dt.datetime.fromtimestamp(meta['regularMarketTime'],UTC).isoformat()

    def comparison():
        data = read(TRADYTICS_URL,params={'apiKey':os.environ['TRADYTICS_API_KEY'],
                    'symbol':'GLD','greek':'gamma','by':'strike'}).json()['data']
        if data.get('unit') != 'usd_per_1pct_move' or not data.get('rows'):
            raise ValueError('invalid comparison')
        return day(data['date'])

    return dict(calendar=calendar,occ=lambda:parse_occ(read(OCC).text,today),
                tradytics=comparison,options=options,gld=gld,gc=gc)


def metrics(occ, chain, now):
    c = Counter()
    today = now.astimezone(NY).date()
    for symbol, oi in occ.items():
        snap = chain.get(symbol) or {}
        q = snap.get('latestQuote') or {}
        t = stamp(q.get('t'),now)
        trade = stamp((snap.get('latestTrade') or {}).get('t'),now)
        bid, ask = number(q.get('bp'),0), number(q.get('ap'),0)
        valid = bool(bid and ask and ask >= bid)
        morning = bool(t and t.date()==today and dt.time(7,30)<=t.time()<dt.time(9,25))
        recent = bool(morning and valid and (now-t).total_seconds()<=300)
        gamma = number((snap.get('greeks') or {}).get('gamma'),0)
        iv = number(snap.get('impliedVolatility'),0)
        c.update(contracts=1, snapshot=int(bool(snap)), two_sided=int(valid),
                 morning_quotes=int(morning), morning_valid_5m=int(recent),
                 morning_trades=int(bool(trade and trade.date()==today and
                                      dt.time(7,30)<=trade.time()<dt.time(9,25))),
                 oi_total=oi, oi_with_recent_quote=oi if recent else 0,
                 oi_recent_with_gamma_iv=oi if recent and gamma is not None and iv else 0)
    return dict(c)


def before_model(collect, reader):
    """Call the report reader only with a separately approved, newly built payload."""
    report = collect()
    if report.get('blocked') != [] or report.get('errors') != [] or report.get('forecast_use') is not True:
        return report
    if not report.get('validated_payload'):
        raise ValueError('missing approved snapshot')
    return reader(report['validated_payload'])


def rehearse(fetch, clock):
    # No cached input, no fall-through to the previous report on failure.
    result, errors = {}, []
    start = clock()
    for key in ('calendar','occ','tradytics','options','gld','gc'):
        try:
            result[key] = fetch[key]()
            if not result[key]:
                errors.append(key)
        except Exception:
            errors.append(key)
    end = clock()
    ny = end.astimezone(NY)
    today = ny.date()
    trading, prev = result.get('calendar') or (False,None)
    occ, chain = result.get('occ') or {}, result.get('options') or {}
    policy = oi_policy(occ,prev)
    blocks = ['unavailable_'+e for e in errors]
    if not trading or start.astimezone(NY).date()!=today:
        blocks.append('invalid_session')
    if ny.time() >= dt.time(9):
        blocks.append('after_target')
    if not policy['forecast_use']:
        blocks.append('occ_'+policy['status'])
    times = {key:stamp(value,end) for key,value in
             [('gld',(result.get('gld') or {}).get('t')),('gc',result.get('gc'))]}
    ages = {k:int((end-t).total_seconds()) if t else None for k,t in times.items()}
    for k,age in ages.items():
        if age is None or age>300:
            blocks.append('missing_or_old_'+k)
    if None not in ages.values() and abs(ages['gc']-ages['gld'])>60:
        blocks.append('underlying_skew')
    # No validated exposure engine or verified OPRA feed yet. Never release raw snapshots.
    blocks.extend(['indicative_feed','greek_time_unknown','engine_pending'])
    report = dict(start=start.isoformat(),end=end.isoformat(),previous=str(prev),
                  tradytics_session=str(result.get('tradytics')),ages_sec=ages,
                  errors=errors,blocked=blocks,forecast_use=False)
    for label, days in [('all',None),('near',14),('same_day',0)]:
        subset = {k:v for k,v in occ.items() if days is None or
                  k[3:9] <= (today+dt.timedelta(days=days)).strftime('%y%m%d')}
        report[label] = metrics(subset,chain,end)
    return report


if __name__ == '__main__':
    clock = lambda: dt.datetime.now(UTC)
    today = clock().astimezone(NY).date()
    if not dt.date(2026,12,12)<=today<=dt.date(2026,12,16):
        raise SystemExit('outside audit window')
    report = before_model(lambda:rehearse(sources(today),clock),None)
    print('GLD_PREFLIGHT',json.dumps(report))
    raise SystemExit(int(bool(report['errors'])))
