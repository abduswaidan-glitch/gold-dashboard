"""سجل التقديرات وساعة المصادر (المرحلة 1 من «الرصد المبكر»). بلا شبكة، ببيانات اصطناعية، في مجلد مؤقت.
    python tests/test_clock.py

ما يثبته:
1) السجل لا يقبل إلا الإضافة: إعادة التشغيل لا تكرر سطرًا ولا تغيّر ما كُتب.
2) المحاسبة: عند صدور الرقم الرسمي يُقيَّم آخر تقدير سُجّل قبله، مرة واحدة، بالخطأ وخطأ «لا تغيير» والاتجاه والمفاجأة.
3) مراجعة الرقم الرسمي سطر جديد لا يمحو التقييم الأول، ولا تقدير يُسجَّل لهدف صدر رقمه.
4) ساعة المصادر: الحالات الأربع، ومنها مصدر ينجح اتصاله ويعيد بيانات قديمة، وإصدار COT فائت.
5) كل مصدر له «رُصد» في الصفحة له سطر في الساعة.
"""
import datetime as dt
import json
import os
import re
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


tmp = tempfile.mkdtemp(prefix="gold-clock-")
os.chdir(tmp)
F.log = lambda *a: None


def pack(cot_value, through, real=None, status="research"):
    n = {"cot_managed_money": {"kind": "estimate", "status": status, "reason": "not_better", "official": {"as_of": "2026-12-21", "value": 100000},
                               "estimate": {"as_of": "2026-12-28", "value": cot_value, "error_1sd": 12000, "data_through": through,
                                            "horizon_days": 7, "covers_full_week": through >= "2026-12-28"}}}
    if real:
        n["real_yield"] = {"kind": "estimate", "status": "display_only", "official": {"as_of": "2026-12-22", "value": 2.86},
                           "estimate": {"as_of": "2026-12-24", "value": real, "error_1sd_bp": 2.5, "sessions_ahead": 2}}
    return {"nowcasts": n}


def lines():
    return F.read_jsonl(F.EST_LEDGER)


# ------------------------------------------------------------------ 1) إضافة فقط
d = {"estimates": pack(104000, "2026-12-24", real=2.874), "cot_disagg": {"mm": [["2026-12-21", 130000, 30000, 0]]},
     "macro": {"real10": [["2026-12-22", 2.86]]}}
F.update_ledger(d, "2026-12-26T12:00:00+00:00")
first = open(F.EST_LEDGER, encoding="utf-8").read()
check(len(lines()) == 2 and {x["series"] for x in lines()} == {"cot_managed_money", "real_yield"}, "ledger: one line per estimate")
F.update_ledger(d, "2026-12-26T12:30:00+00:00")
check(open(F.EST_LEDGER, encoding="utf-8").read() == first, "append-only: a second run with the same inputs writes nothing")
r = next(x for x in lines() if x["series"] == "real_yield")
check(r["id"] == "real_yield|2026-12-24|2026-12-26T12:00:00+00:00" and r["inputs_through"] == "2026-12-24" and r["error_1sd"] == 0.025 and r["baseline"] == 2.86 and r["horizon"] == "2s"
      and r["issued_utc"] == "2026-12-26T12:00:00+00:00" and r["status"] == "display_only",
      f"ledger line: id, target, issue time, inputs date, value, error in the value's unit, baseline, horizon, status ({r})")
d["estimates"] = pack(107000, "2026-12-28")
F.update_ledger(d, "2026-12-29T12:00:00+00:00")
check(open(F.EST_LEDGER, encoding="utf-8").read().startswith(first) and len(lines()) == 3, "append-only: newer inputs add a line, the old lines stay byte for byte")
d["estimates"] = pack(107900, "2026-12-28")                             # المدخلات نفسها وقيمة جديدة (وصل OI اليومي بعد الإغلاق)
F.update_ledger(d, "2026-12-29T18:00:00+00:00")
F.update_ledger(d, "2026-12-29T18:30:00+00:00")
check([x["value"] for x in lines() if x["series"] == "cot_managed_money"] == [104000, 107000, 107900],
      "ledger: a changed value with the same inputs date is a new line, once")
d["estimates"] = pack(999999, dt.datetime.now(dt.timezone.utc).date().isoformat())
F.update_ledger(d, dt.datetime.now(dt.timezone.utc).replace(hour=0, minute=7, second=0, microsecond=0).isoformat())
check(999999 not in [x["value"] for x in lines()], "ledger: a COT estimate built on a price still trading is not logged")

# ------------------------------------------------------------------ 2) المحاسبة
d["cot_disagg"]["mm"].append(["2026-12-28", 139000, 30000, 0])        # الرسمي: 109,000، أي +9,000 عن 100,000
d["macro"]["real10"].append(["2026-12-24", 2.90])
d["estimates"] = {"nowcasts": {}}                                       # الرسمي حلّ محل التقدير
rows = F.update_ledger(d, "2026-12-30T20:37:00+00:00")
ev = {x["series"]: x for x in rows if x["type"] == "eval"}
c = ev["cot_managed_money"]
check(c["id"] == "cot_managed_money|2026-12-28|2026-12-29T18:00:00+00:00" and c["actual"] == 109000 and c["error"] == 1100 and c["baseline_error"] == 9000
      and c["direction_ok"] is True and c["surprise"] == 0.09 and c["complete"] is True and c["horizon"] == "7d",
      f"scoring: the last estimate before the official figure, its error, the no-change error, direction and surprise ({c})")
y = ev["real_yield"]
check(y["error"] == 0.026 and y["baseline_error"] == 0.04 and y["direction_ok"] is True and y["surprise"] == 1.04,
      f"scoring: real yield in its own unit ({y})")
before = open(F.EST_LEDGER, encoding="utf-8").read()
F.update_ledger(d, "2026-12-30T21:07:00+00:00")
check(open(F.EST_LEDGER, encoding="utf-8").read() == before, "scoring: each target is scored once")

# ------------------------------------------------------------------ 3) مراجعة، ولا تقدير بعد الصدور
d["cot_disagg"]["mm"][-1] = ["2026-12-28", 139500, 30000, 0]           # CFTC راجعت الرقم
rows = F.update_ledger(d, "2027-01-04T20:37:00+00:00")
rev = [x for x in rows if x["type"] == "revision"]
check(len(rev) == 1 and rev[0]["actual"] == 109500 and rev[0]["previous"] == 109000
      and [x for x in rows if x["type"] == "eval" and x["series"] == "cot_managed_money"][0]["actual"] == 109000
      and open(F.EST_LEDGER, encoding="utf-8").read().startswith(before),
      "revision: a revised official figure is a new line, the first score keeps the first figure")
rows2 = F.update_ledger(d, "2027-01-04T21:07:00+00:00")
check(len(rows2) == len(rows), "revision: logged once")
d["estimates"] = pack(111000, "2026-12-29")                             # تقدير متأخر لهدف صدر رقمه
check(len(F.update_ledger(d, "2027-01-04T21:37:00+00:00")) == len(rows), "no estimate is logged for a target whose official figure is out")
rec = F.estimate_record(rows)
check(rec["cot_managed_money"]["7d"] == {"n": 1, "mae": 1100, "mae_no_change": 9000, "direction_hits": 1, "direction_n": 1,
                                         "last": [{"target": "2026-12-28", "actual": 109000, "error": 1100, "baseline_error": 9000,
                                                   "surprise": 0.09, "direction_ok": True}]},
      f"live record: count, MAE against no change and direction per series and horizon ({rec.get('cot_managed_money')})")
open(F.EST_LEDGER, "a", encoding="utf-8").write("\n{broken\n")
check(len(lines()) == len(rows), "ledger: a blank or corrupt line is skipped, the log keeps working")

# ------------------------------------------------------------------ 4) ساعة المصادر
now = dt.datetime(2026, 12, 26, 12, tzinfo=dt.timezone.utc)
data = {"etf": {"GLD": [["2026-12-24", 1]]}, "comex": {"total": [["2026-12-10", 1]]}, "wgc_etf": [{"data_month": "2026-11"}],
        "countries": {"X": [["2026-10-01", 1]]}, "f13": {"periods": [{"p": "2026-06-30"}]},
        "cot_disagg": {"swap": [["2026-12-14", 1, 1, 0]]}, "noncomm": [["2026-12-21", 1, 1, 0, 1]],
        "cot_schedule": {"cot": {"missed": True}, "cot_legacy": {"missed": False}, "next": {"utc": "2026-12-30T20:30:00+00:00"}}}
ok = {"ok": True, "checked": "2026-12-26T11:37:00+00:00", "last_ok": "2026-12-26T11:37:00+00:00", "new": "2026-12-25T03:37:00+00:00"}
src = {"etf": ok, "comex": ok, "wgc": ok, "imf": ok, "f13": ok, "cot": ok, "cot_legacy": ok,
       "gex": {"ok": False, "error": "GLD SIP missing or ambiguous bar", "last_ok": "2026-12-25T14:07:01+00:00"},
       "macro": {"ok": False, "error": "data check: real yield: outside range"}, "calendar": {"ok": True}}
ck = F.source_clock(data, src, now)
st = {k: (v["state"], v["why"]) for k, v in ck.items()}
check(st["etf"] == ("ok", None) and ck["etf"]["age_days"] == 2 and ck["etf"]["within_horizon"] and ck["etf"]["first_seen"] == ok["new"]
      and not {"checked", "last_ok"} & set(ck["etf"]),
      f"clock: on time, with its age and first seen; no per-run timestamps, so data.json is not rewritten every cycle ({ck['etf']})")
check(st["comex"] == ("overdue", "older_than_usual") and ck["comex"]["age_days"] == 16,
      "clock: the fetch succeeds but returns old data -> the source did not update")
check(st["gex"] == ("failing", "fetch") and st["macro"] == ("bad", "data_check"), f"clock: fetch failing, and data rejected by its check ({st['gex']}, {st['macro']})")
check(st["cot"] == ("overdue", "release_missed") and st["cot_legacy"] == ("ok", None)
      and ck["cot"]["next_expected"] == "2026-12-30T20:30:00+00:00", "clock: a missed CFTC release, and the next release time")
check(ck["imf"]["age_days"] == 56 and st["imf"][0] == "ok" and ck["wgc"]["age_days"] == 26 and not ck["imf"]["within_horizon"],
      f"clock: monthly data aged from the end of its month ({ck['imf']['age_days']}, {ck['wgc']['age_days']})")
data1 = {"etf": {"GLD": [["2026-12-01", 1]]}, "countries": {"X": [["2026-12-01", 1]]}}
c1 = F.source_clock(data1, {"etf": ok, "imf": ok}, dt.datetime(2026, 12, 20, 12, tzinfo=dt.timezone.utc))
check(c1["etf"]["age_days"] == 19 and c1["etf"]["state"] == "overdue" and c1["imf"]["age_days"] == -11,
      f"clock: a daily source dated the 1st is aged from that day; only monthly series from month end ({c1['etf']['age_days']}, {c1['imf']['age_days']})")
json.dump({"daily": [["2026-12-18", 1.0]]}, open(F.PRICES_OUT, "w"))
cp = F.source_clock({}, {"price": ok}, now)["price"]
check(cp["latest"] == "2026-12-18" and cp["age_days"] == 8 and cp["state"] == "overdue", f"clock: the price source ages from its last priced day ({cp})")
check(ck["f13"]["age_days"] == 179 and st["f13"][0] == "ok" and st["calendar"] == ("ok", None), "clock: 13F inside its 185 days; a source with no date judged by its fetch")

# ------------------------------------------------------------------ 5) الصفحة والساعة
page = open(os.path.join(ROOT, "index.html"), encoding="utf-8").read()
badged = set(re.findall(r"seenChip\('(\w+)'", page))
check(badged and badged <= set(F.CLOCK), f"every source with a first-seen chip on the page has a clock row ({sorted(badged - set(F.CLOCK))})")
check(set(F.CLOCK) <= set(F.SECTIONS) | {"oi_daily", "vp"}, f"clock names are real sources ({sorted(set(F.CLOCK) - set(F.SECTIONS))})")
for name, lim in (("imf", 80), ("f13", 185), ("gex", 4)):
    check(F.CLOCK[name][1] == lim and re.search(rf"fresh\([^\n]{{0,80}}, {lim}\)", page), f"clock limit for {name} equals the page badge ({lim} days)")

print(f"\n{len(FAILS)} failure(s)")
sys.exit(1 if FAILS else 0)
