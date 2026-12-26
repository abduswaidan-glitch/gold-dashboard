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
check(F.sessions_between(D(2026, 11, 27), D(2026, 11, 30)) == 1 and F.sessions_between(D(2026, 12, 24), D(2027, 1, 29)) == 26
      and F.sessions_between(D(2026, 11, 30), D(2026, 11, 30)) == 0, "sessions: weekdays after the day up to first notice")

# ------------------------------------------------------------------ الوحدات والمقارنة
KG = 100_000 * F.OZ_KG * 100                      # مخزون مسجَّل = 10 ملايين أونصة بالكيلوغرام
comex = {"registered": [["2026-11-16", KG], ["2026-12-23", KG / 2]]}
months = {"2026-11-17": {"DEC 2026": 196_525, "FEB 2027": 140_526},
          "2026-11-27": {"DEC 2026": 17_329, "FEB 2027": 258_588},
          "2026-11-30": {"DEC 2026": 6_342, "FEB 2027": 262_659},
          "2026-12-24": {"DEC 2026": 87, "FEB 2027": 264_209}}
p = F.delivery_pressure(months, comex, D(2026, 12, 26))
check(p["contract"] == "FEB 2027" and p["first_notice"] == "2027-01-29" and p["sessions_left"] == 26 and p["asof"] == "2026-12-24",
      f"cycle: on 26 Dec the next delivery month is February 2027, 26 sessions before first notice ({p['contract']}, {p['sessions_left']})")
check(p["oz"] == 26_420_900 and p["registered_oz"] == 5_000_000 and abs(p["ratio"] - 5.28418) < 1e-4 and p["registered_date"] == "2026-12-23",
      f"units: 264,209 contracts x 100 oz against 5,000,000 registered ounces = 528% ({p['oz']}, {p['registered_oz']}, {p['ratio']})")
check(p["prev"]["contract"] == "DEC 2026" and p["prev"]["same"] is None and p["prev"]["first"][:3] == ["2026-11-17", 9, 196_525]
      and p["prev"]["eve"][:3] == ["2026-11-27", 1, 17_329] and abs(p["prev"]["eve"][3] - 0.17329) < 1e-4,
      "previous cycle: no row 26 sessions before its first notice, so no comparison; its record starts 9 sessions before, and the eve is shown")
check(all(r[0] < "2026-11-30" for r in F.delivery_pressure(months, comex, D(2026, 11, 20))["series"]) and
      F.delivery_pressure(months, comex, D(2026, 11, 20))["contract"] == "DEC 2026",
      "cycle: before 30 November the shown contract is December, and rows stop before first notice")
months["2027-01-15"] = {"FEB 2027": 180_000}
comex["registered"].append(["2027-01-15", KG / 2])
late = F.delivery_pressure(months, comex, D(2027, 1, 18))
check(late["sessions_left"] == 10 and late["prev"]["same"][:3] == ["2026-11-17", 9, 196_525],
      f"comparison: at 10 sessions left the nearest row of the previous cycle (9 sessions) is used ({late['prev']['same']})")
check(F.delivery_pressure(months, comex, D(2026, 11, 30))["contract"] == "FEB 2027", "cycle: on first notice day itself the shown contract moves to the next delivery month")
months["2027-01-13"] = {"FEB 2027": 200_000}
comex["registered"].append(["2027-01-13", KG / 2])
far = F.delivery_pressure({k: v for k, v in months.items() if k != "2027-01-15"}, comex, D(2027, 1, 14))
check(far["sessions_left"] == 12 and far["prev"]["same"] is None, "comparison: 12 against 9 working days is not the same point, so no comparison")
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
week = [d.isoformat() for d in days if d.weekday() < 5]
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
check(len(asked) >= 20, f"fetch: a long record with no monthly split is back-filled as far as the bulletin allows, not just the last week ({len(asked)} days asked)")
n = len(asked)
F.fetch_oi_daily()
check(len(asked) - n <= 1, f"fetch: a second run does not ask again for days it has ({len(asked) - n} new requests)")
check({r[0] for r in json.load(open(F.OI_DAILY))} >= set(week), "fetch: the daily record keeps its days")

# ------------------------------------------------------------------ لا يدخل التقرير الذكي
src = open(os.path.join(ROOT, "fetch_gold.py"), encoding="utf-8").read()
body = src[src.index("def ai_digest(d):"):src.index("\ndef ", src.index("def ai_digest(d):") + 10)]
check("delivery_pressure" not in body and "delivery_pressure" not in open(os.path.join(ROOT, "ai_pipeline.py"), encoding="utf-8").read(),
      "the indicator is not part of the AI report's inputs")

print(f"\n{len(FAILS)} failure(s)")
sys.exit(1 if FAILS else 0)
