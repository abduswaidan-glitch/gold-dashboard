#!/usr/bin/env python3
"""اختبارات فشل التقرير الذكي: الحالة تبقى ظاهرة حتى ينجح تقرير، وإعادة المحاولة في التحديث التالي بسقف يومي،
ولا نص خام من ردّ النموذج أو من الحزم المخفية في السجل ولا في الملفات المنشورة.

    python tests/test_report.py

يشغّل main() كاملًا في مجلد مؤقت على نسخة من ملفات المستودع الحقيقية، بساعة مزيّفة وردّ مزيّف يستبدل طلب
التقرير. لا يتصل بالشبكة ولا يرسل أي طلب مدفوع: كل طلب HTTP يُسجَّل ويفشل، والاختبار يتحقق أن عددها صفر.
"""
import copy
import datetime as real_dt
import json
import os
import shutil
import sys
import tempfile
import types

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
FAILS = []
UTC = real_dt.timezone.utc

# علامات لا يجوز أن تظهر في أي سجل أو ملف منشور
SECRET_OUT = "MODELRAW-7391-zeta"        # داخل نص ردّ النموذج
SECRET_HID = "HIDDENPACK-5521-kappa"     # داخل نص تعليمات الحزمتين للنموذج (note). أرقام الحزمتين نفسها تُنشر في
                                         # data.estimates من 5 ديسمبر 2026 (الدليل 2.1 البند 9) وتُختبر في test_estimates.py
SECRET_API = "APIBODY-8842-sigma"        # داخل جسم خطأ الخادم
SECRETS = (SECRET_OUT, SECRET_HID, SECRET_API)

# شكل ردّ 10 نوفمبر 2026: كائن قصير معطوب عند الحرف 97 ثم بداية جديدة في الرد نفسه
BROKEN = ('{"outlook":{"bias":"bearish","scenarios":[{"dir":"flat","p":38},{"dir":"down","p":34},{"dir":"up":"","p":0}]}}'
          '{"outlook":{"bias":"bearish"},"ar":{"summary":["' + SECRET_OUT + " " + SECRET_HID + '"]}}')
TRUNCATED = '{"outlook":{"bias":"neutral","scenarios":[{"dir":"flat","p":40}],"note":"' + SECRET_OUT
NO_AR = '{"outlook":{"bias":"neutral"},"note":"' + SECRET_OUT + '"}'

CLOCK = [None]
CALLS = []          # طلبات التقرير (المزيّفة) في التشغيل الحالي
NET = []            # أي طلب HTTP حقيقي حاول الكود إرساله
LOGS = []
BASE = [""]         # الملفات المنشورة قبل التشغيل: ما كان فيها أصلًا ليس تسريبًا


def check(cond, msg):
    print(("PASS " if cond else "FAIL ") + msg)
    if not cond:
        FAILS.append(msg)


class FakeDT(real_dt.datetime):
    @classmethod
    def now(cls, tz=None):
        t = CLOCK[0]
        return t.astimezone(tz) if tz else t.replace(tzinfo=None)


class FakeDate(real_dt.date):
    @classmethod
    def today(cls):
        return CLOCK[0].date()


def fake_dt_module():
    m = types.ModuleType("datetime")
    for k in dir(real_dt):
        if not k.startswith("__"):
            setattr(m, k, getattr(real_dt, k))
    m.datetime, m.date = FakeDT, FakeDate
    return m


def at(day, h, m, s=1, us=574608):
    """لحظة UTC في نوفمبر 2026. نيويورك = UTC-5 (توقيت شتوي)، فموعد التقرير 9:00 نيويورك = 14:00 UTC."""
    return FakeDT(2026, 11, day, h, m, s, us, tzinfo=UTC)


def setup():
    tmp = tempfile.mkdtemp(prefix="gold-report-")
    for name in ("fetch_gold.py", "ai_pipeline.py", "constitution_guard.py", "CONSTITUTION.md"):
        shutil.copy(os.path.join(ROOT, name), tmp)
    os.chdir(tmp)
    sys.path.insert(0, tmp)
    for k in ("AI_FORCE", "FULL_REFRESH", "EXPERIMENT_MODEL", "AI_MODEL", "AI_EFFORT", "FJ_API_KEY"):
        os.environ.pop(k, None)
    os.environ["ANTHROPIC_API_KEY"] = "test-key-not-real"
    os.environ["OPENROUTER_API_KEY"] = "test-key-not-real"      # مفتاح وهمي: لا طلب يخرج من هذا الاختبار
    os.environ["AI_REPORT"] = "on"
    import requests

    def no_network(self, method, url, *a, **k):
        NET.append(f"{method} {url}")
        raise RuntimeError("no network in tests")
    requests.sessions.Session.request = no_network
    import fetch_gold as F
    import constitution_guard as G
    F.dt = G.dt = fake_dt_module()
    F.log = lambda *a: LOGS.append(" ".join(str(x) for x in a))
    F.is_due = lambda *a, **k: False                 # لا جلب لأي مصدر: الاختبار عن مسار التقرير وحده
    F.fj_read = lambda: None
    F.correlation_pack = lambda d: {"note": SECRET_HID}
    F.nowcast_pack = lambda d: {"note": SECRET_HID}
    F.update_estimates = lambda data, prev, state, now: {"ok": True}   # الحزمة الظاهرة: tests/test_estimates.py

    def offline(*a, **k):
        raise RuntimeError("offline")
    F.macro_wire = F._claude = offline
    F.rss_read = lambda: None                                   # أخبار RSS: لا شبكة في الاختبار
    return tmp, F, G


SCENARIO_DAY0 = "2026-11-16"


def fresh(tmp, state_ai_fail=None):
    """يعيد ملفات البيانات إلى نسخة المستودع، كي يبدأ كل سيناريو من الحالة نفسها."""
    for name in ("data.json", "prices.json", "status.json"):
        shutil.copy(os.path.join(ROOT, name), tmp)
    for d in ("data", "prompts"):
        shutil.rmtree(os.path.join(tmp, d), ignore_errors=True)
        shutil.copytree(os.path.join(ROOT, d), os.path.join(tmp, d))
    # الحالة الحية في المستودع قد تحمل فشلًا حقيقيًا جاريًا (كفشل 18 نوفمبر)؛ كل سيناريو يبدأ بلا فشل سابق إلا ما يضعه بنفسه،
    # وإلا صارت نتيجة الاختبار تابعة ليوم تشغيله لا للكود
    # والسيناريوهات تجري في 16 و17 نوفمبر: آخر تقرير ناجح في النسخة يجب أن يسبقهما، وإلا لم يُستحق تقرير «اليوم التالي»
    d = json.load(open("data.json", encoding="utf-8"))
    ai = d.get("ai") or {}
    if (ai.get("latest") or {}).get("date", "") >= SCENARIO_DAY0:
        hist = [r for r in ai.get("history") or [] if r.get("date", "") < SCENARIO_DAY0]
        ai["history"], ai["latest"] = hist, hist[-1]
        json.dump(d, open("data.json", "w", encoding="utf-8"), ensure_ascii=False, separators=(",", ":"))   # صيغة المنصة نفسها
    p = os.path.join(tmp, "data", "state.json")
    st = json.load(open(p, encoding="utf-8"))
    for k in ("ai_fail", "ai_tries"):
        st.pop(k, None)
    if state_ai_fail is not None:
        st["ai_fail"] = state_ai_fail
    json.dump(st, open(p, "w", encoding="utf-8"), ensure_ascii=False)


def msg(text, stop="end_turn"):
    return {"model": "claude-opus-5-5", "stop_reason": stop, "content": [{"type": "text", "text": text}],
            "usage": {"input_tokens": 10, "output_tokens": 10}}


def good_text():
    """ردّ حكم سليم (S8): معرّفات من جدول أرقام الملخص الحقيقي لـ data.json، بلا رقم في النص الحر."""
    import ai_pipeline as AP
    import fetch_gold as F
    dg = F.ai_digest(json.load(open("data.json", encoding="utf-8")))
    table = AP.number_table(dg)
    sec = next(s for s in AP.AUDIT_SECTIONS if s in dg and any(k.startswith(s + ".") for k in table))
    ev = next(k for k in table if k.startswith(sec + "."))
    return json.dumps({"data_audit": [], "news": [{"date": "2026-11-16", "url": "https://www.reuters.com/a", "grade": 2, "fact": "x"}],
                       "drivers": [{"section": sec, "evidence_ids": [ev], "basis": "official", "direction": "unclear",
                                    "why": "قراءة رسمية حديثة"}],
                       "probabilities": {"up": 30, "flat": 40, "down": 30}, "prob_reason": "قريبة من المعدل التاريخي",
                       "flip": "انعكاس القراءة الرسمية"}, ensure_ascii=False)


def run(F, t, reply=None, force=False):
    """تشغيل main() واحد عند اللحظة t. reply: ما يعيده طلب التقرير (رسالة، أو استثناء يُرفع)."""
    CLOCK[0] = t
    del CALLS[:], LOGS[:]
    if force:
        os.environ["AI_FORCE"] = "true"
    else:
        os.environ.pop("AI_FORCE", None)

    def stream(payload, key, beta=None, idle=300):
        CALLS.append(1)
        if reply is None:
            raise AssertionError("unexpected report request")
        if isinstance(reply, BaseException):
            raise reply
        return copy.deepcopy(reply)
    F._claude_stream = F._openrouter = stream
    BASE[0] = "\n".join(open(p, encoding="utf-8").read() for p in PUBLISHED)
    F.main()
    status = json.load(open("status.json", encoding="utf-8"))
    state = json.load(open(os.path.join("data", "state.json"), encoding="utf-8"))
    return (status.get("sources") or {}).get("ai") or {}, state, len(CALLS)


PUBLISHED = ("status.json", "data.json", os.path.join("data", "state.json"))


def published():
    """كل ما يُكتب في ملفات تُرفع إلى المستودع العام، مع سجل التشغيل."""
    return "\n".join(LOGS) + "\n" + "\n".join(open(p, encoding="utf-8").read() for p in PUBLISHED)


def leaked(text, raw):
    """هل ظهر في text أحد الأسرار، أو مقطع من 24 حرفًا من الرد الخام لم يكن في الملفات المنشورة قبل التشغيل؟"""
    if any(s in text for s in SECRETS):
        return True
    wins = (raw[i:i + 24] for i in range(0, max(1, len(raw) - 24), 8)) if raw else ()
    return any(w in text and w not in BASE[0] for w in wins)


# ---------------------------------------------------------------- السيناريوهات
def test_holiday(tmp, F, G):
    """يوم عطلة في REPORT_HOLIDAYS: لا طلب للتقرير اليومي في موعده، ويوم العمل التالي يطلبه."""
    fresh(tmp)
    F.REPORT_HOLIDAYS.add("2026-11-16")
    try:
        ai, st, n = run(F, at(16, 14, 7))
        check(n == 0 and any("holiday" in l for l in LOGS), f"holiday: no daily report request on a listed holiday (requests {n})")
    finally:
        F.REPORT_HOLIDAYS.discard("2026-11-16")
    ai, st, n = run(F, at(17, 14, 7), msg(BROKEN))
    check(n >= 1, f"holiday: the next working day asks for the report again (requests {n})")


def test_cycle(tmp, F, G):
    """دورة الحالات كاملة: فشل، انتظار، محاولتان إضافيتان، بلوغ السقف، ثم نجاح في اليوم التالي."""
    fresh(tmp)
    last_ok = json.load(open("data.json", encoding="utf-8"))["ai"]["latest"]["generated_utc"]
    ai, st, n = run(F, at(16, 14, 7), msg(BROKEN))
    check(n == 2 and ai.get("ok") is False, f"cycle: the first attempt (judge + one gate retry) is made and recorded as failed (requests {n})")
    check(ai.get("state") == "retry_pending", f"cycle: state after the first failure is retry_pending (got {ai.get('state')})")
    check(ai.get("attempts") == 1 and ai.get("max_attempts") == 3, f"cycle: attempt 1 of 3 (got {ai.get('attempts')}/{ai.get('max_attempts')})")
    check(ai.get("last_ok") == last_ok, f"cycle: last_ok keeps the last successful report ({last_ok}; got {ai.get('last_ok')})")
    check(ai.get("kind") == "gate", f"cycle: failure kind is gate (got {ai.get('kind')})")
    ra = ai.get("retry_after") or ""
    check("2026-11-16T14:27" <= ra < "2026-11-16T14:37:00", f"cycle: next try is due before the next half-hour update (got {ra!r})")
    since = ai.get("failed_since")
    check(bool(since) and since[:16] == "2026-11-16T14:07", f"cycle: failed_since is the first failure (got {since!r})")

    ai, st, n = run(F, at(16, 14, 20))
    check(n == 0, "wait: no request while waiting for the retry time")
    check(ai.get("ok") is False and ai.get("state") == "retry_pending",
          f"wait: the failure stays in status.json on a run that does not retry (got {ai or 'no ai entry'})")
    check(ai.get("failed_since") == since and ai.get("last_ok") == last_ok and not ai.get("skipped"),
          "wait: same failed_since and last_ok, and not marked as skipped")

    ai, st, n = run(F, at(16, 14, 37, 0, 900000), msg(BROKEN))
    check(n == 2, f"retry: the next half-hour update retries, even when it starts a second early (requests: {n})")
    check(ai.get("attempts") == 2 and ai.get("state") == "retry_pending", f"retry: attempt 2 of 3, still retry_pending (got {ai.get('attempts')}, {ai.get('state')})")
    check(ai.get("failed_since") == since, "retry: failed_since does not move on a later failure")

    ai, st, n = run(F, at(16, 15, 7), msg(BROKEN))
    check(n == 2 and ai.get("attempts") == 3, f"cap: the second extra attempt is made (requests: {n}, attempts: {ai.get('attempts')})")
    # 8 ديسمبر (قرار Abdu): بعد 3 محاولات مجدولة فاشلة يتوقف المجدول حتى ينجح تقرير، ويظهر خطأ، واليدوي متاح
    check(ai.get("state") == "scheduled_stopped" and ai.get("attempts") == 3 and st.get("ai_stopped"),
          f"stop: after three failed scheduled attempts the schedule is stopped and shown as an error (got {ai.get('state')})")

    ai, st, n = run(F, at(16, 15, 37))
    check(n == 0 and ai.get("state") == "scheduled_stopped", f"stop: no fourth scheduled request, and the error stays visible (requests: {n}, state: {ai.get('state')})")
    ai, st, n = run(F, at(17, 14, 7), msg(good_text()))
    check(n == 0 and ai.get("state") == "scheduled_stopped", f"stop: the next day's scheduled report does not run while stopped (requests: {n})")

    ai, st, n = run(F, at(17, 14, 20), msg(good_text()), force=True)
    check(n == 1 and ai.get("ok") is True and "ai_stopped" not in st and "ai_fail" not in st,
          f"stop: a manual run is still available, and its success resumes the schedule (requests: {n}, ok={ai.get('ok')})")
    latest = json.load(open("data.json", encoding="utf-8"))["ai"]["latest"]
    check(latest.get("date") == "2026-11-17", f"stop: the manual report is published (date {latest.get('date')})")
    ai, st, n = run(F, at(18, 14, 7), msg(good_text()))
    check(n == 1 and ai.get("ok") is True, f"resume: the scheduled report runs again the next day (requests: {n})")
    ai, st, n = run(F, at(18, 14, 37))
    check(n == 0 and ai.get("ok", True), "resume: nothing more after the success")


def test_recover_same_day(tmp, F):
    fresh(tmp)
    run(F, at(16, 14, 7), msg(BROKEN))
    ai, st, n = run(F, at(16, 14, 37), msg(good_text()))
    check(n == 1 and ai.get("ok") is True and "ai_fail" not in st, "recover: a retry that succeeds clears the failure")
    latest = json.load(open("data.json", encoding="utf-8"))["ai"]["latest"]
    check(latest.get("date") == "2026-11-16", f"recover: today's report is published (date {latest.get('date')})")


def test_force(tmp, F):
    """التشغيل اليدوي: يتجاوز مهلة الانتظار، وفشله يُحسب في عدّاد منفصل، ويبقى متاحًا بعد الفشل (8 ديسمبر)."""
    fresh(tmp)
    run(F, at(16, 14, 7), msg(BROKEN))
    ai, st, n = run(F, at(16, 14, 12), msg(good_text()), force=True)
    check(n == 1 and ai.get("ok") is True, f"force: a manual run during the wait writes the report (requests: {n})")
    fresh(tmp)
    run(F, at(16, 14, 7), msg(good_text()))
    ai, st, n = run(F, at(16, 15, 0), msg(BROKEN), force=True)
    today = json.load(open("data.json", encoding="utf-8"))["ai"]["latest"]["generated_utc"]
    check(n == 2 and ai.get("state") == "report_failed" and ai.get("last_ok") == today,
          f"force: a manual failure after today's report is recorded with no retry, last_ok = today's report (state {ai.get('state')})")
    run(F, at(16, 15, 10), msg(BROKEN), force=True)
    ai, st, n = run(F, at(16, 15, 20), msg(BROKEN), force=True)
    check(n == 2 and ai.get("attempts") == 3, f"force: manual failures count toward their own daily cap (attempts {ai.get('attempts')})")
    ai, st, n = run(F, at(16, 15, 30), msg(good_text()), force=True)
    check(n == 1 and ai.get("ok") is True, f"force: manual requests stay available after failures (requests: {n})")


def test_manual_independent(tmp, F):
    """8 ديسمبر (قرار Abdu): التشغيل اليدوي لا يلغي التقرير المجدول ولا يستهلك محاولاته."""
    fresh(tmp)
    ai, st, n = run(F, at(16, 13, 0), msg(good_text()), force=True)          # 8:00 نيويورك: يدوي قبل الموعد
    check(n == 1 and ai.get("ok") is True, f"independent: the manual report before 9:00 New York is written (requests: {n})")
    ai, st, n = run(F, at(16, 14, 7), msg(good_text()))
    check(n == 1 and ai.get("ok") is True, f"independent: the scheduled report still runs after a manual one the same day (requests: {n})")
    ai, st, n = run(F, at(16, 14, 37), msg(good_text()))
    check(n == 0, f"independent: one scheduled report a day (requests: {n})")
    ai, st, n = run(F, at(16, 15, 0), msg(good_text()), force=True)
    check(n == 1 and ai.get("ok") is True, f"independent: a manual report after the scheduled one is still written (requests: {n})")
    ai, st, n = run(F, at(17, 14, 7), msg(good_text()))
    check(n == 1, f"independent: the next day's scheduled report runs after a manual one (requests: {n})")
    fresh(tmp)
    for m in (0, 10, 20):
        run(F, at(16, 13, m), msg(BROKEN), force=True)
    ai, st, n = run(F, at(16, 14, 7), msg(good_text()))
    check(n == 1 and ai.get("ok") is True and "ai_fail" not in st,
          f"independent: three failed manual requests do not use up the scheduled attempts (requests: {n}, ok: {ai.get('ok')})")


def test_legacy_state(tmp, F):
    """حالة فشل بالصيغة القديمة (مهلة 6 ساعات، بلا يوم): لا تحجب المحاولة بعد الدمج."""
    fresh(tmp, {"at": "2026-11-16T14:07:01.574608+00:00", "error": "old", "retry_after": "2026-11-16T20:07:01.574608+00:00"})
    ai, st, n = run(F, at(16, 14, 37), msg(good_text()))
    check(n == 1 and ai.get("ok") is True, f"legacy: an old-format failure does not block the next update (requests: {n})")


def test_kinds_and_leaks(tmp, F):
    """كل نوع فشل يُصنَّف، ولا يتسرّب شيء من الرد الخام أو الحزم المخفية أو جسم خطأ الخادم. ردّ الحكم المعطوب يُعاد
    طلبه مرة واحدة (بوابة الحكم) ثم يُسجَّل فشلًا من نوع gate باسم الفحص وحده."""
    import requests

    def crash(*a, **k):
        raise KeyError(SECRET_OUT)
    api_body = json.dumps({"type": "error", "error": {"type": "overloaded_error", "message": SECRET_API}})
    bad_req = json.dumps({"type": "error", "error": {"type": "invalid_request_error", "message": SECRET_API}})
    cases = [
        ("gate", msg(BROKEN), BROKEN, None, 2),
        ("gate", msg(TRUNCATED, "max_tokens"), TRUNCATED, None, 2),
        ("gate", msg(NO_AR), NO_AR, None, 2),
        ("gate", msg(SECRET_OUT, "refusal"), "", None, 2),
        ("http", F.ClaudeHTTPError(529, api_body), api_body, None, 1),
        ("http", F.ClaudeHTTPError(400, bad_req), bad_req, None, 1),
        ("network", requests.ConnectionError(SECRET_API), "", None, 1),
        ("other", msg(good_text()), "", crash, 0),
    ]
    orig = F.ai_digest
    for kind, reply, raw, patch, calls in cases:
        fresh(tmp)
        F.ai_digest = patch or orig
        ai, st, n = run(F, at(16, 14, 7), reply)
        F.ai_digest = orig
        tag = f"{kind}{' (' + reply['stop_reason'] + ')' if isinstance(reply, dict) else ' (' + str(getattr(reply, 'status', '')) + ')'}"
        check(ai.get("ok") is False and ai.get("kind") == kind, f"kinds: {tag} is classified as {kind} (got {ai.get('kind')})")
        check(n == calls, f"kinds: {tag}: {calls} request(s) in the run (got {n})")
        check(ai.get("attempts") == 1 and ai.get("state") == "retry_pending", f"kinds: {tag} counts as one attempt and waits for a retry")
        check(not leaked(published(), raw), f"leak: {tag}: no raw reply, hidden pack or server body in the log, status.json, state.json or data.json")
    fresh(tmp)
    ai, st, n = run(F, at(16, 14, 7), msg(BROKEN))
    err = str(ai.get("error") or "")
    check("gate_judge" in err and "json" in err and BROKEN[:12] not in err, f"detail: the error names the stage and the failed check only: {err!r}")
    check(len(err) <= 140, f"detail: the error fits the page's 140-character line ({len(err)})")
    fresh(tmp)
    ai, st, n = run(F, at(16, 14, 7), msg(TRUNCATED, "max_tokens"))
    check("max_tokens" in str(ai.get("error")), f"detail: a cut-off reply is told apart by its stop reason: {ai.get('error')!r}")
    lab = json.load(open(os.path.join("data", "ai_lab_log.json"), encoding="utf-8"))[-1]
    check(lab.get("status", {}).get("stage") == "gate_judge" and lab.get("judge") is None,
          "lab: a failed run is logged in the lab log with its stage and no judge output")

def test_http_detail(tmp, F):
    """خطأ HTTP من طلب الحكم: طلب واحد بلا صيغ بديلة، ويبقى في الحالة المنشورة سبب الرفض: الحالة ونوع الخطأ ورمزه من
    الـ API، لا رسالته (من 4 ديسمبر)."""
    def body(etype, code=None, message=SECRET_API):
        err = {"type": etype, "message": message}
        if code:
            err["details"] = {"error_code": code}
        return json.dumps({"type": "error", "error": err})
    cases = [
        (400, body("invalid_request_error"), "400 invalid_request_error"),
        (401, body("authentication_error"), "401 authentication_error"),
        (402, body("billing_error"), "402 billing_error"),
        (403, body("permission_error", "some_code"), "403 permission_error/some_code"),
        (404, "<html>" + SECRET_API + "</html>", "http: 404"),
        (400, body("Bad Type " + SECRET_API, "Not A Code " + SECRET_API), "http: 400"),
    ]
    for status, raw, want in cases:
        fresh(tmp)
        ai, st, n = run(F, at(16, 14, 7), F.ClaudeHTTPError(status, raw))
        err = str(ai.get("error") or "")
        check(ai.get("kind") == "http" and n == 1, f"http detail: {status}: one request, the failure is http (requests {n}, kind {ai.get('kind')})")
        check(want in err, f"http detail: {status}: the published error keeps status, type and code ({want!r} in {err!r})")
        check(len(err) <= 140, f"http detail: {status}: the error fits the page's 140-character line ({len(err)})")
        check(not leaked(published(), raw), f"http detail: {status}: no server message in the log, status.json, state.json or data.json")
    for status, raw, want in cases:
        e = F.ClaudeHTTPError(status, raw)
        check(SECRET_API not in str(e) + repr(e) and "message" not in str(e),
              f"http detail: {status}: str(e) and repr(e) carry no text from the error body ({str(e)!r})")
    e = F.ClaudeHTTPError(429, body("rate_limit_error", "enforced_spend_limit_reached"))
    check(F._ai_failure(e) == ("http", "http: 429 rate_limit_error/enforced_spend_limit_reached"),
          f"http detail: a 429 that is raised at once carries its type and code ({F._ai_failure(e)})")

def test_gex_stale(tmp, F):
    """لقطة GEX فاتتها جلستا عمل أو أكثر تُعلَّم متوقفة في data.json وفي الفلتر وفي حزمة التقرير، ويُزال العلم حين تتجدد (من 4 ديسمبر)."""
    g = {"market": {"session": "2026-11-19"}}                                  # الخميس
    for now, want in ((real_dt.datetime(2026, 11, 20, 20, 0, tzinfo=UTC), None),             # الجمعة: لم تفت جلسة
                      (real_dt.datetime(2026, 11, 23, 20, 0, tzinfo=UTC), None),             # الاثنين: فاتت جلسة واحدة (عطلة محتملة)
                      (real_dt.datetime(2026, 11, 24, 20, 0, tzinfo=UTC), 2),                # الثلاثاء: فاتت جلستان
                      (real_dt.datetime(2026, 12, 4, 15, 0, tzinfo=UTC), 10)):
        got = F.gex_stale(g, now)
        check((got or {}).get("weekdays") == want and (got is None or got["session"] == "2026-11-19"),
              f"gex stale: snapshot of 2026-11-19 seen at {now:%Y-%m-%d} gives {want} missed weekdays ({got})")
    check(F.gex_stale({}) is None and F.gex_stale({"market": {"session": "bad"}}) is None, "gex stale: no or unreadable session is not marked")
    fresh(tmp)
    d = json.load(open("data.json", encoding="utf-8"))
    gx = d.get("gex") or {}
    has_zero = gx.get("zero_all") is not None or gx.get("zero_near") is not None   # Tradytics يعطيه قرب السعر فقط
    ses = (gx.get("market") or F.gex_market(gx) or {}).get("session")
    if not ses:
        check(False, "gex stale: the repository copy of data.json has a GEX snapshot with a session")
        return
    day = real_dt.date.fromisoformat(ses)
    fl = os.path.join("data", "filter_log.json")                   # سجلات ما بعد اللقطة تُحذف: سجل اليوم يُكتب من هذا التشغيل
    json.dump([e for e in json.load(open(fl, encoding="utf-8")) if e["date"] <= ses], open(fl, "w", encoding="utf-8"), ensure_ascii=False)
    late = real_dt.datetime.combine(day + real_dt.timedelta(days=14), real_dt.time(22, 7, 1), UTC)
    run(F, FakeDT(late.year, late.month, late.day, 22, 7, 1, tzinfo=UTC), F.ClaudeHTTPError(400, '{"error":{"type":"invalid_request_error"}}'))
    d = json.load(open("data.json", encoding="utf-8"))
    st = (d.get("gex") or {}).get("stale") or {}
    check(st.get("session") == ses and st.get("weekdays", 0) >= 9, f"gex stale: two weeks later data.json marks the snapshot stopped ({st})")
    check(((d.get("direction_filter") or {}).get("gex") or {}).get("stale") == st, "gex stale: the direction filter carries the same mark")
    GX = set(F.LV_GROUPS["gex"])
    df = d.get("direction_filter") or {}
    ids = {x["id"] for x in df.get("levels") or []} | {m for z in df.get("zones") or [] for m in z.get("members") or []}
    check(not ids & GX, f"gex stale: no GEX level in the shown levels or zones ({sorted(ids & GX)})")
    check("ZG=" not in str(df.get("tv_code")) and "CW=" not in str(df.get("tv_code")), "gex stale: the TradingView line carries no GEX level")
    rec = {e["date"]: e for e in json.load(open(os.path.join("data", "filter_log.json"), encoding="utf-8"))}.get(df.get("asof")) or {}
    # 8 ديسمبر: لقطة Tradytics لـ GLD بلا Zero Gamma غالبًا، فالفحص على أي مستوى GEX لا على zero_gamma وحده
    check(any(lid in GX for lid, _ in rec.get("levels") or []),
          "gex stale: the scoring record keeps its levels unchanged (excluding them from scoring is the owner's decision)")
    dg = (F.ai_digest(d).get("gld_options_gamma") or {}).get("stale") or {}
    check(dg.get("session") == ses and "STOPPED" in dg.get("note", ""), "gex stale: the report digest tells the model the GEX is from an old session")
    # لقطة حديثة: العلم القديم يُزال
    fresh(tmp)
    d = json.load(open("data.json", encoding="utf-8"))
    d["gex"]["stale"] = {"session": "2000-01-03", "weekdays": 99}
    json.dump(d, open("data.json", "w", encoding="utf-8"), ensure_ascii=False, separators=(",", ":"))
    nxt = day + real_dt.timedelta(days=1)
    run(F, FakeDT(nxt.year, nxt.month, nxt.day, 22, 7, 1, tzinfo=UTC), F.ClaudeHTTPError(400, '{"error":{"type":"invalid_request_error"}}'))
    d = json.load(open("data.json", encoding="utf-8"))
    check("stale" not in (d.get("gex") or {}), "gex stale: a snapshot from the previous session is not marked, and an old mark is removed")
    ids = {x["id"] for x in (d.get("direction_filter") or {}).get("levels") or []}
    check("call_wall" in ids and ("zero_gamma" in ids or not has_zero),
          f"gex stale: a fresh snapshot still gives the walls, and Zero Gamma when the snapshot has it ({sorted(ids & set(F.LV_GROUPS['gex']))})")
    # Tradytics لا يعطي Zero Gamma بعيدًا عن السعر: الجداران يبقيان والنظام من إشارة Net GEX (من 8 ديسمبر)
    fresh(tmp)
    d = json.load(open("data.json", encoding="utf-8"))
    d["gex"].update(zero_all=None, total_m=-5.0, profile=None, live=None)
    json.dump(d, open("data.json", "w", encoding="utf-8"), ensure_ascii=False, separators=(",", ":"))
    run(F, FakeDT(nxt.year, nxt.month, nxt.day, 22, 7, 1, tzinfo=UTC), F.ClaudeHTTPError(400, '{"error":{"type":"invalid_request_error"}}'))
    df = json.load(open("data.json", encoding="utf-8")).get("direction_filter") or {}
    ids = {x["id"] for x in df.get("levels") or []}
    check("call_wall" in ids and "zero_gamma" not in ids and (df.get("gex") or {}).get("regime") == "negative",
          f"gex no zero: walls kept, no Zero Gamma, regime from the Net GEX sign ({sorted(ids & set(F.LV_GROUPS['gex']))}, {df.get('gex')})")


def test_gex_spot(tmp, F):
    """GEX من Tradytics (11 ديسمبر): تشخيص كل حقل بلا قيم ولا مفتاح في السجل، وإغلاق GLD لتاريخ الجلسة نفسه فقط حين يغيب
    spot، وZero Gamma لا يُقال إنه غائب «بلا انقلاب» إلا بدليل من منحنى Gamma، والسجل اليومي حسب جلسة السوق."""
    os.makedirs("data", exist_ok=True)
    json.dump({"2026-12-08": 344.61, "2026-12-09": 352.71, "2026-12-10": 338.14}, open(F.GLD_CLOSE, "w"))
    json.dump([{"d": "2026-12-09", "spot": 344.63, "total_m": 1.0, "zero_all": None, "zero_near": None, "call_wall": 350,
                "put_wall": 330, "gc_ratio": 10.97}], open(F.GEX_HIST, "w"))
    rows = [{"strike": 300 + 2 * i, "expiry": None, "call": 1e6 * i, "put": -1e6 * (40 - i), "net": 0} for i in range(40)]
    KEY = "test-key-not-real-7Q9"
    base = {"symbol": "GLD", "time": "2026-12-09T21:05:00Z", "date": "2026-12-09", "greek": "gamma",
            "unit": "usd_per_1pct_move", "total": 1.5e7, "rows": rows,
            "levels": {"call_wall": 360, "put_wall": 330, "flip": None, "max_pain": 345, "major_positive": 360, "major_negative": 330}}
    prof_pos = {"symbol": "GLD", "date": "2026-12-09", "unit": "usd_per_1pct_move", "near_term_dte": 6, "flip": None,
                "points": [{"price": round(352.71 * (1 + p / 100), 2), "pct_from_spot": p, "all_expiries_usd": 5e6 + 1e5 * i,
                            "near_term_usd": 1e6} for i, p in enumerate(range(-5, 6))]}
    prof_mixed = copy.deepcopy(prof_pos)
    for i, x in enumerate(prof_mixed["points"]):
        x["all_expiries_usd"] = (i - 3.5) * 1e6                    # الإشارة تتغير بين النقطتين 3 و4
    state = {"body": copy.deepcopy(base), "prof": prof_pos, "prof_code": 200}
    calls = []

    class Resp:
        def __init__(self, code, data):
            self.status_code, self.headers, self._d = code, {"x-ratelimit-remaining-day": "40"}, data

        def json(self):
            return {"data": copy.deepcopy(self._d)}

    def fake_get(url, params=None, timeout=None, **k):
        calls.append((url, dict(params or {})))
        if url.endswith("/profile"):
            return Resp(state["prof_code"], state["prof"])
        return Resp(200, state["body"])
    get, key = F.requests.get, os.environ.get("TRADYTICS_API_KEY")
    F.requests.get, os.environ["TRADYTICS_API_KEY"] = fake_get, KEY
    try:
        # 1) spot مفقود: إغلاق GLD لتاريخ الجلسة نفسه، وحالة كل حقل في السجل بلا أي قيمة ولا المفتاح
        del LOGS[:]
        g = F.fetch_gex()["gex"]
        check(g["spot"] == 352.71 and g["spot_src"] == "gld_close" and g["spot_date"] == "2026-12-09",
              f"gex: spot missing: the GLD close of the session itself is used ({g.get('spot')}, {g.get('spot_src')}, {g.get('spot_date')})")
        pf = g["provider_fields"]
        check(pf["spot"] == "missing" and pf["flip"] == "null" and pf["call_wall"] == "ok" and pf["date"] == "ok" and pf["total"] == "ok",
              f"gex: provider fields tell missing from null ({pf})")
        glog = "\n".join(x for x in LOGS if "GEX" in x)
        leaks = [v for v in (KEY, "352", "360", "330", "345", "1500", "15.0", "5000") if v in glog]
        check(not leaks and "spot=missing" in glog and "flip=null" in glog, f"gex: the public log has field states, no values and no key (leaks {leaks})")
        check(g["zero_all"] is None and (g["zero_note"] or {}).get("kind") == "none_within_grid" and g["fields"]["zero_gamma"] == "none_within_grid",
              f"gex: profile of one sign everywhere: no flip within ±5% is shown with its evidence ({g.get('zero_note')})")
        check(any("GEX partial" in x for x in LOGS) and not any("every indicator available" in x for x in LOGS),
              "gex: a fetch with a missing indicator logs 'partial', not 'ok'")
        # 2) السجل حسب الجلسة، ووقت الجلب منفصل، وسطر الجلب القديم يبقى
        h = json.load(open(F.GEX_HIST))
        new = [x for x in h if x.get("fetched")]
        check(len(new) == 1 and new[0]["d"] == "2026-12-09" and new[0]["fetched"] == g["asof"] and len(h) == 2,
              f"gex history: keyed by the market session, fetch time kept apart, the old fetch-dated row kept ({h})")
        F.fetch_gex()
        h = json.load(open(F.GEX_HIST))
        check(len([x for x in h if x.get("fetched")]) == 1, "gex history: a second fetch of the same session replaces its row")
        check(F.latest_of("gex", {"gex": g}) == "2026-12-09", "gex: latest_of gives the market session, not the fetch day")
        # 3) لا إغلاق لتاريخ الجلسة: لا رجوع إلى إغلاق أقدم، والفشل ظاهر بحالة الحقل
        state["body"]["date"] = "2026-12-11"
        try:
            F.fetch_gex()
            check(False, "gex: no GLD close for the session must fail, not use an older close")
        except RuntimeError as e:
            check("no GLD close for session 2026-12-11" in str(e) and "spot=missing" in str(e) and "352" not in str(e),
                  f"gex: no close for the session itself: visible failure, no older close ({e})")
        # 3ب) والتشغيل التجريبي يختبر المنحنى والجلسة السابقة رغم الرفض، ويكتب السبب بلا قيم
        shutil.copy("data.json", "data.json.bak")
        dj = json.load(open("data.json", encoding="utf-8"))
        dj["gex"] = {"market": {"session": "2026-12-08"}}
        json.dump(dj, open("data.json", "w", encoding="utf-8"))
        os.environ["DRY_RUN"] = "true"
        del calls[:], LOGS[:]
        try:
            F.fetch_gex()
        except RuntimeError:
            pass
        os.environ.pop("DRY_RUN")
        shutil.move("data.json.bak", "data.json")
        check(any(c[0].endswith("/profile") for c in calls) and any(c[1].get("date") == "2026-12-08" for c in calls)
              and any("GEX rejected" in x and "latest stored GLD close 2026-12-10" in x for x in LOGS)
              and any("GEX reply session 2026-12-11" in x for x in LOGS),
              f"gex dry run: a rejected snapshot still tests the profile and the stored session, and logs why ({len(calls)} calls)")
        state["body"] = copy.deepcopy(base)
        # 4) spot من المزوّد مفضَّل، وflip موجود من المستويات
        state["body"]["spot"] = 351.0
        state["body"]["levels"]["flip"] = 348.5
        g = F.fetch_gex()["gex"]
        check(g["spot"] == 351.0 and g["spot_src"] == "tradytics" and g["zero_all"] == 348.5 and g["zero_src"] == "levels",
              f"gex: provider spot and flip are used as sent ({g.get('spot_src')}, {g.get('zero_src')})")
        check(any("every indicator available" in x for x in LOGS), "gex: all indicators present logs 'ok: every indicator available'")
        # 5) flip غير صالح، ومنحنى بإشارتين: Zero Gamma محسوب من المنحنى
        state["body"] = copy.deepcopy(base)
        state["body"]["levels"]["flip"] = "abc"
        state["prof"] = prof_mixed
        g = F.fetch_gex()["gex"]
        pts = prof_mixed["points"]
        want = round(pts[3]["price"] + (pts[4]["price"] - pts[3]["price"]) * 0.5, 2)
        check(g["provider_fields"]["flip"] == "invalid" and g["zero_src"] == "profile_computed" and abs(g["zero_all"] - want) < 0.02,
              f"gex: invalid flip: Zero Gamma is computed from the profile sign change ({g.get('zero_all')} vs {want})")
        # 6) منحنى غير متاح: «غير متاح»، لا «لا انقلاب»
        state["prof_code"] = 403
        g = F.fetch_gex()["gex"]
        check(g["zero_all"] is None and g["zero_note"] == {"kind": "unavailable", "levels_flip": "invalid", "profile": "HTTP 403"}
              and g["fields"]["profile"] == "HTTP 403", f"gex: no flip and no profile: unavailable, never 'no flip' ({g.get('zero_note')})")
        # 7) منحنى لجلسة أخرى لا يُستعمل دليلًا
        state["prof_code"], state["prof"] = 200, dict(prof_pos, date="2026-12-08")
        g = F.fetch_gex()["gex"]
        check((g["zero_note"] or {}).get("kind") == "unavailable" and g["fields"]["profile"] == "other session",
              f"gex: a profile of another session is not evidence ({g.get('zero_note')})")
        # 8) حقل أساسي مفقود: فشل بتشخيص الحالات فقط
        state["prof"] = prof_pos
        state["body"] = copy.deepcopy(base)
        state["body"].pop("total")
        try:
            F.fetch_gex()
            check(False, "gex: a reply without total must fail")
        except RuntimeError as e:
            check("total=missing" in str(e) and KEY not in str(e), f"gex: missing total: failure names the field state only ({e})")
        state["body"] = copy.deepcopy(base)
        # 9) التشغيل التجريبي يسأل عن الجلسة المحفوظة السابقة بـ date ويكتب حالة flip فيها
        shutil.copy("data.json", "data.json.bak")
        dj = json.load(open("data.json", encoding="utf-8"))
        dj["gex"] = {"market": {"session": "2026-12-08"}}
        json.dump(dj, open("data.json", "w", encoding="utf-8"))
        os.environ["DRY_RUN"] = "true"
        del calls[:], LOGS[:]
        F.fetch_gex()
        os.environ.pop("DRY_RUN")
        shutil.move("data.json.bak", "data.json")
        probe = [c for c in calls if c[1].get("date") == "2026-12-08"]
        check(len(probe) == 1 and any("GEX probe session 2026-12-08" in x and "flip=null" in x for x in LOGS),
              f"gex dry run: the stored session is re-checked by date and its flip state logged ({len(probe)} probe calls)")
        del calls[:]
        g = F.fetch_gex()["gex"]
        check(not [c for c in calls if "date" in c[1]], "gex: no probe call outside a dry run")
        # 10) المنحنى مرة لكل جلسة: لقطة محفوظة للجلسة نفسها بمنحناها تُغني عن طلب جديد
        shutil.copy("data.json", "data.json.bak")
        dj = json.load(open("data.json", encoding="utf-8"))
        dj["gex"] = g
        json.dump(dj, open("data.json", "w", encoding="utf-8"))
        del calls[:]
        g2 = F.fetch_gex()["gex"]
        shutil.move("data.json.bak", "data.json")
        check(not [c for c in calls if c[0].endswith("/profile")] and g2["zero_note"] == g["zero_note"] and g2["fields"]["profile"] == "ok",
              f"gex: the profile of a stored same-session snapshot is reused, no second request ({len(calls)} calls)")
    finally:
        F.requests.get = get
        os.environ.pop("DRY_RUN", None)
        if key is None:
            os.environ.pop("TRADYTICS_API_KEY", None)
        else:
            os.environ["TRADYTICS_API_KEY"] = key


def test_guard(tmp, F, G):
    """الحارس يعرف أن التقرير فشل وينتظر إعادة المحاولة، بلا ادعاء أنه لم ينجح قط؛ والمخالفة بعد 24 ساعة من بدء الفشل."""
    fresh(tmp)
    run(F, at(16, 14, 7), msg(BROKEN))
    rows, hard = G.faults()
    check("`ai`" in rows, "guard: the failed report is listed in the running faults")
    check("لم ينجح قط" not in rows, "guard: no false claim that the report never succeeded")
    ok_d = real_dt.date.fromisoformat(json.load(open("data.json", encoding="utf-8"))["ai"]["latest"]["generated_utc"][:10])
    ok_ar = f"{ok_d.day} {G.MONTHS[ok_d.month - 1]}"
    check(ok_ar in rows, f"guard: the fault names the last successful report ({ok_ar}): {rows[:160]!r}")
    check(hard == [], f"guard: a report waiting for its retry is not a 24-hour violation (hard: {hard})")
    check(not leaked(rows, BROKEN), "guard: the fault line carries no raw reply")
    run(F, at(16, 14, 37), msg(BROKEN))
    run(F, at(16, 15, 7), msg(BROKEN))
    CLOCK[0] = at(16, 20, 0)
    rows, hard = G.faults()
    check("`ai`" in rows and hard == [], f"guard: a capped failure the same day is a listed fault, not yet a violation (hard: {hard})")
    CLOCK[0] = at(17, 14, 30)
    rows, hard = G.faults()
    check(hard == ["ai"], f"guard: failing for more than 24 hours since the first failure is a violation (hard: {hard})")
    S = json.load(open("status.json", encoding="utf-8"))
    S["sources"]["gex"] = {"ok": False, "skipped": True, "last_ok": "2026-11-14T21:07:01+00:00", "error": "HTTP 403"}
    json.dump(S, open("status.json", "w", encoding="utf-8"), ensure_ascii=False)
    rows, hard = G.faults()
    check("gex" in hard, f"guard: a source failing for days counts even when this run skipped it (hard: {hard})")
    S["sources"]["ai"] = {"ok": True, "state": "off", "checked": "2026-11-17T14:30:00+00:00", "last_ok": "2026-11-13T14:07:02+00:00",
                          "last_fail_at": "2026-11-16T15:07:01+00:00"}
    json.dump(S, open("status.json", "w", encoding="utf-8"), ensure_ascii=False)
    rows, hard = G.faults()
    check("`ai`: مغلق بقرار مالك المنصة، آخر تقرير 13 نوفمبر، آخر محاولة فشلت 16 نوفمبر." in rows and "ai" not in hard,
          f"guard: a report off by decision stays listed in the constitution, not as a violation (hard: {hard}): {rows[:160]!r}")
    S["sources"]["gex"] = {"ok": False, "state": "off", "last_ok": "2026-11-14T21:07:01+00:00", "error": "HTTP 403"}
    json.dump(S, open("status.json", "w", encoding="utf-8"), ensure_ascii=False)
    rows, hard = G.faults()
    check("gex" in hard, f"guard: only the AI report with ok true is exempt as off; another source marked off still counts (hard: {hard})")
    C = G.code_consts()
    lock = G.LOCK.search(G.rd(G.CONST, ""))
    check(bool(lock) and lock.group(1) == G.scoring_fingerprint(C), "guard: the scoring lock is untouched")


def test_schema(tmp, F):
    """S8: الطلب هو طلب الحكم من ai_pipeline (مخطط JSON، بحث، fallbacks مع نسخته التجريبية)، والصفحة تُنشر بالصيغة
    الجديدة، والاحتمالات في سجل المختبر وحده، ولا سطر جديد في سجل الانحياز المقفل."""
    import ai_pipeline as AP
    seen = []
    fresh(tmp)
    CLOCK[0] = at(16, 14, 7)
    del LOGS[:]
    os.environ.pop("AI_FORCE", None)
    olog = os.path.join("data", "outlook_log.json")
    before = len(json.load(open(olog, encoding="utf-8"))) if os.path.exists(olog) else 0
    good = good_text()

    def stream(payload, key, beta=None, idle=300):
        seen.append((payload, beta))
        return copy.deepcopy(msg(good))
    F._openrouter = stream
    F.main()
    ai = (json.load(open("status.json", encoding="utf-8")).get("sources") or {}).get("ai") or {}
    check(len(seen) == 1 and ai.get("ok") is True, f"S8: one judge request and the report is written (requests {len(seen)}, status {ai})")
    payload, beta = seen[0] if seen else ({}, None)
    fmt = payload.get("response_format") or {}
    check(fmt.get("type") == "json_schema" and (fmt.get("json_schema") or {}).get("schema") == AP.JUDGE_SCHEMA,
          "S8: the OpenRouter request carries the judge schema")
    check(payload.get("model") == "moonshotai/kimi-k3.1-pro" and payload.get("provider") == {"require_parameters": True}
          and (payload.get("reasoning") or {}).get("effort") == "medium",
          f"S8: the owner's model on OpenRouter, only providers that keep the schema, medium reasoning ({payload.get('model')})")
    check("tools" not in payload, "S8: the judge has no web search (AI_SEARCHES=0)")
    d = json.load(open("data.json", encoding="utf-8"))
    latest = d["ai"]["latest"]
    page = latest.get("page") or {}
    check(set(AP.TEXT_BLOCKS) <= set(page) and page.get("status", {}).get("checks") == "pass" and "_state" not in page,
          f"S8: the published report is the new page with its checks ({sorted(page)})")
    check(d["ai"]["history"][-1].get("page") == page and "state" not in d["ai"]["history"][-1], "S8: history carries the page, not the state")
    check("probabilities" not in json.dumps(page) and "prob_reason" not in json.dumps(d["ai"]),
          "S8: the judge's probabilities are not in the published report")
    lab = json.load(open(os.path.join("data", "ai_lab_log.json"), encoding="utf-8"))[-1]
    check((lab.get("judge") or {}).get("probabilities") == {"up": 30, "flat": 40, "down": 30} and lab.get("status", {}).get("ok") is True,
          "S8: the probabilities go to the lab log")
    after = len(json.load(open(olog, encoding="utf-8"))) if os.path.exists(olog) else 0
    check(after == before, f"S8: no new row in the locked outlook log ({before} -> {after})")
    u = lab.get("usage") or {}
    check(u.get("calls") == 1 and u.get("input_tokens") == 10 and u.get("output_tokens") == 10 and "cache_read_input_tokens" in u,
          f"S8: the lab log keeps the request's usage, cache reads included ({u})")
    check(not any(k in published() for k in ("cache_read_input_tokens", "input_tokens", "web_search_requests")),
          "S8: no usage in the Actions log, data.json, status.json or state.json")
    seen.clear()
    CLOCK[0] = at(17, 14, 7)
    F.main()
    check(len(seen) == 1, f"S8: the next day's report is requested ({len(seen)})")
    user = json.loads(seen[0][0]["messages"][-1]["content"]) if seen else {}
    check(bool(user.get("data")) and "today" in user, "S8: the judge receives the platform data")
    page2 = json.load(open("data.json", encoding="utf-8"))["ai"]["latest"].get("page") or {}
    check(not any("لا تقرير سابق" in c for c in page2.get("changed") or []), "S8: the next report compares with the previous one (state carried)")

def test_pause_fallback(tmp, F):
    """S8: pause_turn يُكمَل بإعادة الرد كما هو مع معرّف الحاوية، والنموذج المعروض هو من كتب فعلًا بعد fallback."""
    fresh(tmp)
    CLOCK[0] = at(16, 14, 7)
    os.environ.pop("AI_FORCE", None)
    good = good_text()
    paused = {"model": "claude-opus-5-5", "stop_reason": "pause_turn", "container": {"id": "cntr_1"},
              "content": [{"type": "fallback", "from": {"model": "claude-opus-5-5"}, "to": {"model": "claude-opus-5"}},
                          {"type": "server_tool_use", "id": "s1", "name": "web_search", "input": {"query": "gold"}}]}
    seen = []

    def stream(payload, key, beta=None, idle=300):
        seen.append(copy.deepcopy(payload))
        return copy.deepcopy(paused if len(seen) == 1 else msg(good))
    F._claude_stream = stream
    model, F.AI_MODEL = F.AI_MODEL, "claude-opus-5-5"          # مسار Claude يبقى ممكنًا بـ AI_MODEL=claude-…
    try:
        F.main()
    finally:
        F.AI_MODEL = model
    check(len(seen) == 2 and seen[1]["messages"][-1] == {"role": "assistant", "content": paused["content"]}
          and seen[1].get("container") == "cntr_1" and "container" not in seen[0],
          f"pause: the paused reply is sent back unchanged with its container ({len(seen)} requests)")
    latest = json.load(open("data.json", encoding="utf-8"))["ai"]["latest"]
    check(latest.get("model") == "claude-opus-5" and latest["page"]["status"]["model"] == "claude-opus-5",
          f"fallback: the report names the model that wrote it ({latest.get('model')})")
    lab = json.load(open(os.path.join("data", "ai_lab_log.json"), encoding="utf-8"))[-1]
    check(lab.get("queries") == ["gold"] and lab.get("served_model") == "claude-opus-5", "pause: the search query is logged in the lab log")
    check((lab.get("usage") or {}).get("calls") == 2, f"pause: usage sums both calls of the paused request ({lab.get('usage')})")


def main():
    tmp, F, G = setup()
    try:
        test_holiday(tmp, F, G)
        test_cycle(tmp, F, G)
        test_recover_same_day(tmp, F)
        test_force(tmp, F)
        test_manual_independent(tmp, F)
        test_legacy_state(tmp, F)
        test_kinds_and_leaks(tmp, F)
        test_http_detail(tmp, F)
        test_gex_stale(tmp, F)
        test_gex_spot(tmp, F)
        test_guard(tmp, F, G)
        test_schema(tmp, F)
        test_pause_fallback(tmp, F)
        wf = open(os.path.join(ROOT, ".github/workflows/update.yml"), encoding="utf-8").read()
        keys = [l.strip() for l in wf.splitlines() if l.strip().startswith(("ANTHROPIC_API_KEY:", "OPENROUTER_API_KEY:", "AI_REPORT:"))]
        check(keys == ["ANTHROPIC_API_KEY: ${{ github.event.inputs.dry_run != 'true' && secrets.ANTHROPIC_API_KEY || '' }}",
                       "OPENROUTER_API_KEY: ${{ github.event.inputs.dry_run != 'true' && secrets.OPENROUTER_API_KEY || '' }}",
                       "AI_REPORT: ${{ vars.AI_MODE != 'off' && github.event.inputs.dry_run != 'true' && 'on' || '' }}"],
              f"8 Dec: the daily report is scheduled (off only with AI_MODE=off or a dry run) ({keys})")
        os.environ.pop("AI_REPORT")
        old = {"day": "2026-11-15", "at": "2026-11-15T14:07:01+00:00", "since": "2026-11-15T14:07:01+00:00", "kind": "parse",
               "attempts": 3, "error": "parse; attempt 3/3; no more attempts today", "retry_after": None}
        try:
            for force in (False, True):
                fresh(tmp, old)
                p = os.path.join("data", "state.json")
                st = json.load(open(p, encoding="utf-8"))
                st["ai_pending"] = {"cot": "2026-11-14"}
                json.dump(st, open(p, "w", encoding="utf-8"), ensure_ascii=False)
                if force:
                    os.environ["EXPERIMENT_MODEL"] = "claude-haiku-5-5"
                ai, st, n = run(F, at(16, 14, 7), None, force=force)
                os.environ.pop("EXPERIMENT_MODEL", None)
                check(n == 0 and ai.get("ok") is True and ai.get("state") == "off" and ai.get("last_fail_at") == old["at"]
                      and (st.get("ai_fail") or {}).get("paused") is True and (st.get("ai_pending") or {}).get("cot") == "2026-11-14",
                      f"F33: report off (force={force}): no request, status says off by decision, last failure kept as info, "
                      f"pending triggers kept (requests {n}, status {ai}, pending {st.get('ai_pending')})")
        finally:
            os.environ["AI_REPORT"] = "on"
        # أُعيد فتح التقرير بعد إغلاق: فشل جديد يُقاس من الآن، لا يرث since من قبل الإغلاق
        ai, st, n = run(F, at(16, 14, 37), msg(BROKEN))
        check(n > 0 and ai.get("ok") is False and (st.get("ai_fail") or {}).get("since", "")[:16] == "2026-11-16T14:37"
              and "paused" not in (st.get("ai_fail") or {}),
              f"F33: reopened after off, a new failure counts from now, not from before the pause (since {(st.get('ai_fail') or {}).get('since')})")
        # فشل تشغيل يدوي ثم تشغيل مغلق: أثر الفشل يبقى في الحالة (ملاحظة المبرمج 1)
        os.environ.pop("AI_REPORT")
        try:
            ai, st, n = run(F, at(16, 15, 7), None)
        finally:
            os.environ["AI_REPORT"] = "on"
        check(n == 0 and ai.get("state") == "off" and (ai.get("last_fail_at") or "")[:16] == "2026-11-16T14:37",
              f"F33: a failed manual run stays visible after the next closed run ({ai})")
        key = os.environ.pop("OPENROUTER_API_KEY")
        try:
            fresh(tmp, old)
            ai, st, n = run(F, at(16, 14, 7), None)
        finally:
            os.environ["OPENROUTER_API_KEY"] = key
        check(n == 0 and ai.get("ok") is False and ai.get("state") == "no_key" and (st.get("ai_fail") or {}).get("since") == old["since"],
              f"F34: with AI_REPORT=on but no key, the cause shown is the missing key and the old failure is kept (requests {n}, status {ai})")
        key = os.environ.pop("OPENROUTER_API_KEY")
        try:
            fresh(tmp)
            ai, st, n = run(F, at(16, 14, 7), None)
        finally:
            os.environ["OPENROUTER_API_KEY"] = key
        check(n == 0 and ai.get("ok") is False and ai.get("state") == "no_key",
              f"F34: with AI_REPORT=on, no key and no earlier failure, the failure is still visible (requests {n}, status {ai})")
        check(NET == [], f"network: no HTTP request left the test ({len(NET)} attempted: {NET[:3]})")
    finally:
        os.chdir(ROOT)
        shutil.rmtree(tmp, ignore_errors=True)
    print(f"\n{len(FAILS)} failure(s)")
    sys.exit(1 if FAILS else 0)


if __name__ == "__main__":
    main()
