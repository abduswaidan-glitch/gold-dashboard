#!/usr/bin/env python3
"""اختبارات التقرير الذكي بعد إعادة البناء (الدليل 3.1): خط الأساس، وجدول الأرقام، وتدقيق البيانات، وبوابة الحكم مع
إعادة واحدة، والقالب، والبوابة النهائية، وعدم تسرّب الحزمة المخفية.

    python tests/test_ai_pipeline.py

بلا شبكة ولا طلب مدفوع: كل ردّ نموذج هنا وهمي، والوحدة لا تتصل بأي خادم.
"""
import copy
import datetime as dt
import json
import os
import re
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
import ai_pipeline as ap  # noqa: E402

FAILS = []
TODAY = dt.date(2026, 12, 5)
SECRET_NUM = 987654.321              # داخل الحزمة المخفية فقط
SECRET_INT = 4242421


def check(cond, name):
    print(("ok   " if cond else "FAIL ") + name)
    if not cond:
        FAILS.append(name)


def digest():
    return {
        "gold_price_usd_oz": {"last": 3810.8, "close": 3810.8, "close_date": "2026-12-04", "change_1w_pct": 4.7},
        "cot_contracts": {"managed_money": {"date": "2026-12-01", "net": 92294, "net_change_1w": -9117}},
        "futures_positioning": {"oi_1w": {"from": "2026-11-24", "to": "2026-12-01", "oi_change": -23830, "read": "short_covering"},
                                "oi_daily_reads": [{"sessions": 1, "to": "2026-12-03", "oi_change": 831, "read": "new_longs"},
                                                   {"sessions": 5, "to": "2026-12-03", "oi_change": -24580, "read": "short_covering"}],
                                "roll": {"next_expiry": "2027-02-24"}},
        "gold_etfs": {"GLD": {"date": "2026-12-03", "holdings_t": 1032.72, "flow_20d_t": -7.79}},
        "global_gold_etfs_wgc_latest_month": {"data_month": "2026-10", "global_flow_usd_bn": 2.7,
                                              "regions": {"north_america": {"flow_usd_bn": -0.512}},
                                              "headline_ar": "تدفقات بلغت 2.7 مليار دولار"},
        "central_banks": {"as_of": "2026-09-01", "total_t": 31314.12},
        "us_10y_real_yield_tips_pct": {"date": "2026-12-02", "value": 2.91},
        "us_10y_nominal_yield_pct": {"date": "2026-12-02", "value": 5.07},
        "dollar_index_dxy": {"date": "2026-12-04", "value": 104.926},
        "fed_and_inflation": {"fed_upper": ["2026-12-04", 4.0], "next_meeting": "2026-12-16"},
        "comex_vaults": {"date": "2026-12-02", "total_t": 698.19},
        "gld_options_gamma": {"asof": "2026-11-19T21:07:01+00:00", "total_m": -1150.8},
        "institutions_13f_latest_quarter": {"quarter_end": "2026-06-30", "total_t": 884.14},
        "statistical_direction_filter": {"asof": "2026-12-03", "signal": "none",
                                         "bands": [{"k": 1.0, "lo": 3692.5, "hi": 3849.3, "cover": 71.9}]},
        "economic_calendar": {"upcoming_14d": [{"title": "CPI m/m", "forecast": "0.3%", "previous": "0.4%",
                                                "vienna": "Wed 2026-12-09 14:30"}]},
        "your_track_record": {"scored_reports": 21, "avg_brier": 0.649},
        "hidden_nowcasts": {"note": "PRIVATE", "cot_managed_money": {"est": SECRET_NUM, "n": SECRET_INT}},
        "hidden_correlations": {"note": "PRIVATE", "r": SECRET_NUM},
    }


def judge_obj(**kw):
    o = {"data_audit": [{"id": "gld_options_gamma.total_m", "note": "لقطة GEX قديمة"}],
         "news": [{"date": "2026-12-04", "url": "https://www.reuters.com/a", "grade": 2, "fact": "NFP rose 92K"},
                  {"date": "2026-12-04", "url": "https://blog.example.com/b", "grade": 3, "fact": "rumour"}],
         "drivers": [{"section": "us_10y_real_yield_tips_pct", "evidence_ids": ["us_10y_real_yield_tips_pct.value"],
                      "basis": "official", "direction": "down", "why": "ارتفاع العائد الحقيقي يضغط على الذهب"},
                     {"section": "cot_contracts", "evidence_ids": ["cot_contracts.managed_money.net", "news[0]"],
                      "basis": "official", "direction": "unclear", "why": "المضاربون قلّصوا صافي المراكز"}],
         "probabilities": {"up": 28, "flat": 50, "down": 22},
         "prob_reason": "قريبة من المعدل التاريخي", "flip": "عودة العائد الحقيقي إلى الانخفاض"}
    o.update(kw)
    return o


def resp(obj, stop="end_turn"):
    text = obj if isinstance(obj, str) else json.dumps(obj, ensure_ascii=False)
    return {"stop_reason": stop, "content": [{"type": "thinking", "thinking": ""}, {"type": "text", "text": text}]}


def daily_series():
    """سلسلة مصطنعة: 250 جلسة ثابتة ثم قفزات معروفة، لنتيجة يمكن حسابها باليد."""
    d0, rows, p = dt.date(2008, 1, 1), [], 100.0
    for i in range(400):
        day = d0 + dt.timedelta(days=i)
        if day.weekday() >= 5:
            continue
        rows.append([day.isoformat(), p])
        p = p * (1.01 if (i // 30) % 2 == 0 else 0.99)
    return rows


# ---------------------------------------------------------------- خط الأساس

def manual_rate(rows, warmup=200):
    ds = [dt.date.fromisoformat(r[0]) for r in rows]
    c = {"up": 0, "flat": 0, "down": 0}
    for j in range(warmup, len(rows)):
        due = ds[j] + dt.timedelta(days=14)
        if due >= ds[-1]:
            break
        k = max(i for i in range(len(ds)) if ds[i] <= due)
        r = rows[k][1] / rows[j][1] - 1
        c["up" if r > 0.02 else "down" if r < -0.02 else "flat"] += 1
    n = sum(c.values())
    return {k: round(v / n * 100, 1) for k, v in c.items()}, n


rows = daily_series()
b = ap.baseline_rate(rows)
m, n = manual_rate(rows)
check(b and b["n"] == n and all(b[k] == m[k] for k in m), "baseline: 14 calendar days, close on/before due, ±2%, after 200 sessions")
check(b and abs(b["up"] + b["flat"] + b["down"] - 100) < 0.2, "baseline: shares sum to 100")
real = os.path.join(ROOT, "prices.json")
if os.path.exists(real):
    rb = ap.baseline_rate(json.load(open(real)).get("daily") or [])
    check(rb and rb["n"] > 4000 and 25 < rb["up"] < 35 and 45 < rb["flat"] < 55, f"baseline on prices.json in the measured range: {rb}")

# ---------------------------------------------------------------- جدول الأرقام وتدقيق البيانات

g = digest()
table = ap.number_table(g)
check(not any(k.split(".")[0] in ap.HIDDEN + ap.JUDGE_ONLY for k in table), "table: no hidden or track-record ids")
check(SECRET_NUM not in [e["v"] for e in table.values()], "table: no hidden value")
check(table.get("fed_and_inflation.fed_upper[1]", {}).get("date") == "2026-12-04", "table: [date, value] pairs carry their date")
check(table.get("economic_calendar.upcoming_14d[0].forecast", {}).get("v") == "0.3%", "table: numeric strings kept")
check(table.get("economic_calendar.upcoming_14d[0].title", {}).get("kind") == "text", "table: event title as a text token")
check("global_gold_etfs_wgc_latest_month.headline_ar" not in table, "table: free text from data is not a token")

audit = ap.data_audit(g, TODAY)
st = {r["section"]: r for r in audit["rows"]}
check(st["futures_positioning"]["date"] == "2026-12-03", "audit: future dates (contract expiry) are not the data date")
check(st["global_gold_etfs_wgc_latest_month"]["age_days"] == 35, "audit: monthly data dated at month end")
check(st["gld_options_gamma"]["status"] == "older_than_horizon", "audit: stale GEX snapshot is older than the horizon")
check(st["cot_contracts"]["status"] == "within_horizon", "audit: COT within the horizon")
check(not audit["conflicts"], "audit: no conflict when GLD and WGC agree and COT and daily OI agree")
g2 = copy.deepcopy(g)
g2["gold_etfs"]["GLD"]["flow_20d_t"] = 5.0
g2["futures_positioning"]["oi_daily_reads"][1]["read"] = "new_shorts"
g2.pop("comex_vaults")
a2 = ap.data_audit(g2, TODAY)
check({c["kind"] for c in a2["conflicts"]} == {"gld_vs_wgc", "cot_vs_daily_oi"}, "audit: both source conflicts detected")
check(a2["missing"] == ["comex_vaults"], "audit: missing input named")

# ---------------------------------------------------------------- بوابة الحكم

sections = {s for s in g if s not in ap.HIDDEN + ap.JUDGE_ONLY}
ok, errs = ap.gate_judge(resp(judge_obj()), table, sections)
check(ok is not None and not errs, f"gate_judge: valid output passes {errs}")
bad = {
    "sum": judge_obj(probabilities={"up": 30, "flat": 50, "down": 22}),
    "range": judge_obj(probabilities={"up": 120, "flat": -10, "down": -10}),
    "float": judge_obj(probabilities={"up": 28.5, "flat": 50, "down": 21.5}),
    "audit_id": judge_obj(data_audit=[{"id": "no.such.id", "note": "ملاحظة"}]),
    "hidden_id": judge_obj(drivers=[{"section": "cot_contracts", "evidence_ids": ["hidden_nowcasts.cot_managed_money.est"],
                                     "basis": "estimate", "direction": "down", "why": "تقدير"}]),
    "section": judge_obj(drivers=[{"section": "hidden_nowcasts", "evidence_ids": ["cot_contracts.managed_money.net"],
                                   "basis": "official", "direction": "down", "why": "سبب"}]),
    "grade3_top": judge_obj(drivers=[{"section": "cot_contracts", "evidence_ids": ["news[1]"], "basis": "official",
                                      "direction": "down", "why": "خبر"}]),
    "digit": judge_obj(prob_reason="العائد عند 2.91"),
    "indic_digit": judge_obj(flip="فوق ٤٣٨٢"),
    "ar_word": judge_obj(flip="إن ارتفع العائد ثلاثة أسابيع"),
    "ar_word_prefixed": judge_obj(prob_reason="هبط بالمئة تقريبًا"),
    "en_word": judge_obj(prob_reason="up five percent"),
    "ar_quarter_amount": judge_obj(prob_reason="ارتفع ربع نقطة"),
    "hidden_name": judge_obj(prob_reason="بحسب hidden_nowcasts"),
    "url": judge_obj(news=[{"date": "2026-12-04", "url": "javascript:x", "grade": 2, "fact": "x"}]),
    "no_drivers": judge_obj(drivers=[]),
}
for name, obj in bad.items():
    o, e = ap.gate_judge(resp(obj), table, sections)
    check(o is None and e, f"gate_judge rejects {name}: {e}")
for stop in ("refusal", "max_tokens", "pause_turn"):
    o, e = ap.gate_judge(resp(judge_obj(), stop=stop), table, sections)
    check(o is None and e == [f"stop_reason={stop}"], f"gate_judge: stop_reason {stop} is rejected before parsing")
for note in ("بيانات ربع سنوية", "تقرير ربع سنوي", "منذ الربع الماضي"):    # «ربع» اسم فترة لا عدد (8 ديسمبر)
    o, e = ap.gate_judge(resp(judge_obj(data_audit=[{"id": "cot_contracts", "note": note}])), table, sections)
    check(o is not None and not e, f"gate_judge: period word in «{note}» passes {e}")
for aid in ("gld_options_gamma.as_of", "cot_contracts", "news[0]"):    # تاريخ أو قسم أو خبر: ليست أرقامًا في الجدول
    o, e = ap.gate_judge(resp(judge_obj(data_audit=[{"id": aid, "note": "ملاحظة"}])), table, sections)
    check(o is not None and not e, f"gate_judge: data_audit id {aid} under a public section passes {e}")
for aid in ("hidden_nowcasts.cot_managed_money.est", "your_track_record.avg_brier"):
    o, e = ap.gate_judge(resp(judge_obj(data_audit=[{"id": aid, "note": "ملاحظة"}])), table, sections)
    check(o is None and e == ["data_audit[0]:id"], f"gate_judge: data_audit id {aid} outside public sections rejected {e}")
o, e = ap.gate_judge(resp('{"probabilities": '), table, sections)
check(o is None and e == ["json"], "gate_judge: broken JSON rejected")
check(ap.gate_judge(resp(judge_obj(prob_reason="خبر NFP يدعم الدولار")), table, sections)[0] is not None,
      "gate_judge: Latin abbreviations are not numbers")

# إعادة واحدة فقط، وكل طلب يُعدّ
calls = []


def fake(seq):
    def call(system, user):
        calls.append(user)
        return seq[min(len(calls) - 1, len(seq) - 1)]
    return call


calls.clear()
out, e, n = ap.run_judge(fake([resp(bad["sum"]), resp(judge_obj())]), "sys", "U", table, sections)
check(out is not None and n == 2 and "probabilities:sum=102" in calls[1] and calls[1].startswith("U"),
      "run_judge: one retry names the failed check, as a fresh request")
calls.clear()
sec = next(k for k in table if "." in k).split(".")[0]
full = [k for k in table if k.startswith((sec + ".", sec + "["))][:3]
by_sec = judge_obj()
by_sec["drivers"][0]["evidence_ids"] = [sec]
out, e, n = ap.run_judge(fake([resp(by_sec), resp(judge_obj())]), "sys", "U", table, sections)
check(out is not None and n == 2 and f"{sec} -> {', '.join(full)}" in calls[1] and "a section key is not an id" in calls[1],
      "run_judge: a bare section key in the evidence is named on retry with full ids from the table")
calls.clear()
out, e, n = ap.run_judge(fake([resp(bad["sum"])]), "sys", "U", table, sections)
check(out is None and n == 2 and len(calls) == 2 and e, "run_judge: never more than two paid calls in one run")
calls.clear()
rej = []
out, e, n = ap.run_judge(fake([resp(bad["sum"]), resp(judge_obj())]), "sys", "U", table, sections, rej)
check(out is not None and len(rej) == 1 and rej[0]["attempt"] == 1 and "probabilities:sum=102" in rej[0]["errors"]
      and rej[0]["output"]["probabilities"] == bad["sum"]["probabilities"],
      "run_judge: a rejected attempt keeps its failed checks and the judge's output (lab only)")
calls.clear()
_, lab_bad, st_bad = ap.run(g, rows, TODAY, fake([resp(bad["sum"])]), "claude-opus-5-5", owner_prompt="OWNER",
                            now_utc=dt.datetime(2026, 12, 5, 14, tzinfo=dt.timezone.utc))
check(st_bad["stage"] == "gate_judge" and lab_bad["judge"] is None and [r["attempt"] for r in lab_bad["rejected"]] == [1, 2],
      "lab: both rejected attempts are logged when the judge gate fails")
calls.clear()
out, e, n = ap.run_judge(fake([resp(judge_obj())]), "sys", "U", table, sections)
check(out is not None and n == 1, "run_judge: no retry when the first output passes")
# الحكم يرى الملخص: مسار نصي في قسم عام دليل مقبول، ومسار في الحزمة المخفية مرفوض (8 ديسمبر)
# 8 ديسمبر: مجموعة حقيقية في قسم عام دليل مقبول (رفضها كلّف تقريري اليوم طلبًا ثانيًا)؛ القسم وحده ومجموعة مخفية مرفوضان
for ev, ok in (("futures_positioning.oi_daily_reads[1].read", True), ("hidden_nowcasts.cot_managed_money.est", False),
               ("futures_positioning.oi_daily_reads", True), ("futures_positioning.oi_daily_reads[1]", True),
               ("futures_positioning", False), ("hidden_nowcasts.cot_managed_money", False), ("futures_positioning.no_such", False)):
    calls.clear()
    jo = judge_obj()
    jo["drivers"][1]["evidence_ids"] = ["cot_contracts.managed_money.net", ev]
    _, _, st_ev = ap.run(g, rows, TODAY, fake([resp(jo)]), "claude-opus-5-5",
                         now_utc=dt.datetime(2026, 12, 5, 14, tzinfo=dt.timezone.utc))
    check((st_ev["stage"] != "gate_judge") == ok, f"run: evidence {ev} {'passes' if ok else 'is rejected'} ({st_ev['stage']})")

# ---------------------------------------------------------------- القالب والبوابة النهائية والملء

page, lab, status = ap.run(g, rows, TODAY, fake([resp(judge_obj())]), "claude-opus-5-5", owner_prompt="OWNER",
                           now_utc=dt.datetime(2026, 12, 5, 14, tzinfo=dt.timezone.utc))
check(status["ok"] and page is not None, f"run: published {status}")
blob = json.dumps(page, ensure_ascii=False)
check(not re.search(r"\{[^{}]*\}", " ".join(t for _, t in ap._texts(page))), "fill: no token left")
check(str(SECRET_NUM) not in blob and str(SECRET_INT) not in blob and "PRIVATE" not in blob, "page: no hidden number or text")
base = ap.baseline_rate(rows)
check(f"{base['up']}٪" in page["summary"] and f"{base['flat']}٪" in page["summary"], "summary: official = code base rate")
check("28٪" not in blob and "22٪" not in blob, "page: the judge's probabilities are not shown (lab only)")
check(lab["judge"]["probabilities"] == {"up": 28, "flat": 50, "down": 22}, "lab: the judge's reading is logged")
check(lab["fingerprint"] == ap.pipeline_fingerprint("claude-opus-5-5", "OWNER"), "lab: fingerprint logged with each report")
import hashlib  # noqa: E402
check(lab["input_sha256"] == hashlib.sha256(calls[0].encode("utf-8")).hexdigest()[:16], "lab: the hash of what was actually sent to the judge")
A = lambda date, ok, fp="a", forced=False, tag="": {"date": date, "fingerprint": fp, "status": {"ok": ok}, "forced": forced, "tag": tag}
picked = ap.scored_attempts([A("d1", False), A("d1", True, tag="first"), A("d1", True, tag="second"), A("d2", True, forced=True),
                             A("d2", True, tag="sched"), A("d2", True, fp="b", tag="other policy")])
check([p["tag"] for p in picked] == ["first", "sched", "other policy"],
      "scoring rule: per policy and day, the first published report that was not forced by hand; failed attempts stay out")
check(any(ap.EARLY_NONE in t for t in page["drivers"]), "drivers: a section without a numeric early estimate says so (item 9)")
check(any("2026-12-09 14:30" in t and "0.3%" in t and "0.4%" in t for t in page["events"]), "events: time, forecast and previous")
check(page["sources"][0]["host"] == "www.reuters.com" and "fact" not in page["sources"][0], "sources: host and link, no fact text")
check(any("أقدم من أفق التوقع" in t for t in page["audit"]), "audit block: stale inputs shown")
check(not any(ap.GONE_TEXT.search(t) for _, t in ap._texts(page)), "page: no claim removed by runbook 2.1 (e.g. untested tags)")

ext = ap.extend_table(table, audit, base)
good = {"summary": "صعود {baseline.up}٪ منذ {date:cot_contracts.managed_money.net}", "changed": [], "audit": [], "drivers": [],
        "events": [], "tools": [], "sources": []}
check(ap.gate_final(good, ext) == [], "gate_final: tokens only pass")
for name, text in {"digit": "صعود 29٪", "date": "منذ 2026-12-04", "indic": "صعود ٢٩٪", "word": "منذ ثلاثة أيام",
                   "word_al": "خلال الأسبوعين والعشرين", "en": "about five percent",
                   "hidden_token": "{hidden_nowcasts.cot_managed_money.est}", "track_token": "{your_track_record.avg_brier}",
                   "unknown": "{no.such}", "date_no_date": "{date:const.horizon_days}", "hidden_name": "nowcast",
                   "untested_tag": "قراءة قيد الاختبار", "bias": "الانحياز: صعود", "touched": "لُمست {baseline.n} مرة"}.items():
    p2 = dict(good, summary=text)
    check(ap.gate_final(p2, ext), f"gate_final rejects {name}")
check(ap.gate_final(dict(good, summary="ا" * (ap.MAX_TEXT_CHARS + 1)), ext), "gate_final: length limit")
check(ap.gate_final(dict(good, sources=[{"url": "ftp://x"}]), ext), "gate_final: source must be http(s)")

# البوابة النهائية تمنع النشر وتعيد None (يبقى آخر تقرير سليم عند المستدعي)
orig = ap.LABELS["us_10y_real_yield_tips_pct"]
ap.LABELS["us_10y_real_yield_tips_pct"] = "العائد الحقيقي لعشر سنوات"
p3, lab3, st3 = ap.run(g, rows, TODAY, fake([resp(judge_obj())]), "claude-opus-5-5")
ap.LABELS["us_10y_real_yield_tips_pct"] = orig
check(p3 is None and st3["stage"] == "gate_final" and lab3["gate_final"], "run: a number word in the template blocks publishing")
p4, lab4, st4 = ap.run(g, rows, TODAY, fake([resp(bad["sum"])]), "claude-opus-5-5")
check(p4 is None and st4["stage"] == "gate_judge" and st4["calls"] == 2, "run: judge failure keeps the last good report")

# ما تغيّر منذ التقرير السابق
prev = {"drivers": [{"section": "gold_etfs"}], "audit": {"rows": [{"section": "cot_contracts", "date": "2026-11-24"}]}}
p5, _, _ = ap.run(g, rows, TODAY, fake([resp(judge_obj())]), "claude-opus-5-5", prev=prev)
check(any("دخل" in t for t in p5["changed"]) and any("خرج" in t for t in p5["changed"])
      and any("قراءة جديدة" in t and "COT" in t for t in p5["changed"]), "changed: drivers in/out and new releases")

# ---------------------------------------------------------------- البصمة وشكل الطلبات

f0 = ap.pipeline_fingerprint("claude-opus-5-5", "O")
check(f0 == ap.pipeline_fingerprint("claude-opus-5-5", "O"), "fingerprint: stable")
check(len({f0, ap.pipeline_fingerprint("claude-fable-5-2", "O"), ap.pipeline_fingerprint("claude-opus-5-5", "O2"),
           ap.pipeline_fingerprint("claude-opus-5-5", "O", writer="model")}) == 4, "fingerprint: model, owner text and writer mode change it")
saved = ap.JUDGE_SYSTEM
ap.JUDGE_SYSTEM = saved + " "
check(ap.pipeline_fingerprint("claude-opus-5-5", "O") != f0, "fingerprint: judge instructions change it")
_pol, ap.INPUT_POLICY = ap.INPUT_POLICY, "x"
f_pol = ap.pipeline_fingerprint("claude-opus-5-5", "O")
ap.INPUT_POLICY = _pol
check(f_pol != ap.pipeline_fingerprint("claude-opus-5-5", "O"), "fingerprint: the input policy changes it")
fable = open(os.path.join(ROOT, "prompts", "fable.md"), encoding="utf-8").read()
check(ap.pipeline_fingerprint("claude-opus-5-5", fable) != ap.pipeline_fingerprint("claude-opus-5-5", fable + " "),
      "fingerprint: any edit to prompts/fable.md changes it")
ap.JUDGE_SYSTEM = saved

jp = ap.judge_payload("s", "u", "claude-opus-5-5", "xhigh", 5)
check("thinking" not in jp and "tool_choice" not in jp and "budget_tokens" not in json.dumps(jp),
      "judge payload: no thinking switch, budget or forced tool (Opus 5.5 rejects them)")
check(jp["output_config"]["format"]["schema"] is ap.JUDGE_SCHEMA and jp["output_config"]["effort"] == "xhigh", "judge payload: schema and effort")
check([t["name"] for t in jp["tools"]] == ["web_search"] and jp["cache_control"] == {"type": "ephemeral"},
      "judge payload: search only when searches > 0, and the data block is cached")
jp0 = ap.judge_payload("s", "u", "claude-opus-5-5", "xhigh", 0)
check("tools" not in jp0 and jp0["cache_control"] == {"type": "ephemeral"}, "judge payload: zero searches sends no search tool")
op = ap.openrouter_payload("s", "u", "moonshotai/kimi-k3.1-pro", "medium")
check(op["response_format"]["json_schema"]["schema"] is ap.JUDGE_SCHEMA and op["response_format"]["json_schema"]["strict"] is True
      and op["provider"] == {"require_parameters": True} and "tools" not in op
      and op["messages"] == [{"role": "system", "content": "s"}, {"role": "user", "content": "u"}]
      and op["reasoning"] == {"effort": "medium", "exclude": True},
      "OpenRouter payload: same schema, strict, only providers that keep it, no tools, system then user, medium reasoning")
wp = ap.writer_model_payload(judge_obj(), ext)
check(wp["model"] == "claude-sonnet-5-5" and wp["output_config"]["effort"] == "low" and "tools" not in wp
      and "thinking" not in wp, "writer payload: Sonnet 5.5, adaptive at low effort, no tools")
wmsg = json.loads(wp["messages"][0]["content"])["judge"]
check("probabilities" not in wmsg and "prob_reason" not in wmsg, "writer payload: the judge's reading is not sent to the writer")
check("3810.8" not in json.dumps(wp) and str(SECRET_NUM) not in json.dumps(wp), "writer payload: ids and dates only, no values")


def schema_ok(s):
    """قيود المخطط التي لا تدعمها structured outputs (مهارة claude-api)."""
    if isinstance(s, dict):
        if s.get("type") == "object" and s.get("additionalProperties") is not False:
            return False
        if any(k in s for k in ("minimum", "maximum", "multipleOf", "minLength", "maxLength")):
            return False
        return all(schema_ok(v) for v in s.values())
    if isinstance(s, list):
        return all(schema_ok(v) for v in s)
    return True


check(schema_ok(ap.JUDGE_SCHEMA) and schema_ok(ap.WRITER_SCHEMA), "schemas: additionalProperties false, no numeric or length limits")

# ---------------------------------------------------------------- العزل: لا شبكة في الوحدة، والإنتاج يستدعيها من موضع واحد

src = open(os.path.join(ROOT, "ai_pipeline.py"), encoding="utf-8").read()
check(not re.search(r"^\s*(import|from)\s+(requests|urllib\.request|http\.client|socket|fetch_gold)\b", src, re.M),
      "ai_pipeline: no network or production imports")
for f in ("run_loop.sh", ".github/workflows/deploy.yml"):
    path = os.path.join(ROOT, f)
    if os.path.exists(path):
        check("ai_pipeline" not in open(path, encoding="utf-8").read(), f"{f}: does not call ai_pipeline")
# S8: الإنتاج يستدعي الوحدة من دالة واحدة في fetch_gold (مسار التقرير)، ويُختبر طرفًا لطرف في tests/test_report.py
fg = open(os.path.join(ROOT, "fetch_gold.py"), encoding="utf-8").read()
check(re.findall(r"^\s*import ai_pipeline as AP$", fg, re.M) == ["    import ai_pipeline as AP"]
      and "ai, wrote = ai_pipeline_report(data, prev, new_major)" in fg,
      "fetch_gold.py: ai_pipeline is used only by ai_pipeline_report, which main calls (S8)")

# ---------------------------------------------------------------- ملفات اختبار الواجهة (tests/ai_ui.js)
# --fixtures DIR: data.json الحالي مع سجل بالصيغة الجديدة من تشغيل وهمي أعلاه. لا يكتب في المستودع.
if "--fixtures" in sys.argv and not FAILS:
    out = sys.argv[sys.argv.index("--fixtures") + 1]
    os.makedirs(out, exist_ok=True)
    data = json.load(open(os.path.join(ROOT, "data.json"), encoding="utf-8"))
    rec = {"date": TODAY.isoformat(), "generated_utc": "2026-12-05T14:00:00+00:00", "model": "claude-opus-5-5",
           "page": {k: v for k, v in p5.items() if k != "_state"}}
    hostile = copy.deepcopy(rec)
    hostile["generated_utc"] = "2026-12-05T15:00:00+00:00"
    hostile["page"]["summary"] = '<img src=x onerror="window.__xss=1">'
    hostile["page"]["drivers"] = ['<script>window.__xss=1</script>']
    hostile["page"]["sources"] = [{"date": "2026-12-05", "host": "x", "url": "javascript:window.__xss=1", "grade": 1}]
    cases = {"new": ([rec], None), "kept": ([rec], {"ok": False, "stage": "gate_final", "utc": "2026-12-06T14:00:00+00:00"}),
             "hostile": ([hostile], None), "mixed": ((data.get("ai") or {}).get("history", [])[-2:] + [rec], None)}
    for name, (hist, last_run) in cases.items():
        d = copy.deepcopy(data)
        d["ai"] = {"latest": hist[-1], "history": hist}
        if last_run:
            d["ai"]["last_run"] = last_run
        with open(os.path.join(out, f"data_ai_{name}.json"), "w", encoding="utf-8") as f:
            json.dump(d, f, ensure_ascii=False)
    with open(os.path.join(out, "page_new.json"), "w", encoding="utf-8") as f:
        json.dump(rec["page"], f, ensure_ascii=False)
    print(f"fixtures: {out}")

# ---------------------------------------------------------------- التقدير المبكر من الحزمة (البند 9، قرار Abdu في 8 ديسمبر)
# والمرحلة 0 (26 ديسمبر): ثلاث حالات أهلية، والعرض من data.estimates لا من حمولة الحكم
g2 = json.loads(json.dumps(g))


def est(status):
    return {"nowcasts": {
        "cot_managed_money": {"kind": "estimate", "status": status, "estimate": {"as_of": "2026-12-08", "value": 95471, "change": 3177,
                              "error_1sd": 12618}, "accuracy": {"direction_hit_rate": 0.68, "n": 104}},
        "wgc_global_etf_flows": {"kind": "estimate", "status": status, "estimates": [{"month": "2026-12", "value": 3.7, "error_1sd": 3.5,
                                 "month_complete": False, "data_through": "2026-12-07", "as_tested": True}], "accuracy": {"direction_hit_rate": 0.86, "n": 14}}}}


jo = judge_obj()
secs = [d["section"] for d in jo["drivers"]]
if "global_gold_etfs_wgc_latest_month" not in secs and "global_gold_etfs_wgc_latest_month" in g2:
    jo["drivers"].append({**jo["drivers"][-1], "section": "global_gold_etfs_wgc_latest_month",
                          "evidence_ids": [k for k in ap.number_table(g2) if k.startswith("global_gold_etfs_wgc_latest_month.")][:1]})
def run2(estimates, replies):
    calls.clear()
    sent, f = [], fake(replies)
    out = ap.run(g2, rows, TODAY, lambda system, user: (sent.append(system + user), f(system, user))[1], "claude-opus-5-5",
                 now_utc=dt.datetime(2026, 12, 5, 14, tzinfo=dt.timezone.utc), estimates=estimates)
    return (*out, sent)


p2, lab2, st2, sent2 = run2(est("display_only"), [resp(bad["sum"]), resp(jo)])
check(len(sent2) == 2 and not any(x in s for s in sent2 for x in ("95471", "95,471", "12618", "3177")),
      "eligibility: a shown estimate is in no judge request, the retry included")
for status in ("research", None):
    pr, labr, _, sentr = run2(est(status), [resp(bad["sum"]), resp(jo)])
    blob = json.dumps(pr, ensure_ascii=False)
    check(pr and "95,471" not in blob and "3.7 مليار" not in blob and ap.EARLY_NONE in blob,
          f"eligibility: status {status} -> no early number in the report, the line says there is none")
    check(sentr == sent2 and labr["baseline"] == lab2["baseline"],
          f"eligibility: status {status} changes neither the judge payload nor the official probabilities")
other = est("research")
other["nowcasts"]["cot_managed_money"]["estimate"].update(value=-400000, change=-300000)
check(run2(other, [resp(bad["sum"]), resp(jo)])[3] == sent2, "eligibility: changing a withheld estimate does not change the judge payload")
check(st2["ok"] and p2 is not None, f"early: published with the nowcast pack ({st2})")
if p2:
    cot = next((t for t in p2["drivers"] if "Managed Money" in t), "")
    check("95,471" in cot and "+3,177" in cot and "12,618" in cot and "68٪" in cot and "104" in cot and "2026-12-08" in cot,
          f"early: the COT line carries the estimate, its change, error and record ({cot[:200]})")
    etf = next((t for t in p2["drivers"] if "صناديق الذهب العالمية" in t), None)
    if etf is not None:
        check("3.7 مليار دولار" in etf and "12/14" in etf and "لم يكتمل" in etf, f"early: the WGC line carries the estimate ({etf[:200]})")
    blob2 = json.dumps(p2, ensure_ascii=False)
    check("PRIVATE" not in blob2 and "nowcast" not in blob2.lower(), "early: no pack name or note text on the page")


# ---------------------------------------------------------------- بوابة السياق والمدخل المشترك (المرحلة 6 من «الرصد المبكر»)
import inspect  # noqa: E402
import fetch_gold as F  # noqa: E402

src = inspect.getsource(F.ai_digest)
made = set(re.findall(r'\bg\["(\w+)"\]\s*=', src)) | set(re.findall(r'\("\w+", "(\w+)"\)', src))
check(len(made) >= 30 and not made - set(ap.DEPENDS_ON) and not set(g) - set(ap.DEPENDS_ON) and not set(ap.LABELS) - set(ap.DEPENDS_ON),
      f"depends_on: every section the report pack can hold names its input {sorted(made - set(ap.DEPENDS_ON))}")
ctx = ap.context_sections(audit)
check({"central_banks", "gld_options_gamma", "institutions_13f_latest_quarter", "global_gold_etfs_wgc_latest_month"} <= ctx
      and "country_moves_latest_month" in ctx, f"context: sections older than the horizon, and the one built from the same old input {sorted(ctx)}")
check(not ctx & {"gold_etfs", "cot_contracts", "us_10y_real_yield_tips_pct", "statistical_direction_filter", "comex_deliveries_last_day"},
      "context: a section whose own date is fresh stays a driver even when it shares an input with an old one")
drv = lambda sec, ev, direction: {"section": sec, "evidence_ids": [ev], "basis": "official", "direction": direction, "why": "سبب"}
cb, ry = "central_banks.total_t", "us_10y_real_yield_tips_pct.value"
for name, d, ok in (("an old section as an up driver", drv("central_banks", cb, "up"), False),
                    ("an old section named with fresh evidence", drv("central_banks", ry, "up"), False),
                    ("the section built from the same old input", drv("country_moves_latest_month", ry, "down"), False),
                    ("an old section as a down driver", drv("central_banks", cb, "down"), False),
                    ("an old section with direction unclear", drv("central_banks", cb, "unclear"), True),
                    ("a fresh driver citing an old section's id", drv("us_10y_real_yield_tips_pct", cb, "down"), False),
                    ("a fresh driver citing it with direction unclear", drv("us_10y_real_yield_tips_pct", cb, "unclear"), True),
                    ("a fresh driver on fresh evidence", drv("us_10y_real_yield_tips_pct", ry, "down"), True)):
    o, e = ap.gate_judge(resp(judge_obj(drivers=[drv("cot_contracts", "cot_contracts.managed_money.net", "unclear"), d])), table,
                         sections | {"country_moves_latest_month"}, ctx)
    check((o is not None) == ok and (ok or e == ["drivers[1]:context_section_needs_direction_unclear"]), f"context gate: {name} {'passes' if ok else 'is rejected'} {e}")
check(ap.gate_judge(resp(judge_obj(drivers=[drv("central_banks", cb, "up")])), table, sections)[0] is not None, "context gate: off when no context is given")
calls.clear()
old_up = judge_obj(drivers=[drv("central_banks", cb, "up")])
page6, lab6, st6 = ap.run(g, rows, TODAY, fake([resp(old_up), resp(judge_obj())]), "claude-opus-5-5",
                          now_utc=dt.datetime(2026, 12, 5, 14, tzinfo=dt.timezone.utc))
check(st6["ok"] and st6["calls"] == 2 and "context_section_needs_direction_unclear" in calls[1]
      and lab6["rejected"][0]["errors"] == ["drivers[0]:context_section_needs_direction_unclear"],
      f"run: an old section cited as direction is rejected, named in the retry note and logged {st6}")
sent = json.loads(calls[0])["code_audit"]
check("central_banks" in sent["context_sections"] and sent["depends_on"]["futures_positioning"] == ["cftc_cot", "cme_open_interest"]
      and set(sent["depends_on"]) == sections and not set(sent["depends_on"]) & set(ap.HIDDEN + ap.JUDGE_ONLY)
      and set(sent["context_sections"]) <= sections and "country_moves_latest_month" in ap.context_sections(json.loads(calls[0])["code_audit"]),
      "run: the judge is sent the context sections and the input of every section it may name")
check("code_audit.context_sections" in ap.JUDGE_SYSTEM and "code_audit.depends_on" in ap.JUDGE_SYSTEM, "judge instructions name both rules")
own = lambda sec, direction: drv(sec, sec + ".x", direction)
many = [own("us_10y_real_yield_tips_pct", "down"), own("us_10y_breakeven_inflation_pct", "down"), own("us_10y_nominal_yield_pct", "down"),
        own("cot_contracts", "up"), own("futures_positioning", "up"), own("dollar_index_dxy", "unclear"),
        own("gold_etfs", "up"), own("global_gold_etfs_wgc_latest_month", "unclear"), own("no_such_section", "up"), own("no_such_section", "down"), own("another_unknown", "up")]
check(ap.shared_inputs(many) == [None, 0, 1, None, 3, None, None, None, None, 8, None], f"shared inputs: {ap.shared_inputs(many)}")
check(ap.shared_inputs([own("us_10y_real_yield_tips_pct", "down"), own("us_10y_nominal_yield_pct", "down"), own("us_10y_breakeven_inflation_pct", "down")]) == [None, None, 0],
      "shared inputs: a driver that repeats two higher drivers names the first; in this order two of the three are independent")
check(ap.shared_inputs([drv("us_10y_real_yield_tips_pct", ry, "down"), drv("dollar_index_dxy", ry, "up")]) == [None, 0],
      "shared inputs: a driver citing another section's number shares that section's input")
check(ap.shared_inputs([drv("vix", "news[0]", "up"), drv("gold_etfs", "news[0]", "up")]) == [None, None], "shared inputs: a news item is not a shared input")
for bad in ("Up", None):
    o, e = ap.gate_judge(resp(judge_obj(drivers=[drv("cot_contracts", "cot_contracts.managed_money.net", "unclear"), drv("us_10y_real_yield_tips_pct", ry, bad)])), table, sections, ctx)
    check(o is None and e == ["drivers[1]:direction"], f"gate: a driver's direction must be up, down or unclear ({bad!r}) {e}")
hand = {"rows": [{"section": "us_10y_real_yield_tips_pct", "status": "older_than_horizon"}, {"section": "vix", "status": "undated"}]}
check(ap.context_sections(hand) == {"us_10y_real_yield_tips_pct"},
      f"context: a section with one fresh input of two is not context, and an undated section is not old {ap.context_sections(hand)}")
check(ap.shared_inputs([drv("gold_etfs", ry, "unclear"), drv("global_gold_etfs_wgc_latest_month", ry, "up")]) == [None, None],
      "shared inputs: a driver without direction is not a confirmation, so nothing repeats it")
two = judge_obj(drivers=[drv("us_10y_real_yield_tips_pct", ry, "down"), drv("us_10y_breakeven_inflation_pct", "us_10y_real_yield_tips_pct.value", "down"),
                         drv("cot_contracts", "cot_contracts.managed_money.net", "up")])
g6 = {**g, "us_10y_breakeven_inflation_pct": {"date": "2026-12-02", "value": 2.16}}
page6, lab6, st6 = ap.run(g6, rows, TODAY, fake([resp(two)]), "claude-opus-5-5", now_utc=dt.datetime(2026, 12, 5, 14, tzinfo=dt.timezone.utc))
check(st6["ok"] and page6["status"]["directional_drivers"] == 3 and page6["status"]["independent_drivers"] == 2,
      f"run: two drivers on the same input count as one confirmation {page6 and page6['status']}")
check("فلا يُعدّ تأكيدًا مستقلًا" in page6["drivers"][1] and ap.LABELS["us_10y_real_yield_tips_pct"] in page6["drivers"][1]
      and "مستقلًا" not in page6["drivers"][0] and "مستقلًا" not in page6["drivers"][2], "page: the repeated driver says which driver it repeats")
two["drivers"][1]["direction"] = "up"
page6b, _, st6b = ap.run(g6, rows, TODAY, fake([resp(two)]), "claude-opus-5-5", now_utc=dt.datetime(2026, 12, 5, 14, tzinfo=dt.timezone.utc))
check(st6b["ok"] and "متعاكسان" in page6b["drivers"][1] and "مستقلًا" not in page6b["drivers"][1] and page6b["status"]["independent_drivers"] == 2,
      "page: two drivers on one input pointing opposite ways are called opposite, not a repeated confirmation")
four = judge_obj(drivers=[drv("cot_contracts", "cot_contracts.managed_money.net", "up"), drv("us_10y_real_yield_tips_pct", ry, "unclear"),
                          drv("us_10y_real_yield_tips_pct", ry, "down"), drv("us_10y_breakeven_inflation_pct", ry, "down")])
page6c, _, st6c = ap.run(g6, rows, TODAY, fake([resp(four)]), "claude-opus-5-5", now_utc=dt.datetime(2026, 12, 5, 14, tzinfo=dt.timezone.utc))
check(st6c["ok"] and page6c["status"]["directional_drivers"] == 3 and page6c["status"]["independent_drivers"] == 2
      and "مستقلًا" in page6c["drivers"][3] and ap.LABELS["cot_contracts"] not in page6c["drivers"][3] and "مستقلًا" not in page6c["drivers"][2],
      f"page: an unclear driver is not counted, and the note names the driver that is repeated, not the top one {page6c and page6c['status']}")
apart = judge_obj(drivers=[drv("cot_contracts", "cot_contracts.managed_money.net", "up"), drv("us_10y_real_yield_tips_pct", ry, "down")])
page6d, _, st6d = ap.run(g6, rows, TODAY, fake([resp(apart)]), "claude-opus-5-5", now_utc=dt.datetime(2026, 12, 5, 14, tzinfo=dt.timezone.utc))
check(st6d["ok"] and (page6d["status"]["directional_drivers"], page6d["status"]["independent_drivers"]) == (2, 2) and not any("مستقلًا" in x or "متعاكسان" in x for x in page6d["drivers"]),
      f"page: two drivers on different inputs are two independent confirmations {page6d and page6d['status']}")

# ---------------------------------------------------------------- اختبار المتغيرات الثلاثة (المرحلة 6 من «الرصد المبكر»)
# بيانات اصطناعية فقط: مواعيد نشر COT الاستثنائية، وعدم استعمال مراكز قبل نشرها، وعدم تداخل المشاهدات، والحكم بجهته.
import gate_test as gt  # noqa: E402


def weekdays(start, n):
    out, d = [], dt.date.fromisoformat(start)
    while len(out) < n:
        if d.weekday() < 5:
            out.append(d.isoformat())
        d += dt.timedelta(days=1)
    return out


check(F.cot_release_of("2025-11-04") == ("2025-12-09", "cftc_notice") and F.cot_release_of("2023-02-07") == ("2023-03-03", "cftc_notice")
      and len(F.COT_RELEASE_EXCEPTIONS) == 20 and sum(k.startswith("2025") for k in F.COT_RELEASE_EXCEPTIONS) == 13
      and all(dt.date.fromisoformat(v) > dt.date.fromisoformat(k) + dt.timedelta(days=5) for k, v in F.COT_RELEASE_EXCEPTIONS.items()),
      "cot releases: thirteen shutdown dates of 2025 and seven of 2023, each later than the usual three days")
check(" ".join(f"{k[2:]}>{v[5:]}" for k, v in sorted(F.COT_RELEASE_EXCEPTIONS.items())) ==
      "23-01-31>02-24 23-02-07>03-03 23-02-14>03-08 23-02-21>03-10 23-02-28>03-14 23-03-07>03-16 23-03-14>03-21 "
      "25-09-30>11-19 25-10-07>11-21 25-10-14>11-25 25-10-21>12-02 25-10-28>12-05 25-11-04>12-09 25-11-10>12-10 25-11-18>12-12 "
      "25-11-25>12-15 25-12-02>12-17 25-12-09>12-19 25-12-16>12-23 25-12-23>12-29" and F.COT_RELEASE_UNKNOWN == ("2018-12-24", "2019-02-26"),
      "cot releases: every date of the two CFTC notices, and the backlog period")
check(gt.cot_known("2024-12-23") == "2024-12-30" and gt.cot_known("2018-12-24") is None and gt.cot_known("2019-02-26") is None
      and gt.cot_known("2018-12-18") == "2018-12-24" and gt.cot_known("2019-03-05") == "2019-03-11",
      "cot known: Monday positions wait a full week, and the backlog period is closed at both ends")
check(gt.cot_known("2025-11-04") == "2025-12-09" and gt.cot_known("2024-06-04") == "2024-06-10" and gt.cot_known("2019-01-08") is None
      and gt.cot_known("2025-11-11") is None and gt.cot_known("2023-02-06") is None and gt.cot_known("2025-09-23") == "2025-09-29",
      "cot known: the notice date, else the Monday after; unknown inside the 2018-19 backlog or off the notice's own dates")
# مراكز 4 نوفمبر 2025 نُشرت 9 ديسمبر: الذهب قفز بين التاريخين ثم هبط. الدخول قبل النشر كان سيسجّل صعودًا
wd = weekdays("2025-06-02", 200)
flat = {d: 1.0 for d in wd}
jump = {d: 100.0 if d < "2025-11-12" else 150.0 if d <= "2025-12-10" else 140.0 for d in wd}
one = gt.observations([["2025-10-28", 100, 50], ["2025-11-04", 120, 50]], flat, flat, jump)["cot_managed_money"]
check(one == [(True, False, "2025-11-04")], f"shutdown: positions of 4 November 2025 enter only after 9 December {one}")
check(gt.observations([["2025-10-28", 100, 50], ["2025-11-04", 120, 90]], flat, flat, jump)["cot_managed_money"] == [(False, False, "2025-11-04")]
      and gt.observations([["2025-10-28", 100, 50], ["2025-11-04", 110, 60]], flat, flat, jump)["cot_managed_money"] == [],
      "cot signal: longs up but shorts up more is a negative signal, and an unchanged net position is no signal")
early = {**jump, **{d: 100.0 for d in wd if "2025-12-09" < d <= "2025-12-10"}}       # سعر 10 ديسمبر هو سعر الدخول
check(gt.observations([["2025-10-28", 100, 50], ["2025-11-04", 120, 50]], flat, flat, early)["cot_managed_money"] == [(True, True, "2025-11-04")],
      "shutdown: the entry is the first close after the release day")
# تقارير أسبوعية عادية: الإشارة تغير الصافي، والدخول الثلاثاء التالي للنشر، ولا تتداخل نتيجتان
wd = weekdays("2024-01-01", 260)
up = {d: 100.0 + i for i, d in enumerate(wd)}
tues = [d for d in wd if dt.date.fromisoformat(d).weekday() == 1][:20]
mm = [[d, 1000 + (-10 * i if i % 2 else 10 * i), 50] for i, d in enumerate(tues)]      # الصافي موجب دائمًا، وتغيّره سالب عند كل تقرير مأخوذ
obs = gt.observations(mm, {d: 1.0 for d in wd}, {d: 1.0 for d in wd}, up)["cot_managed_money"]
gaps = [(dt.date.fromisoformat(b[2]) - dt.date.fromisoformat(a[2])).days for a, b in zip(obs, obs[1:])]
check(len(obs) == 10 and set(gaps) == {14} and all(o[1] for o in obs) and obs[0][2] == tues[1], f"weekly: every second report, outcomes do not overlap {len(obs)} {gaps}")
check([o[0] for o in obs] == [False] * 10 and all(mm[tues.index(o[2])][1] > mm[tues.index(o[2])][2] for o in obs),
      "weekly: the signal is the sign of the change in the net position, not of the position")
late, full = {d: 1.0 for d in wd if d >= tues[10]}, {d: 1.0 for d in wd}
check(all(gt.observations(mm, a, b, up)["cot_managed_money"][0][2] >= tues[10] for a, b in ((late, late), (late, full), (full, late))),
      "period: COT starts where the later of the yield and dollar series starts")
# عطلة في جلسة الدخول: الدخول يتأخر يومًا، فيقع دخول التقرير بعد التالي على 13 يومًا فقط ويُترك. البعد يُقاس بين الدخولين
alt = [[d, 1000 + (20 if i % 2 else 0), 50] for i, d in enumerate(tues)]
shut = {d: v for d, v in up.items() if d != (dt.date.fromisoformat(tues[1]) + dt.timedelta(days=7)).isoformat()}
check([o[2] for o in gt.observations(alt, full, full, shut)["cot_managed_money"]][:3] == [tues[1], tues[4], tues[6]]
      and [o[2] for o in gt.observations(alt, full, full, up)["cot_managed_money"]][:3] == [tues[1], tues[3], tues[5]],
      "no overlap: fourteen days are counted between entries, so an entry delayed by a holiday pushes the next one out")
check(gt.observations([[tues[0], 1, 0], ["2026-12-15", 2, 0]], flat, flat, {**up, "2026-12-30": 1.0, "2027-01-20": 2.0, "2027-01-27": 3.0})["cot_managed_money"] == []
      and gt.observations([[tues[0], 1, 0], ["2026-12-14", 2, 0]], flat, flat, {**up, "2026-12-30": 1.0, "2027-01-20": 2.0, "2027-01-27": 3.0})["cot_managed_money"] == []
      and len(gt.observations([[tues[0], 1, 0], ["2026-12-08", 2, 0]], flat, flat, {**up, "2026-12-30": 1.0, "2027-01-20": 2.0, "2027-01-27": 3.0})["cot_managed_money"]) == 1,
      "weekly only: positions under the twice-weekly schedule are left out")
# العائد الحقيقي: إشارة كل 20 جلسة، والذهب يعاكسها في الـ 14 يومًا بعد الدخول. الدولار بلا علاقة. COT بلا بيانات كافية
wd = weekdays("2015-01-05", 2600)
sgn = lambda b: 1 if b % 2 == 0 else -1
real, dxy, gold = {wd[0]: 2.0}, {wd[0]: 100.0}, {wd[0]: 1000.0}
for j in range(1, len(wd)):
    b = (j - 1) // 20
    real[wd[j]] = real[wd[j - 1]] + 0.01 * sgn(b)
    dxy[wd[j]] = dxy[wd[j - 1]] * (1.001 if b % 4 < 2 else 0.999)
    k = (j - 2) % 20                                  # الخطوات 2..11 بعد يوم الإشارة هي نافذة النتيجة
    gold[wd[j]] = gold[wd[j - 1]] * (1 - 0.005 * sgn(b - 1) if b >= 1 and k < 10 else 1.0)
mixed = [[d, 1000 + (10 if i % 4 == 1 else -10 if i % 4 == 3 else 0), 50] for i, d in enumerate(tues)]     # إشارات بالجهتين، وعددها دون الحد
res = gt.run({"macro": {"real10": list(real.items()), "dxy": list(dxy.items())}, "cot_disagg": {"mm": mixed}}, {"daily": list(gold.items())})
check(len({o[0] for o in gt.observations(mixed, real, dxy, gold)["cot_managed_money"]}) == 2, "three variables: the short COT sample has signals on both sides")
check(res["real_yield_20d"]["verdict"] == "opposite" and res["real_yield_20d"]["n"] == 129 and res["real_yield_20d"]["balanced_accuracy"] == 0.0,
      f"three variables: gold moving against the yield change is found as opposite {res['real_yield_20d']}")
check(res["dollar_20d"]["verdict"] == "none" and abs(res["dollar_20d"]["balanced_accuracy"] - 0.5) < 0.01 and res["dollar_20d"]["p_holm"] == 1.0, f"three variables: an unrelated variable gives none {res['dollar_20d']}")
check(res["cot_managed_money"] == {"n": 10, "verdict": "none", "why": "too_few"} and set(res) == {"cot_managed_money", "real_yield_20d", "dollar_20d"},
      f"three variables: all three are reported, also the one without enough data {res['cot_managed_money']}")
def jumped(k):                                        # الذهب يتضاعف ثلاثًا في الجلسة رقم k بعد كل يوم إشارة
    marks, out, f = {wd[j] for j in range(20 + k, len(wd), 20)}, {}, 1.0
    for d in wd:
        f *= 3 if d in marks else 1
        out[d] = gold[d] * f
    return out


base = gt.observations([], real, dxy, gold)
check(gt.observations([], real, dxy, jumped(3))["real_yield_20d"] == base["real_yield_20d"] and gt.observations([], real, dxy, jumped(4))["real_yield_20d"] != base["real_yield_20d"],
      "entry: the yield enters at the close of the third session after the signal day (its source is up to two business days late)")
check(gt.observations([], real, dxy, jumped(1))["dollar_20d"] == base["dollar_20d"] and gt.observations([], real, dxy, jumped(2))["dollar_20d"] != base["dollar_20d"],
      "entry: the dollar enters at the close of the session after the signal day")
tail = lambda s: {d: v for d, v in s.items() if d >= wd[1000]}
check([gt.observations([], a, b, gold)[n][0][2] for a, b in ((tail(real), dxy), (real, tail(dxy))) for n in ("real_yield_20d", "dollar_20d")] == [wd[1020]] * 4,
      "period: the yield and the dollar both start where the later series starts")
none = gt.run({"macro": {"dxy": list(dxy.items())}, "cot_disagg": {"mm": mixed}}, {"daily": list(gold.items())})
check(all(v == {"n": 0, "verdict": "none", "why": "too_few"} for v in none.values()) and len(none) == 3, f"run: a missing series gives no observations and no error {none}")
bend = {d: 2.0 + (0.03 * min(i, 10) - 0.01 * max(0, min(i, 20) - 10)) for i, d in enumerate(wd[:60])}     # صعود ثم تراجع أصغر داخل 20 جلسة
check(gt.observations([], bend, {d: 100.0 for d in wd[:60]}, {d: 1000.0 + i for i, d in enumerate(wd[:60])})["real_yield_20d"] == [(True, True, wd[20])],
      "yield: the signal is the change over the whole 20 sessions")
check(gt.observations([], {d: 2.0 for d in wd[:60]}, {d: 50 * v for d, v in bend.items()}, {d: 1000.0 + i for i, d in enumerate(wd[:60])})["dollar_20d"] == [(True, True, wd[20])],
      "dollar: a higher dollar over the 20 sessions is a positive signal")
check(gt.GATE_TEST == {"ahead_days": 14, "alpha": 0.05, "min_n": 30, "sessions": 20, "entry_lag": 1, "real_yield_lag": 3} and gt.WEEKLY_BEFORE == "2026-12-14",
      "spec: the registered values")


print(f"\n{len(FAILS)} failed" if FAILS else "\nall passed")
sys.exit(1 if FAILS else 0)
