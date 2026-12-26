"""اختبارات COT بجدول CFTC الرسمي (20 ديسمبر 2026)، بلا شبكة، على نسخة مؤقتة لا تكتب في المستودع.

ما تثبته:
1) الجدول: كل إصدار يغطي تاريخ مراكزه (الأربعاء = الإثنين السابق، والجمعة أو الإثنين المؤجَّل بعطلة = الأربعاء السابق،
   وقبل 16 ديسمبر 2026 = ثلاثاء الأسبوع)، وتاريخ الإصدار منفصل عن تاريخ المراكز.
2) موعد الفحص: إصدار 18 ديسمبر الفائت يُستدرك فورًا، والجدول يجعل الفحص مستحقًا 23 ديسمبر 21:30 بتوقيت فيينا (15:30
   نيويورك)، ولا موعد في عطلة 25 ديسمبر غير المدرجة.
2ب) ما تنشره CFTC خارج جدولها: مراقبة خفيفة كل تشغيل (طلب واحد نحو 40 بايت) تجلبه في التشغيل التالي، وإن فشلت
   المراقبة يعمل الجدول وحده. وتاريخ الإصدار وأساسه (في الموعد، متأخر، مبكر، خارج الجدول) من لحظة تحديث CFTC نفسها.
3) جلب تقرير 16 ديسمبر الرسمي (Disaggregated، Futures Only، COMEX Gold): صافي Managed Money = 106,910 عقدًا.
4) المقارنة الأسبوعية بتاريخ المراكز: تقرير 16 ديسمبر يُقارن بمراكز 8 ديسمبر لا بإصدار 14 ديسمبر، ومؤشر COT بنافذة زمنية.
5) تقدير التقرير القادم يستهدف تاريخ المراكز التالي في الجدول، وسجل دقته على أسابيع بتاريخ المراكز.
"""
import datetime as dt
import json
import os
import shutil
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
FAILS = []


def check(ok, msg):
    print(("PASS " if ok else "FAIL ") + msg)
    if not ok:
        FAILS.append(msg)


tmp = tempfile.mkdtemp(prefix="cot_")
os.chdir(tmp)
os.makedirs("data", exist_ok=True)
sys.path.insert(0, ROOT)
import fetch_gold as F  # noqa: E402

F.log = lambda *a, **k: None
UTC, VIE = dt.timezone.utc, F.ZoneInfo("Europe/Vienna")


def vie(y, m, d, hh, mm, ss=0):
    return dt.datetime(y, m, d, hh, mm, ss, tzinfo=VIE).astimezone(UTC)


# ------------------------------------------------------------------ 1) الجدول
pairs = {"2026-12-04": "2026-12-01", "2026-12-11": "2026-12-08", "2026-12-16": "2026-12-14", "2026-12-18": "2026-12-16",
         "2026-12-23": "2026-12-21", "2026-12-30": "2026-12-28", "2027-01-04": "2026-12-30", "2027-01-06": "2027-01-04",
         "2027-06-21": "2027-06-16", "2027-11-15": "2027-11-10", "2027-11-17": "2027-11-15", "2027-12-27": "2027-12-22"}
bad = {r: (F.cot_positions_of(r), p) for r, p in pairs.items() if F.cot_positions_of(r) != p}
check(not bad, f"schedule: each release covers its positions date, holiday-delayed Mondays included ({bad or 'all match'})")
check("2026-12-25" not in F.COT_RELEASES and "2026-12-23" in F.COT_RELEASES and F.COT_RELEASES[-1] == "2027-12-29",
      "schedule: copied from the CFTC page (no release on 25 Dec 2026; the list runs to 29 Dec 2027)")
check(F.cot_release_of("2026-12-16") == ("2026-12-18", "schedule") and F.cot_release_of("2026-12-14") == ("2026-12-16", "schedule")
      and F.cot_release_of("2026-11-24") == ("2026-11-27", "rule"),
      "release date kept apart from positions date: 16 Dec positions released 18 Dec; older Tuesdays by the Friday rule")
check(F.cot_release_utc("2026-12-23") == vie(2026, 12, 23, 21, 30) and F.cot_release_utc("2027-06-21").hour == 19,
      "release time: 15:30 New York = 21:30 Vienna in winter, 19:30 UTC in summer")

# ------------------------------------------------------------------ 2) موعد الفحص
now = vie(2026, 12, 20, 9, 39)
check(F.cot_due("2026-12-14", now, checked="2026-12-18T19:07:01+00:00"),
      "due: on 20 Dec with positions of 14 Dec, the 18 Dec release is missed and is fetched now")
check(not F.cot_due("2026-12-16", now, checked=now.isoformat()), "due: with 16 Dec positions, nothing until the next release")
check(not F.cot_due("2026-12-16", vie(2026, 12, 23, 21, 29, 59)) and F.cot_due("2026-12-16", vie(2026, 12, 23, 21, 30)),
      "due: the next check starts on 23 Dec at 21:30 Vienna, not a second earlier")
check(not F.cot_due("2026-12-21", vie(2026, 12, 23, 22, 0)), "due: once 21 Dec positions are in, no more checks")
check(not F.cot_due("2026-12-21", vie(2026, 12, 25, 22, 0)), "due: no check on 25 Dec, a holiday with no listed release")
late = vie(2026, 12, 26, 12, 0)
check(not F.cot_due("2026-12-16", late, checked=(late - dt.timedelta(hours=1)).isoformat())
      and F.cot_due("2026-12-16", late, checked=(late - dt.timedelta(hours=3)).isoformat()),
      "due: more than 48 hours late, every 3 hours instead of every run")


class Resp:
    def __init__(self, data):
        self._d = data

    def json(self):
        return self._d


probe = {"latest": "2026-12-16", "fail": False, "n": 0}


def fake_get(url, params=None, **k):
    if url == F.COT_PROBE_URL and (params or {}).get("$select", "").startswith("max("):
        probe["n"] += 1
        if probe["fail"]:
            raise RuntimeError("HTTP 429")
        return Resp([{"latest": probe["latest"] + "T00:00:00.000"}])
    raise AssertionError(f"unexpected request {url}")


F.get = fake_get
F._COT_PROBE.clear()
probe["n"] = 0
check(F.is_due("cot", {"checked": "2026-12-18T19:07:01+00:00"}, {"cot_disagg": {"swap": [["2026-12-14", 1, 1, 1]]}}, now=now)
      and F.is_due("cot_legacy", {}, {"noncomm": [["2026-12-14", 1, 1, 1]]}, now=now) and probe["n"] == 1,
      f"is_due: CFTC has 16 Dec, we have 14 Dec: both COT sources fetch now, from one small watch request ({probe['n']})")

# ------------------------------------------------------------------ 2ب) ما تنشره CFTC خارج جدولها
F._COT_PROBE.clear()
probe.update(latest="2026-12-18")                            # تاريخ مراكز لا يغطيه أي إصدار في الجدول
t = vie(2026, 12, 21, 10, 7)
check(F.is_due("cot", {}, {"cot_disagg": {"swap": [["2026-12-16", 1, 1, 1]]}}, now=t),
      "watch: a report outside the CFTC schedule (positions 18 Dec, on 21 Dec) is fetched at the next run")
F._COT_PROBE.clear()
probe.update(latest="2026-12-16")
check(not F.is_due("cot", {}, {"cot_disagg": {"swap": [["2026-12-16", 1, 1, 1]]}}, now=vie(2026, 12, 23, 21, 37)),
      "watch: at 21:37 on 23 Dec, if CFTC has nothing new yet, no full download; it comes when the watch sees it")
F._COT_PROBE.clear()
probe.update(fail=True)
check(F.is_due("cot", {}, {"cot_disagg": {"swap": [["2026-12-16", 1, 1, 1]]}}, now=vie(2026, 12, 23, 21, 37))
      and (F._COT_PROBE.clear() or not F.is_due("cot", {}, {"cot_disagg": {"swap": [["2026-12-16", 1, 1, 1]]}}, now=t)),
      "watch failing (HTTP 429): back to the CFTC schedule alone (due 23 Dec 21:30, not on 21 Dec)")
probe.update(fail=False)

U = dt.datetime(2026, 12, 18, 20, 30, 17, tzinfo=UTC)          # rowsUpdatedAt الفعلي لمجموعة البيانات في CFTC
lab = F.cot_release_label
check(lab("2026-12-16", U, "2026-12-16") == {"utc": "2026-12-18T20:30:00+00:00", "basis": "schedule", "listed": "2026-12-18"}
      and lab("2026-12-16", U + dt.timedelta(hours=3), "2026-12-16")["basis"] == "late"
      and lab("2026-12-16", U - dt.timedelta(days=1), "2026-12-16")["basis"] == "early"
      and lab("2026-12-18", vie(2026, 12, 21, 18, 0), "2026-12-18") == {"utc": "2026-12-21T17:00:00+00:00", "basis": "off_schedule", "listed": None}
      and lab("2026-12-14", U, "2026-12-16")["basis"] == "schedule",
      "release basis from CFTC's own update time: on schedule, late, early, outside the schedule; older rows of a catch-up by the schedule")
labels = {"2026-12-18": lab("2026-12-18", vie(2026, 12, 21, 18, 0), "2026-12-18")}
info2 = F.cot_schedule_info({"cot_disagg": {"swap": [["2026-12-18", 1, 1, 1]]}, "noncomm": [["2026-12-16", 1, 1, 1]], "cot_releases": labels},
                            vie(2026, 12, 21, 19, 0))
check(info2["cot"] == {"positions": "2026-12-18", "release": "2026-12-21", "basis": "off_schedule", "missed": False}
      and F.cot_release_of("2026-12-18", labels) == ("2026-12-21", "off_schedule"),
      f"page data: an off-schedule report shows its real release date and basis ({info2['cot']})")


def meta_get(url, params=None, **k):
    if url == F.COT_META_URL:
        return Resp({"rowsUpdatedAt": int(U.timestamp())})
    return fake_get(url, params, **k)


F.get = meta_get
dd = {"cot_disagg": {"swap": [["2026-12-08", 1, 1, 1], ["2026-12-14", 1, 1, 1], ["2026-12-16", 1, 1, 1]]}}
F.cot_label_new(dd, "2026-12-08", now)
check(dd["cot_releases"]["2026-12-16"]["basis"] == "schedule" and dd["cot_releases"]["2026-12-14"]["utc"] == "2026-12-16T20:30:00+00:00",
      "catch-up after a stop: 14 and 16 Dec labelled from the schedule and CFTC's update time, not from the day we saw them")

# ------------------------------------------------------------------ 3) تقرير 16 ديسمبر الرسمي
def row(day, pl, ps, sl, ss, sp, ml, ms, msp):
    return {"report_date_as_yyyy_mm_dd": f"{day}T00:00:00.000", "cftc_contract_market_code": "088691",
            "prod_merc_positions_long": str(pl), "prod_merc_positions_short": str(ps),
            "swap_positions_long_all": str(sl), "swap__positions_short_all": str(ss), "swap__positions_spread_all": str(sp),
            "m_money_positions_long_all": str(ml), "m_money_positions_short_all": str(ms), "m_money_positions_spread": str(msp)}


official = [row("2026-12-16", 13314, 13466, 21714, 211937, 15851, 131231, 24321, 34253),     # cftc.gov/dea/futures/other_lf.htm
            row("2026-12-14", 12828, 13549, 22431, 211103, 14653, 132002, 24373, 33774),     # الفروق المنشورة «من 14 ديسمبر»
            row("2026-12-08", 12500, 13600, 22000, 210000, 14000, 124338, 25487, 31380)]


seen = {}
F.get = lambda url, params=None, **k: (seen.update(params or {}) or Resp(official))
out = F.fetch_cot()
mm = out["cot_disagg"]["mm"]
check(mm[-1][0] == "2026-12-16" and mm[-1][1] - mm[-1][2] == 106910 and out["banks"]["latest"]["date"] == "2026-12-16",
      f"COMEX Gold, Futures Only, 16 Dec 2026: Managed Money net long {mm[-1][1] - mm[-1][2]:,} contracts")
check("report_date_as_yyyy_mm_dd >=" in seen.get("$where", "") and int(seen.get("$limit", 0)) >= 1500,
      f"history depth by time (14 years), not 700 rows that twice-weekly reports would halve ({seen.get('$where')})")

# ------------------------------------------------------------------ 3 مكرر) قفل المصدر والأعمدة الإلزامية (المرحلة 0، 26 ديسمبر 2026)
def _cot_rows(kind, **last):
    """أسبوعان بأعمدة CFTC الحقيقية. last يغيّر أحدث صف؛ القيمة None تحذف الحقل كما يفعل Socrata مع الفارغ."""
    dis = {"swap_positions_long_all": 5, "swap__positions_short_all": 4, "swap__positions_spread_all": 1, "prod_merc_positions_long": 3,
           "prod_merc_positions_short": 9, "m_money_positions_long_all": 8, "m_money_positions_short_all": 2, "m_money_positions_spread": 1}
    leg = {"noncomm_positions_long_all": 8, "noncomm_positions_short_all": 2, "noncomm_postions_spread_all": 1, "open_interest_all": 50,
           "comm_positions_long_all": 7, "comm_positions_short_all": 9, "nonrept_positions_long_all": 1, "nonrept_positions_short_all": 1}
    rows = [{"report_date_as_yyyy_mm_dd": d + "T00:00:00.000", **{k: str(v) for k, v in (dis if kind == "dis" else leg).items()}}
            for d in ("2026-12-16", "2026-12-14")]
    for k, v in last.items():
        if v is None:
            rows[0].pop(k)
        else:
            rows[0][k] = v
    return rows


def _serve(answers):
    asked = []
    def g(url, params=None, **k):
        asked.append(url.rsplit("/", 1)[-1])
        a = answers.get(asked[-1])
        if a is None:
            raise RuntimeError("HTTP 503")
        return Resp(a)
    F.get = g
    return asked


def _raises(fn):
    try:
        fn()
    except Exception as e:      # noqa: BLE001
        return str(e) or repr(e)
    return ""


asked = _serve({"kh3c-gbw2.json": _cot_rows("dis")})
err = _raises(F.fetch_cot)
check(err and asked == ["72hh-3qpy.json"], f"source lock: Futures-only down -> the fetch fails, Futures+Options is never asked ({asked}, {err[:60]})")
asked = _serve({"jun7-fc8e.json": _cot_rows("leg")})
err = _raises(F.fetch_cot_legacy)
check(err and asked == ["6dca-aqww.json"], f"source lock: same for the Legacy report ({asked})")
_serve({"72hh-3qpy.json": _cot_rows("dis"), "6dca-aqww.json": _cot_rows("leg"), "jun7-fc8e.json": _cot_rows("leg", open_interest_all="77")})
a, b = F.fetch_cot(), F.fetch_cot_legacy()
check(a["cot_disagg"]["source"] == "72hh-3qpy" and b["noncomm_source"] == "6dca-aqww" and b["noncomm"][-1][4] == 50 and b["oi_fo"][-1][1] == 77,
      "source id stored with each series; Futures+Options open interest stays a separate, deliberate series")
no_oi = [{k: v for k, v in r.items() if k != "open_interest_all"} for r in _cot_rows("leg")]
_serve({"6dca-aqww.json": no_oi})
check("open_interest" in _raises(F.fetch_cot_legacy), "columns: open interest gone from every row -> clear failure, not zeros")
_serve({"6dca-aqww.json": _cot_rows("leg", open_interest_all=None)})
check(_raises(F.fetch_cot_legacy), "columns: open interest empty in the newest report only -> failure, the report is not dropped silently")
_serve({"6dca-aqww.json": _cot_rows("leg", nonrept_positions_long_all="0"), "jun7-fc8e.json": _cot_rows("leg")})
z = F.fetch_cot_legacy()["noncomm"][-1]
check(z[0] == "2026-12-16" and z[7] == 0, "columns: an explicit zero is a value and the report stays")
_serve({"72hh-3qpy.json": [{k: v for k, v in r.items() if k != "m_money_positions_spread"} for r in _cot_rows("dis")]})
check("msp" in _raises(F.fetch_cot), "columns: a missing Managed Money column fails with its name")

# ------------------------------------------------------------------ 4) المقارنة الأسبوعية
recs = [["2026-11-24", 0, 0, 0], ["2026-12-01", 0, 0, 0], ["2026-12-08", 124338, 25487, 0], ["2026-12-14", 132002, 24373, 0],
        ["2026-12-16", 131231, 24321, 0], ["2026-12-21", 0, 0, 0], ["2026-12-28", 0, 0, 0], ["2026-12-30", 0, 0, 0]]
wb = {recs[i][0]: (recs[j][0] if (j := F.cot_week_back(recs, i, 1)) is not None else None) for i in range(1, len(recs))}
check(wb["2026-12-16"] == "2026-12-08" and wb["2026-12-14"] == "2026-12-08" and wb["2026-12-21"] == "2026-12-14"
      and wb["2026-12-30"] == "2026-12-21" and recs[F.cot_week_back(recs, 4, 3)][0] == "2026-11-24",
      f"weekly comparison by positions date, never 'the previous release' ({wb})")
check((131231 - 24321) - (124338 - 25487) == 8059, "16 Dec weekly change = against 8 Dec (+8,059), not against 14 Dec (-719)")
long_recs = [[(dt.date(2024, 1, 2) + dt.timedelta(weeks=k)).isoformat(), 100 + k, 0, 0] for k in range(100)]
d0 = dt.date.fromisoformat(long_recs[-1][0])
for k in range(1, 60):                                    # بعدها تقريران في الأسبوع (الإثنين والأربعاء)
    mon = d0 + dt.timedelta(days=6 + 7 * (k - 1))
    long_recs += [[mon.isoformat(), 300, 0, 0], [(mon + dt.timedelta(days=2)).isoformat(), 300, 0, 0]]
long_recs[-1][1] = 50
cut = (dt.date.fromisoformat(long_recs[-1][0]) - dt.timedelta(weeks=26)).isoformat()
want = [r for r in long_recs if r[0] > cut]
check(F.cot_since(long_recs, 26) == want and len(want) > 40 and F._cot_index(long_recs, 26) == 0,
      f"COT index window by time: 26 weeks of dates hold {len(want)} twice-weekly reports, not the last 26 rows")

# ------------------------------------------------------------------ 5) التقدير
start = dt.date(2019, 1, 1)
weeks = [start + dt.timedelta(weeks=k) for k in range(410)]                            # ثلاثاءات حتى 8 ديسمبر 2026
weeks = [w for w in weeks if w <= dt.date(2026, 12, 8)] + [dt.date(2026, 12, 14), dt.date(2026, 12, 16)]
import random  # noqa: E402
rnd = random.Random(20261220)
mmr, ncr, daily, px, oi = [], [], [], 2000.0, 400000
for w in weeks:
    oi += rnd.randint(-9000, 9000)
    mmr.append([w.isoformat(), 120000 + rnd.randint(-15000, 15000), 30000 + rnd.randint(-5000, 5000), 0])
    ncr.append([w.isoformat(), 0, 0, 0, oi])
day0 = start - dt.timedelta(days=10)
while day0 <= dt.date(2026, 12, 19):
    if day0.weekday() < 5:
        px *= 1 + rnd.gauss(0, 0.01)
        daily.append([day0.isoformat(), round(px, 2)])
    day0 += dt.timedelta(days=1)
json.dump({"daily": daily}, open(F.PRICES_OUT, "w"))
d = {"cot_disagg": {"mm": mmr}, "noncomm": ncr, "oi_daily": []}
n1 = F.nowcast_cot(d)
check(n1 and n1["next_positions_date"] == "2026-12-21" and n1["next_release_date"] == "2026-12-23" and n1["horizon_days"] == 5
      and n1["last_release_date"] == "2026-12-18",
      f"estimate after 16 Dec: next positions 21 Dec, released 23 Dec, horizon 5 days ({n1 and n1.get('next_positions_date')})")
check(n1["track_record_104w"]["n"] >= 100, f"estimate accuracy on weeks by positions date ({n1['track_record_104w']['n']} weeks)")
d14 = {"cot_disagg": {"mm": mmr[:-1]}, "noncomm": ncr[:-1], "oi_daily": []}
n0 = F.nowcast_cot(d14)
check(n0 and n0["next_positions_date"] == "2026-12-16" and n0["horizon_days"] == 2,
      "estimate with 14 Dec as latest: the coming report is 16 Dec positions (2 days), not 21 Dec")

# ------------------------------------------------------------------ 6) ما تعرضه الصفحة
info = F.cot_schedule_info({"cot_disagg": {"swap": [["2026-12-14", 1, 1, 1]]}, "noncomm": [["2026-12-16", 1, 1, 1]]}, now)
check(info["cot"] == {"positions": "2026-12-14", "release": "2026-12-16", "basis": "schedule", "missed": True}
      and info["cot_legacy"]["missed"] is False and info["next"]["release"] == "2026-12-23"
      and info["next"]["positions"] == "2026-12-21" and info["next"]["utc"] == "2026-12-23T20:30:00+00:00",
      f"page data: positions and release dates per source, a missed release flagged, next release 23 Dec ({info['cot']})")

os.chdir(ROOT)
shutil.rmtree(tmp, ignore_errors=True)
print(f"\n{len(FAILS)} failure(s)")
sys.exit(1 if FAILS else 0)
