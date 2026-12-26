"""مؤشر ضغط تسليم COMEX (المرحلة 4 من «الرصد المبكر»). بلا شبكة.
    python tests/test_delivery.py

ما يثبته:
1) تحويل الوحدات: العقد 100 أونصة، والمخزون يُحوَّل من الكيلوغرام إلى الأونصة.
2) أول يوم إشعار وعدّ الجلسات، والمقارنة بالدورة السابقة عند العدد نفسه من الجلسات، وغيابها حين لا يكفي السجل.
3) النقل بين «مسجَّل» و«مؤهَّل» داخل المستودع نفسه لا يُحسب سحبًا.
4) الجلب يحفظ العقود المفتوحة لكل شهر عقد، ويستكمل الأيام التي ينقصها التفصيل.
5) المؤشر لا يدخل مدخلات التقرير الذكي.
"""
import datetime as dt
import json
import os
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
import fetch_gold as F            # noqa: E402

FAILS = []


def check(cond, msg):
    print(("PASS " if cond else "FAIL ") + msg)
    if not cond:
        FAILS.append(msg)


D = dt.date
check(F.first_notice(2027, 2) == D(2027, 1, 29) and F.first_notice(2026, 12) == D(2026, 11, 30) and F.first_notice(2026, 6) == D(2026, 5, 29),
      "first notice: the last weekday of the month before delivery (29 Jan 2027, 30 Nov 2026, 29 May 2026 as the 31st is a Sunday)")
check(F.sessions_between(D(2026, 11, 27), D(2026, 11, 30)) == 1 and F.sessions_between(D(2026, 12, 24), D(2027, 1, 29)) == 23
      and F.sessions_between(D(2026, 11, 25), D(2026, 11, 30)) == 2 and F.sessions_between(D(2026, 11, 30), D(2026, 11, 30)) == 0,
      "sessions: GC trade dates after the day up to first notice (26 weekdays less 25 Dec, 1 Jan and 18 Jan; Thanksgiving is not one)")

# ------------------------------------------------------------------ تقويم CME لعقد GC (من cmegroup.com في 26 ديسمبر 2026)
check(F.CME_HOLIDAYS == {"2026-01-01", "2026-01-19", "2026-02-16", "2026-04-03", "2026-05-25", "2026-06-19", "2026-07-03", "2026-09-07",
                         "2026-11-26", "2026-12-25", "2027-01-01", "2027-01-18", "2027-02-15", "2027-03-26", "2027-05-31", "2027-06-18",
                         "2027-07-05", "2027-09-06", "2027-11-25", "2027-12-24"},
      "CME calendar: the weekdays of 2026 and 2027 that carry no GC trade date on CME's trading-hours service")
check(not F.is_session(D(2027, 5, 31), "cme") and not F.is_session(D(2026, 11, 26), "cme") and not F.is_session(D(2027, 1, 2), "cme")
      and F.is_session(D(2027, 12, 31), "cme") and F.is_session(D(2026, 12, 28), "cme"),
      "CME calendar: Memorial Day and Thanksgiving are not GC sessions; 31 Dec 2027 and London's 28 Dec bank holiday are")
FND = {(2026, 12): D(2026, 11, 30), (2027, 2): D(2027, 1, 29), (2027, 4): D(2027, 3, 31), (2027, 6): D(2027, 5, 28),
       (2027, 8): D(2027, 7, 30), (2027, 10): D(2027, 9, 30), (2027, 12): D(2027, 11, 30)}     # CME product calendar, GC
check(all(F.first_notice(*k) == v for k, v in FND.items()),
      f"first notice: equals CME's published date for every delivery month, Dec 2026 to Dec 2027 (June 2027: 28 May, the 31st is Memorial Day) "
      f"({[str(F.first_notice(*k)) for k in FND]})")
check(F.gc_roll(D(2027, 5, 3)) == {"contract": "2027-06", "fnd": "2027-05-28", "days": 25, "warn": False},
      f"roll: the roll warning counts down to the same first notice day ({F.gc_roll(D(2027, 5, 3))})")
UTC = dt.timezone.utc
closed = [F._last_closed_session(dt.datetime(*a, tzinfo=UTC)) for a in ((2026, 12, 25, 23), (2026, 12, 28, 12), (2027, 1, 18, 23), (2026, 12, 29, 23))]
check(closed == ["2026-12-24", "2026-12-24", "2027-01-15", "2026-12-29"],
      f"last closed session: a holiday evening and the morning after still point at the last GC trade date ({closed})")

# ------------------------------------------------------------------ الوحدات والمقارنة
KG = 100_000 * F.OZ_KG * 100                      # مخزون مسجَّل = 10 ملايين أونصة بالكيلوغرام
comex = {"registered": [["2026-11-16", KG], ["2026-12-23", KG / 2]]}
months = {"2026-11-17": {"DEC 2026": 196_525, "FEB 2027": 140_526},
          "2026-11-27": {"DEC 2026": 17_329, "FEB 2027": 258_588},
          "2026-11-30": {"DEC 2026": 6_342, "FEB 2027": 262_659},
          "2026-12-24": {"DEC 2026": 87, "FEB 2027": 264_209}}
p = F.delivery_pressure(months, comex, D(2026, 12, 26))
check(p["contract"] == "FEB 2027" and p["first_notice"] == "2027-01-29" and p["sessions_left"] == 23 and p["asof"] == "2026-12-24",
      f"cycle: on 26 Dec the next delivery month is February 2027, 23 sessions before first notice ({p['contract']}, {p['sessions_left']})")
check(p["oz"] == 26_420_900 and p["registered_oz"] == 5_000_000 and abs(p["ratio"] - 5.28418) < 1e-4 and p["registered_date"] == "2026-12-23",
      f"units: 264,209 contracts x 100 oz against 5,000,000 registered ounces = 528% ({p['oz']}, {p['registered_oz']}, {p['ratio']})")
check(p["prev"]["contract"] == "DEC 2026" and p["prev"]["same"] is None and p["prev"]["first"][:3] == ["2026-11-17", 8, 196_525]
      and p["prev"]["eve"][:3] == ["2026-11-27", 1, 17_329] and abs(p["prev"]["eve"][3] - 0.17329) < 1e-4,
      "previous cycle: no row 23 sessions before its first notice, so no comparison; its record starts 8 sessions before (Thanksgiving is not one), and the eve is shown")
check(all(r[0] < "2026-11-30" for r in F.delivery_pressure(months, comex, D(2026, 11, 20))["series"]) and
      F.delivery_pressure(months, comex, D(2026, 11, 20))["contract"] == "DEC 2026",
      "cycle: before 30 November the shown contract is December, and rows stop before first notice")
months["2027-01-15"] = {"FEB 2027": 180_000}
comex["registered"].append(["2027-01-15", KG / 2])
late = F.delivery_pressure(months, comex, D(2027, 1, 18))
check(late["sessions_left"] == 9 and late["prev"]["same"][:3] == ["2026-11-17", 8, 196_525],
      f"comparison: at 9 sessions left (18 Jan is a holiday) the nearest row of the previous cycle (8 sessions) is used ({late['prev']['same']})")
check(F.delivery_pressure(months, comex, D(2026, 11, 30))["contract"] == "FEB 2027", "cycle: on first notice day itself the shown contract moves to the next delivery month")
months["2027-01-13"] = {"FEB 2027": 200_000}
comex["registered"].append(["2027-01-13", KG / 2])
far = F.delivery_pressure({k: v for k, v in months.items() if k != "2027-01-15"}, comex, D(2027, 1, 14))
check(far["sessions_left"] == 11 and far["prev"]["same"] is None, "comparison: 11 against 8 sessions is not the same point, so no comparison")
check(F.delivery_pressure({"2026-12-24": {"JAN 2027": 5}}, comex, D(2026, 12, 26)) is None, "no row for the next delivery month -> no indicator")

# ------------------------------------------------------------------ النقل ليس سحبًا
oz = lambda n: n * F.OZ_KG
deps = {"A": [["2026-12-01", oz(1000), oz(500)], ["2026-12-02", oz(600), oz(900)], ["2026-12-03", oz(500), oz(900)]],
        "B": [["2026-12-01", oz(200), oz(300)], ["2026-12-02", oz(350), oz(200)], ["2026-12-03", oz(360), oz(200)]]}
f = F.registered_flows(deps)
check(f == {"from": "2026-12-01", "to": "2026-12-03", "to_eligible": 400, "left": 100, "from_eligible": 100, "arrived": 60},
      f"flows: 400 oz moved to eligible is not a withdrawal; only the 100 oz with no matching rise left the vaults ({f})")
net = sum(s[-1][1] - s[0][1] for s in deps.values()) / F.OZ_KG
check(abs(net - (f["arrived"] + f["from_eligible"] - f["left"] - f["to_eligible"])) < 1e-6, "flows: the four parts add up to the change in registered stock")
check(F.registered_flows({"A": [["2026-12-01", 1, 1]]}) is None, "flows: one report only -> nothing to say")
deps["C"] = [["2026-12-02", oz(500), 0], ["2026-12-03", oz(500), 0]]                 # مستودع يظهر داخل النافذة
deps["A"] = deps["A"][:2]                                                          # ومستودع يختفي من آخر تقرير
g = F.registered_flows(deps)
net = (oz(500) + oz(360) - oz(1000) - oz(200)) / F.OZ_KG
check(g["arrived"] == 560 and g["left"] == 600 and abs(net - (g["arrived"] + g["from_eligible"] - g["left"] - g["to_eligible"])) < 1e-6,
      f"flows: a depository that appears or drops out of the report is counted from and to zero, and the parts still add up ({g})")

# ------------------------------------------------------------------ الجلب يحفظ تفصيل الأشهر
tmp = tempfile.mkdtemp()
os.chdir(tmp)
os.makedirs("data")
days = [dt.date.today() - dt.timedelta(days=i) for i in range(1, 9)]
week = [d.isoformat() for d in days if F.is_session(d, "cme")]
json.dump([[d, 400_000, 100_000] for d in week], open(F.OI_DAILY, "w"))       # سجل قديم بلا تفصيل أشهر
asked = []


class Resp:
    def __init__(self, day):
        self.day = day

    def json(self):
        return {"totals": {"atClose": "371,689", "totalVolume": "75,247"},
                "monthData": [{"month": "DEC 2026", "atClose": "87"}, {"month": "FEB 2027", "atClose": "264,209"}]}


def fake(url, headers=None):
    asked.append(url.split("/")[-2])
    return Resp(asked[-1])


F.browser_get, F.log = fake, lambda *a: None
F.fetch_oi_daily()
stored = json.load(open(F.OI_MONTHS))
check(len(stored) >= len(week) and all(stored[d] == {"DEC 2026": 87, "FEB 2027": 264_209} for d in week),
      f"fetch: days already in the record but without the monthly split are asked again and stored ({len(stored)} days)")
old = [dt.date.today() - dt.timedelta(days=i) for i in range(1, 46)]
json.dump([[d.isoformat(), 400_000, 100_000] for d in old if d.weekday() < 5], open(F.OI_DAILY, "w"))   # ترقية: سجل طويل بلا تفصيل أشهر
os.remove(F.OI_MONTHS)
asked.clear()
F.fetch_oi_daily()
check(not set(asked) & {h.replace("-", "") for h in F.CME_HOLIDAYS}, "fetch: a day with no GC trade date is never asked for")
check(len(asked) >= 20, f"fetch: a long record with no monthly split is back-filled as far as the bulletin allows, not just the last week ({len(asked)} days asked)")
n = len(asked)
F.fetch_oi_daily()
check(len(asked) - n <= 1, f"fetch: a second run does not ask again for days it has ({len(asked) - n} new requests)")
check({r[0] for r in json.load(open(F.OI_DAILY))} >= set(week), "fetch: the daily record keeps its days")

# ------------------------------------------------------------------ حدث اقتصادي في يوم بلا جلسة GC
sess, d = [], D(2027, 1, 19)
while len(sess) < 45:
    if F.is_session(d, "cme"):
        sess.append(d.isoformat())
    d -= dt.timedelta(days=1)
json.dump({"daily": [[s, 2000 + 7 * (i % 5) + i] for i, s in enumerate(sorted(sess))]}, open(F.PRICES_OUT, "w"))
F.calendar_reactions({"events": [{"utc": "2027-01-18T13:30:00+00:00", "title": "holiday release", "weight": 3}]})
ev = json.load(open(F.CAL_LOG))[0]
check(ev.get("session") == "2027-01-19", f"calendar: an event on a day with no GC trade date is measured on the next session ({ev.get('session')})")

# ------------------------------------------------------------------ لا يدخل التقرير الذكي
src = open(os.path.join(ROOT, "fetch_gold.py"), encoding="utf-8").read()
body = src[src.index("def ai_digest(d):"):src.index("\ndef ", src.index("def ai_digest(d):") + 10)]
check("delivery_pressure" not in body and "delivery_pressure" not in open(os.path.join(ROOT, "ai_pipeline.py"), encoding="utf-8").read(),
      "the indicator is not part of the AI report's inputs")

print(f"\n{len(FAILS)} failure(s)")
sys.exit(1 if FAILS else 0)
