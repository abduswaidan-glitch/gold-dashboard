#!/usr/bin/env python3
"""سجل Actions عام (الدليل 1.4، F27): لا سعر ولا GEX ولا منطقة ولا أطنان ولا كلفة ولا نص استثناء.

    python tests/test_logs.py

ثلاثة فحوص بلا شبكة:
1) فحص ثابت لكل استدعاء log() في fetch_gold.py: لا مفتاح بيانات ولا repr/str لاستثناء ولا «$» قبل قيمة ولا كلفة.
2) فحص التشغيل: _quiet تُبقي التواريخ والأوقات و«HTTP ###» والعدد حتى 99 فقط، وlog(استثناء) يطبع النوع والرمز.
3) طفرة: إعادة سطر «price ok: $...» القديم تُكتشف في الفحص الثابت، ولا يظهر رقمه في السطر المطبوع.
ومعها: الحارس يطبع رسائله بلا ما بين «»، وfj_listen يطبع نوع الخطأ فقط، وخطأ وسيط GEX لا يحمل السر ولا جسم الرد.
"""
import ast
import contextlib
import io
import json
import os
import re
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
FAILS = []

# مفاتيح وأسماء تحمل قيم بيانات: لا تدخل سطر سجل
DENY_KEYS = {"price", "poc", "val", "vah", "singles", "total", "lo", "hi", "actual", "forecast", "previous",
             "gc_ratio", "total_m", "zero_all", "zero_near", "put_wall", "call_wall", "s_gld", "price_gc", "spot",
             "global_holdings_t", "avg_cost", "net", "price_now", "input_tokens", "output_tokens",
             "cache_creation_input_tokens", "cache_read_input_tokens", "web_search_requests"}
DENY_NAMES = {"S", "kg", "cost", "rejected", "live", "lbma", "_cost", "vals"}
EXC_NAMES = {"e", "ex", "err", "exc"}
# ما يجوز أن يبقى من الأرقام في سطر السجل
ALLOWED = re.compile(r"\d{4}-\d{2}-\d{2}(?:[T ]\d{2}:\d{2}(?::\d{2})?(?:\.\d+)?)?(?:Z|[+-]\d{2}:?\d{2})?"
                     r"|\b\d{4}-\d{2}\b|\b\d{2}:\d{2}(?::\d{2})?\b|\bHTTP \d{3}\b|(?<![\d.])\d{1,2}(?![\d.,])|[A-Za-z_]\w*")


def check(name, ok, detail=""):
    print(("ok   " if ok else "FAIL ") + name + (f" — {detail}" if detail and not ok else ""))
    if not ok:
        FAILS.append(name)


def log_problems(src):
    """كل مشكلة في استدعاءات log() داخل نص مصدر: (السطر، السبب)."""
    out = []
    for node in ast.walk(ast.parse(src)):
        if not (isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "log"):
            continue
        # len(x) عدد، وmax(x)/min(x) على قاموس مفاتيحه تواريخ: مسموحان
        counted = {id(a) for c in ast.walk(node) if isinstance(c, ast.Call) and isinstance(c.func, ast.Name)
                   and c.func.id in ("len", "max", "min") for a in c.args}
        counted |= {id(c.test) for c in ast.walk(node) if isinstance(c, ast.IfExp)}     # «if x» صحة لا قيمة
        for sub in ast.walk(node):
            if isinstance(sub, ast.Subscript) and isinstance(sub.slice, ast.Constant) and sub.slice.value in DENY_KEYS:
                out.append((node.lineno, f"key {sub.slice.value!r}"))
            if (isinstance(sub, ast.Call) and isinstance(sub.func, ast.Attribute) and sub.func.attr == "get"
                    and sub.args and isinstance(sub.args[0], ast.Constant) and sub.args[0].value in DENY_KEYS):
                out.append((node.lineno, f"get {sub.args[0].value!r}"))
            if isinstance(sub, ast.Name) and sub.id in DENY_NAMES and id(sub) not in counted:
                out.append((node.lineno, f"name {sub.id}"))
            if (isinstance(sub, ast.Call) and isinstance(sub.func, ast.Name) and sub.func.id in ("repr", "str")
                    and sub.args and isinstance(sub.args[0], ast.Name) and sub.args[0].id in EXC_NAMES):
                out.append((node.lineno, f"{sub.func.id}({sub.args[0].id})"))
            if isinstance(sub, ast.JoinedStr):
                for a, b in zip(sub.values, sub.values[1:]):
                    if isinstance(a, ast.Constant) and str(a.value).endswith("$") and isinstance(b, ast.FormattedValue):
                        out.append((node.lineno, "$ before a value"))
    return out


def main():
    src = open(os.path.join(ROOT, "fetch_gold.py"), encoding="utf-8").read()

    # 1) الفحص الثابت
    probs = log_problems(src)
    check("static: no data value, cost or exception text in any log() call", not probs, str(probs[:8]))
    prints = [n.lineno for n in ast.walk(ast.parse(src))
              if isinstance(n, ast.Call) and isinstance(n.func, ast.Name) and n.func.id == "print"]
    check("static: print() only inside log()", len(prints) == 1, str(prints))
    check("static: no cost estimate left in fetch_gold.py", "_cost(" not in src.replace("_no_cost(", "")
          and "PRICES_PER_MTOK" not in src)

    # 2) فحص التشغيل
    import fetch_gold as fg
    samples = {
        "price ok: $4,123.40 at 2026-12-04T21:00:00+00:00 (1203 daily closes, 40 hourly)": "4,123",
        "GEX ok: GLD 380.25, net -12.5M per 1%, zero 381 / near 379, walls 370-400": "380",
        "13F ok: 12 quarters, latest 2026-09 (312 institutions, 1,234.5 t)": "1,234",
        "COMEX ok: 2026-12-04, total 35,123,456 oz, 9 depositories": "35,123",
        "EXPERIMENT claude-opus-5-5 effort=high: 3 calls, est. $0.412": "0.412",
        "zones: Z1 4100-4150, Z2 4210-4230": "4100",
        "Cboe HTTP 403 at 14:30:05": None,
        "edge hit 68% (n 57), cover 93 %": "68%",
    }
    for text, secret in samples.items():
        q = fg._quiet(text)
        left = ALLOWED.sub("", q)
        check(f"_quiet: «{text[:40]}…» keeps no data number", not re.search(r"\d", left), q)
        if secret:
            check(f"_quiet: {secret} gone", secret not in q, q)
    q = fg._quiet("price ok: at 2026-12-04T21:00:00+00:00 (33 daily closes), HTTP 503, 13F, claude-opus-5-5")
    check("_quiet keeps dates, HTTP codes, small counts and names",
          all(k in q for k in ("2026-12-04T21:00:00+00:00", "33 daily", "HTTP 503", "13F", "claude-opus-5-5")), q)

    class Resp:
        status_code = 503

    class Boom(RuntimeError):
        response = Resp()

    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        fg.log("GEX live FAILED:", Boom("GLD spot 380.25 from <html>secret page</html>"))
        fg.log("SGE FAILED:", ValueError("premium 12.5 USD/oz"))
    out = buf.getvalue()
    check("log(exception) prints type and HTTP code only",
          "Boom HTTP 503" in out and "ValueError" in out and "secret page" not in out and "380" not in out
          and "12.5" not in out, out)
    err = fg.ClaudeHTTPError(429, '{"type":"error","error":{"type":"rate_limit_error","message":"APIBODY 77.7"}}')
    check("_err(ClaudeHTTPError) keeps status and type, not body",
          fg._err(err).startswith("ClaudeHTTPError HTTP 429") and "77.7" not in fg._err(err), fg._err(err))

    # 3) الطفرة: السطر القديم يعود
    mutant = src.replace('log(f"price ok: at {last[\'time\']}',
                         'log(f"price ok: ${last[\'price\']} at {last[\'time\']}', 1)
    check("mutation: the old «price ok: $…» line is in place", mutant != src)
    mp = log_problems(mutant)
    check("mutation: static check catches it", any("price" in r or "$" in r for _, r in mp), str(mp))
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        fg.log(f"price ok: ${4123.4} at 2026-12-04T21:00:00+00:00 (1203 daily closes, 40 hourly)")
    check("mutation: printed line still has no price", "4123" not in buf.getvalue(), buf.getvalue())

    # الحارس وfj_listen
    import constitution_guard as cg
    m = cg.public("CONSTITUTION.md: gld_close مكتوب «4,123.40» والحقيقة «4,150.10»")
    check("guard: printed message drops values between «»", "4,123" not in m and "«…»" in m, m)
    # الحارس فعليًا على قيمة منحرفة: كما في الحلقة (--fix-data --status) وبلا --fix-data (تحذير drift)
    import shutil
    import subprocess
    import tempfile
    with tempfile.TemporaryDirectory() as tmp:
        dst = os.path.join(tmp, "repo")
        shutil.copytree(ROOT, dst, ignore=shutil.ignore_patterns(".git", "__pycache__", "node_modules"))
        cpath = os.path.join(dst, "CONSTITUTION.md")
        ctext = open(cpath, encoding="utf-8").read()
        mk = re.search(r"<!--a:(edge0_up1)-->([^<]+)<!--/a-->", ctext)
        check("guard drift: the edge0_up1 marker exists", bool(mk))
        if mk:
            truth = mk.group(2).strip()
            planted = "73.91%"
            with open(cpath, "w", encoding="utf-8") as f:
                f.write(ctext.replace(mk.group(0), f"<!--a:edge0_up1-->{planted}<!--/a-->", 1))
            plain = subprocess.run([sys.executable, "constitution_guard.py"], cwd=dst, capture_output=True, text=True)
            check("guard drift: the warning is printed", "edge0_up1" in plain.stdout, plain.stdout[-400:])
            check("guard drift: neither the written nor the true value is printed",
                  planted not in plain.stdout and truth not in plain.stdout and "73.91" not in plain.stdout,
                  plain.stdout[-400:])
            fixed = subprocess.run([sys.executable, "constitution_guard.py", "--fix-data", "--status"], cwd=dst,
                                   capture_output=True, text=True)
            check("guard --fix-data --status: the fix is reported by key, without values",
                  "edge0_up1" in fixed.stdout and planted not in fixed.stdout and "73.91" not in fixed.stdout,
                  fixed.stdout[-400:])
            check("guard --fix-data: the marker now holds the true value",
                  f"<!--a:edge0_up1-->{truth}<!--/a-->" in open(cpath, encoding="utf-8").read())

    gsrc = open(os.path.join(ROOT, "constitution_guard.py"), encoding="utf-8").read()
    check("guard: warnings and violations print through public()",
          'print("[guard] warning:", public(m))' in gsrc and "{public(m)}" in gsrc)
    fsrc = open(os.path.join(ROOT, "fj_listen.py"), encoding="utf-8").read()
    check("fj_listen: no repr/str of an exception in a log line",
          not re.search(r"log\([^\n]*(?:repr|str)\((?:e|ex)\)", fsrc))

    # GEX من Tradytics (8 ديسمبر): المفتاح في رابط الطلب، فلا يظهر في رسالة الخطأ، لا من رد فاشل ولا من استثناء شبكة
    import fetch_gold as F
    key = "tradytics-key-" + "x" * 20
    class Resp:
        status_code, headers, text = 403, {}, "denied " + key
    real_get, env = F.requests.get, dict(os.environ)
    os.environ["TRADYTICS_API_KEY"] = key
    errs = []
    try:
        for fake in (lambda *a, **k: Resp(),
                     lambda url, params=None, **k: (_ for _ in ()).throw(F.requests.ConnectionError(f"{url}?apiKey={params['apiKey']}"))):
            F.requests.get = fake
            try:
                F.fetch_gex()
                errs.append("")
            except RuntimeError as e:
                errs.append(str(e))
        os.environ.pop("TRADYTICS_API_KEY")
        try:
            F.fetch_gex()
        except RuntimeError as e:
            errs.append(str(e))
    finally:
        F.requests.get = real_get
        os.environ.clear(); os.environ.update(env)
    check("gex tradytics: errors carry the status or the error type, never the key",
          errs == ["Tradytics GLD: HTTP 403", "Tradytics GLD: ConnectionError", "needs the TRADYTICS_API_KEY secret"], str(errs))

    # ردّهم بلا spot (9 ديسمبر): السعر آخر إغلاق GLD محفوظ في تاريخ جلستهم أو قبله، لا إغلاق بعده
    import tempfile
    reply = {"data": {"time": "2026-12-09T19:40:21Z", "date": "2026-12-09", "unit": "usd_per_1pct_move", "total": -9.5e8,
                      "levels": {"call_wall": 360, "put_wall": 330, "flip": None},
                      "rows": [{"strike": k, "call": 1e6, "put": 2e6, "net": -1e6} for k in range(300, 400, 5)]}}
    class Ok:
        status_code, headers = 200, {}
        def json(self): return reply
    cwd = os.getcwd()
    with tempfile.TemporaryDirectory() as tmp:
        os.chdir(tmp); os.makedirs("data")
        F.save(F.GLD_CLOSE, {"2026-12-07": 346.38, "2026-12-09": 349.1, "2026-12-10": 999.0})
        os.environ["TRADYTICS_API_KEY"] = key
        F.requests.get = lambda *a, **k: Ok()
        try:
            g = F.fetch_gex()["gex"]
        finally:
            F.requests.get = real_get
            os.environ.clear(); os.environ.update(env)
            os.chdir(cwd)
    check("gex tradytics: no spot in the reply -> GLD close of their session date", g["spot"] == 349.1
          and g["total_m"] == -950.0 and g["zero_all"] is None and g["strikes"], str(g.get("spot")))


    # OpenRouter (8 ديسمبر): ردّ Chat Completions يُقرأ بشكل Messages API، والقطع عند الحد يبقى قطعًا، والخطأ بلا المفتاح
    okey = "sk-or-" + "y" * 30
    class OR:
        def __init__(self, code, body):
            self.status_code, self._b, self.text = code, body, json.dumps(body) + " " + okey
        def json(self):
            return self._b
    real_post, sent = F.requests.post, []
    body = {"model": "moonshotai/kimi-k3.1-pro", "choices": [{"finish_reason": "stop", "message": {"content": "{\"a\":1}"}}],
            "usage": {"prompt_tokens": 7, "completion_tokens": 3, "prompt_tokens_details": {"cached_tokens": 5}}}
    try:
        F.requests.post = lambda url, **k: sent.append((url, k["headers"])) or OR(200, body)
        r = F._openrouter({"model": "x"}, okey)
        body["choices"][0]["finish_reason"] = "length"
        cut = F._openrouter({"model": "x"}, okey)
        F.requests.post = lambda url, **k: OR(402, {"error": {"code": 402, "message": "Insufficient credits"}})
        try:
            F._openrouter({"model": "x"}, okey)
            err = None
        except F.ClaudeHTTPError as e:
            err = e
    finally:
        F.requests.post = real_post
    check("openrouter: reply read as a Messages API text block with usage, cache reads included",
          r["stop_reason"] == "end_turn" and r["content"] == [{"type": "text", "text": "{\"a\":1}"}]
          and r["usage"] == {"input_tokens": 7, "output_tokens": 3, "cache_read_input_tokens": 5}
          and sent[0][0] == F.OPENROUTER_URL and sent[0][1]["Authorization"] == "Bearer " + okey, str(r))
    check("openrouter: a reply cut at max_tokens is not end_turn", cut["stop_reason"] == "max_tokens", str(cut["stop_reason"]))
    check("openrouter: an HTTP error keeps its status and never shows the key",
          err is not None and err.status == 402 and okey not in str(err) and okey not in err.tag(), repr(err))

    print(f"\n{'FAILED: ' + ', '.join(FAILS) if FAILS else 'all checks passed'}")
    return 1 if FAILS else 0


if __name__ == "__main__":
    sys.exit(main())
