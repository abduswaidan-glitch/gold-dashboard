"""اختبارات تمركز المضاربين في الدولار (CFTC COT لعقود مؤشر الدولار، 21 ديسمبر 2026)، بلا شبكة، على نسخة مؤقتة.

ما تثبته:
1) الجلب برمز العقد 098662 لا بالاسم: CFTC غيّرت اسم السوق في فبراير 2022، والتاريخ يبقى متصلًا عبر الاسمين.
2) تقرير 16 ديسمبر الرسمي (Legacy، Futures Only): صافي Non-Commercial = 34,039 − 16,422 = +17,617 عقدًا. ومن TFF:
   Leveraged Funds = +1,386، وAsset Managers = +22,006.
3) المقارنة الأسبوعية بتاريخ المراكز: 16 ديسمبر يُقارن بمراكز 8 ديسمبر (+5,871)، والإصدار السابق (14 ديسمبر) منفصل (+115).
4) الموعد: المراقبة نفسها لتقرير الذهب. وإن جاء إصدار بلا عقد الدولار، لا يُعاد الطلب كل تحديث بل بعد 3 ساعات تقريبًا،
   وإن فشلت المراقبة يعمل جدول CFTC وحده.
5) العرض فقط: لا يدخل usd_cot في التقرير الذكي ولا التقديرات ولا مرشح الاتجاه.

القيم الرسمية: 8 و14 و16 ديسمبر 2026 من publicreporting.cftc.gov (6dca-aqww وgpe5-46if). ما قبلها في هذا الملف مُصطنع
لملء التاريخ فقط، ولا يُختبر رقمه.
"""
import ast
import datetime as dt
import os
import re
import shutil
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
FAILS = []


def check(ok, msg):
    print(("PASS " if ok else "FAIL ") + msg)
    if not ok:
        FAILS.append(msg)


tmp = tempfile.mkdtemp(prefix="usdcot_")
os.chdir(tmp)
os.makedirs("data", exist_ok=True)
sys.path.insert(0, ROOT)
import fetch_gold as F  # noqa: E402

F.log = lambda *a, **k: None
UTC, VIE = dt.timezone.utc, F.ZoneInfo("Europe/Vienna")
OLD, NEW = "U.S. DOLLAR INDEX - ICE FUTURES U.S.", "USD INDEX - ICE FUTURES U.S."


def vie(y, m, d, hh, mm, ss=0):
    return dt.datetime(y, m, d, hh, mm, ss, tzinfo=VIE).astimezone(UTC)


# ------------------------------------------------------------------ fixture
OFFICIAL_LEGACY = {"2026-12-08": (30770, 19024, 0, 53106), "2026-12-14": (33352, 15850, 0, 52999),
                   "2026-12-16": (34039, 16422, 1805, 53870)}
OFFICIAL_TFF = {"2026-12-16": {"lev": (17166, 15780, 982), "am": (23848, 1842, 852)}}


def dates():
    d, out = dt.date(2020, 12, 1), []           # ثلاثاء أسبوعيًا (مُصطنع) حتى 1 ديسمبر 2026، ثم الرسمية
    while d <= dt.date(2026, 12, 1):
        out.append(d.isoformat())
        d += dt.timedelta(days=7)
    return out + sorted(OFFICIAL_LEGACY)


def legacy_row(d, i):
    long, short, spread, oi = OFFICIAL_LEGACY.get(d) or (25000 + (i * 37) % 9000, 18000 + (i * 53) % 8000, 900, 50000)
    return {"report_date_as_yyyy_mm_dd": d + "T00:00:00.000", "market_and_exchange_names": OLD if d < "2022-02-08" else NEW,
            "cftc_contract_market_code": "098662", "noncomm_positions_long_all": str(long),
            "noncomm_positions_short_all": str(short), "noncomm_postions_spread_all": str(spread),
            "open_interest_all": str(oi), "change_in_noncomm_long_all": "999999"}


def tff_row(d, i):
    o = OFFICIAL_TFF.get(d) or {"lev": (15000 + (i * 41) % 7000, 14000 + (i * 29) % 6000, 500),
                                "am": (20000 + (i * 17) % 4000, 3000, 400)}
    return {"report_date_as_yyyy_mm_dd": d + "T00:00:00.000", "market_and_exchange_names": OLD if d < "2022-02-08" else NEW,
            "lev_money_positions_long": str(o["lev"][0]), "lev_money_positions_short": str(o["lev"][1]),
            "lev_money_positions_spread": str(o["lev"][2]), "asset_mgr_positions_long": str(o["am"][0]),
            "asset_mgr_positions_short": str(o["am"][1]), "asset_mgr_positions_spread": str(o["am"][2]),
            "change_in_lev_money_long": "999999"}


D = dates()
LEG = [legacy_row(d, i) for i, d in enumerate(D)]
TFF = [tff_row(d, i) for i, d in enumerate(D)]


class Resp:
    def __init__(self, data):
        self.data = data

    def json(self):
        return self.data


asked = []


def fake_get(url, params=None, **k):
    where = (params or {}).get("$where", "")
    asked.append((url.rsplit("/", 1)[-1], where))
    code = re.search(r"cftc_contract_market_code='(\d+)'", where)
    since = re.search(r"report_date_as_yyyy_mm_dd >= '([\d-]+)'", where)
    rows = LEG if "6dca-aqww" in url else TFF if "gpe5-46if" in url else []
    if not code or code.group(1) != "098662":
        return Resp([])
    rows = [r for r in rows if not since or r["report_date_as_yyyy_mm_dd"][:10] >= since.group(1)]
    return Resp(sorted(rows, key=lambda r: r["report_date_as_yyyy_mm_dd"], reverse=True)[:int(params.get("$limit", 99999))])


F.get = fake_get

# ------------------------------------------------------------------ 1) و2) الجلب والقيم الرسمية
out = F.fetch_cot_usd()["usd_cot"]
nc = out["noncomm"]
check(all(w.startswith("cftc_contract_market_code='098662'") and "market_and_exchange_names" not in w for _, w in asked)
      and {u for u, _ in asked} == {"6dca-aqww.json", "gpe5-46if.json"},
      f"fetched by contract code 098662 from Legacy and TFF, never by market name ({asked[:2]})")
gaps = [(a[0], b[0]) for a, b in zip(nc, nc[1:]) if (dt.date.fromisoformat(b[0]) - dt.date.fromisoformat(a[0])).days > 7]
check(out["names"] == [OLD, NEW] and any(r[0] == "2022-02-01" for r in nc) and any(r[0] == "2022-02-08" for r in nc) and not gaps,
      f"history continuous across the February 2022 rename ({len(nc)} reports, gaps {gaps or 'none'})")
s = out["summary"]["noncomm"]
check(nc[-1] == ["2026-12-16", 34039, 16422, 1805, 53870] and s["net"] == 17617 and s["positions_date"] == "2026-12-16",
      f"16 Dec official: non-commercial net = 34,039 - 16,422 = +17,617 contracts ({s['net']:+,})")
check(out["summary"]["lev"]["net"] == 1386 and out["summary"]["am"]["net"] == 22006,
      "16 Dec official TFF: Leveraged Funds +1,386, Asset Managers +22,006")
check(s["net_change_1w"] == 5871 and s["net_change_1w_from"] == "2026-12-08"
      and s["net_change_since_previous_report"] == 115 and s["previous_positions_date"] == "2026-12-14",
      "weekly change by positions date: vs 8 Dec = +5,871; vs the previous release (14 Dec) = +115, kept apart")
ix = s["index_3y"]
check(ix and 0 <= ix["value"] <= 100 and ix["weeks"] == 156 and ix["from"] > "2023-12-01"
      and ix["n"] == len(F.cot_since(nc, 156)),
      f"3-year position in range by time, not by row count ({ix})")
check(s["net_pct_oi"] == round(17617 / 53870 * 100, 1) and s["oi"] == 53870, "net as % of open interest (32.7%)")
check(all(len(v) <= len(F.cot_since(F.cot_records(TFF, ["lev_money_positions_long", "lev_money_positions_short",
                                                        "lev_money_positions_spread"]), 160)) for v in out["tff"].values()),
      "TFF kept to about 3 years (enough for the range), Legacy keeps the long record")

# TFF يفشل: Legacy يبقى
F.get = lambda url, params=None, **k: (_ for _ in ()).throw(RuntimeError("down")) if "gpe5" in url else fake_get(url, params)
o2 = F.fetch_cot_usd()["usd_cot"]
check(o2["summary"]["noncomm"]["net"] == 17617 and "lev" not in o2["summary"],
      "TFF down: non-commercial still published, the TFF figures are simply absent")
_load, F.load = F.load, lambda p, d=None: {"usd_cot": {"tff": out["tff"]}} if p == F.OUT else _load(p, d)
check(F.fetch_cot_usd()["usd_cot"]["tff"] == out["tff"], "TFF down with a stored series: the last one stays, with its own dates")
F.load = _load
F.get = fake_get

# ------------------------------------------------------------------ data check
check(F.check_data("cot_usd", {"usd_cot": out}) == [], "data check passes on the official data")
bad = {"usd_cot": {**out, "noncomm": nc[:-1] + [["2026-12-16", -5, 16422, 0, 53870]]}}
check(any("negative" in x or "outside" in x for x in F.check_data("cot_usd", bad)), "data check rejects negative positions")

# ------------------------------------------------------------------ 4) الموعد
prev = {"usd_cot": {"noncomm": [r for r in nc if r[0] <= "2026-12-14"]}}
now = vie(2026, 12, 21, 9, 7)
F._COT_PROBE.clear()
F.get = lambda url, params=None, **k: Resp([{"latest": "2026-12-16T00:00:00.000"}])
st = {}
due1 = F.is_due("cot_usd", st, prev, now=now)
st["checked"] = now.isoformat()                                  # التشغيل جلب ولم يجد عقد الدولار (حالة نادرة)
F._COT_PROBE.clear()
due2 = F.is_due("cot_usd", st, prev, now=now + dt.timedelta(minutes=30))
F._COT_PROBE.clear()
due3 = F.is_due("cot_usd", st, prev, now=now + dt.timedelta(hours=3))
check(due1 and not due2 and due3,
      f"watch: CFTC shows 16 Dec, stored 14 Dec -> fetch; if the dollar contract is missing, retry after ~3 hours ({due1}, {due2}, {due3})")
F._COT_PROBE.clear()
check(not F.is_due("cot_usd", {}, {"usd_cot": {"noncomm": nc}}, now=now), "nothing new at CFTC: no fetch")
F._COT_PROBE.clear()
F.get = lambda url, params=None, **k: (_ for _ in ()).throw(RuntimeError("probe down"))
check(F.is_due("cot_usd", {}, {"usd_cot": {"noncomm": nc}}, now=vie(2026, 12, 23, 21, 30))
      and not F.is_due("cot_usd", {}, {"usd_cot": {"noncomm": nc}}, now=vie(2026, 12, 23, 21, 29, 59)),
      "watch down: the CFTC schedule alone (due 23 Dec 21:30 Vienna, not a second earlier)")
F.get = fake_get

info = F.cot_schedule_info({"usd_cot": {"noncomm": nc}}, vie(2026, 12, 21, 9, 7))
check(info.get("cot_usd") == {"positions": "2026-12-16", "release": "2026-12-18", "basis": "schedule", "missed": False},
      f"page data: positions 16 Dec, released 18 Dec, nothing missed ({info.get('cot_usd')})")
check(F.latest_of("cot_usd", {"usd_cot": {"noncomm": nc}}) == "2026-12-16" and "cot_usd" in F.SECTIONS
      and "cot_usd" not in F.MAJOR, "registered as a source; not a major report (no new AI report on its own)")

# ------------------------------------------------------------------ 5) العرض فقط
src = open(os.path.join(ROOT, "fetch_gold.py"), encoding="utf-8").read()
tree = ast.parse(src)
fns = [n for n in tree.body if isinstance(n, ast.FunctionDef)]
users = {n.name for n in fns if "usd_cot" in ast.get_source_segment(src, n)}
allowed = {"fetch_cot_usd", "usd_cot_summary", "latest_of", "check_data"}
ai = open(os.path.join(ROOT, "ai_pipeline.py"), encoding="utf-8").read()
check(users <= allowed and "usd_cot" not in ai and fns,
      f"display only: usd_cot read nowhere but its fetch, summary, freshness and data check ({sorted(users)})")

os.chdir(ROOT)
shutil.rmtree(tmp, ignore_errors=True)
print(f"\n{len(FAILS)} failure(s)")
sys.exit(1 if FAILS else 0)
