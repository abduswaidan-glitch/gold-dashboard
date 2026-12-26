"""إفصاحات 13F المفردة فور نشرها، وتغطية البنوك المركزية (المرحلة 3ب من «الرصد المبكر»). بلا شبكة: ملفات اصطناعية ببنية EDGAR.
    python tests/test_f13_early.py

ما يثبته:
1) قراءة فهرس EDGAR اليومي وملف الإيداع بالقواعد نفسها في الملف المجمّع: أسهم فقط، بلا خيارات.
2) نوعا الإفصاح المعدّل: «إعادة بيان» تحل محل الأصل، و«حيازات جديدة» تُضاف.
3) ارتفاع السعر وحده لا يظهر شراءً، ومن لم يودع بعد لا يُحسب خارجًا من الذهب.
4) التغطية بالعدد وبالحجم، والمطابقة مع الملف المجمّع مؤسسةً مؤسسة مع سبب كل فرق.
5) التقدّم بميزانية طلبات محدودة، والاستئناف، وأيام بلا فهرس، وتغيّر العنوان.
6) قياسات تغطية البنوك المركزية الثلاثة.
7) طلبات SEC بتعريف المنصة المعلن، والمصدر لا يطلق تقريرًا مدفوعًا ولا يدخل التقرير الذكي.
"""
import datetime as dt
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
import fetch_gold as F            # noqa: E402

FAILS = []


def check(cond, msg):
    print(("PASS " if cond else "FAIL ") + msg)
    if not cond:
        FAILS.append(msg)


def raises(fn):
    try:
        fn()
    except Exception as e:      # noqa: BLE001
        return str(e) or type(e).__name__
    return ""


# ------------------------------------------------------------------ فهرس EDGAR اليومي
HEAD = ("Description:           Daily Index of EDGAR Dissemination Feed by Form Type\nLast Data Received:    Nov 13, 2026\n\n"
        "Form Type   Company Name                                                  CIK         Date Filed  File Name\n" + "-" * 105 + "\n")


def idx(*rows):
    return HEAD + "".join(f"{form:<12}{name:<62}{cik:<12}{date:<12}edgar/data/{cik}/{acc}.txt\n" for form, name, cik, date, acc in rows)


I1 = idx(("10-Q", "SOME BANK  CORP", "19617", "20261113", "0000019617-26-000300"),
         ("13F-HR", "JPMORGAN CHASE & CO", "19617", "20261113", "0000019617-26-000301"),
         ("13F-HR", "NOT TRACKED CAPITAL LLC", "555", "20261113", "0000000555-26-000001"),
         ("13F-HR/A", "T. ROWE  PRICE ASSOCIATES INC /MD/", "947263", "20261113", "0000947263-26-000009"),
         ("13F-NT", "JPMORGAN CHASE & CO", "19617", "20261113", "0000019617-26-000302"))
rows = F.edgar_daily_13f(I1, {"19617", "947263"})
check(rows == [["19617", "2026-11-13", "edgar/data/19617/0000019617-26-000301.txt", "13F-HR"],
               ["947263", "2026-11-13", "edgar/data/947263/0000947263-26-000009.txt", "13F-HR/A"]],
      f"daily index: holdings reports and amendments of tracked institutions only; notices and other forms are left out ({len(rows)} rows)")
check("unexpected layout" in raises(lambda: F.edgar_daily_13f("<html>Request Rate Threshold Exceeded</html>", {"1"})),
      "daily index: an unexpected page fails, it is not read as a day with no filings")

# ------------------------------------------------------------------ ملف الإيداع
ROW = ("<{p}infoTable><{p}nameOfIssuer>{name}</{p}nameOfIssuer><{p}titleOfClass>{title}</{p}titleOfClass><{p}cusip>{cusip}</{p}cusip>"
       "<{p}value>{value}</{p}value><{p}shrsOrPrnAmt><{p}sshPrnamt>{sh}</{p}sshPrnamt><{p}sshPrnamtType>{kind}</{p}sshPrnamtType></{p}shrsOrPrnAmt>"
       "{put}<{p}investmentDiscretion>SOLE</{p}investmentDiscretion></{p}infoTable>\n")


def filing(period, rows, amend="", rtype="13F HOLDINGS REPORT", p=""):
    body = "".join(ROW.format(p=p, name=n, title=t, cusip=c, value=v, sh=s, kind=k, put=f"<{p}putCall>{pc}</{p}putCall>" if pc else "")
                   for n, t, c, v, s, k, pc in rows)
    am = f"<isAmendment>true</isAmendment><amendmentInfo><amendmentType>{amend}</amendmentType></amendmentInfo>" if amend else "<isAmendment>false</isAmendment>"
    return (f"<SEC-HEADER>\nCONFORMED SUBMISSION TYPE:\t13F-HR\nCONFORMED PERIOD OF REPORT:\t{period.replace('-', '')}\nFILED AS OF DATE:\t\t20261113\n</SEC-HEADER>\n"
            f"<DOCUMENT>\n<TYPE>13F-HR\n<XML>\n<edgarSubmission><formData><coverPage><reportCalendarOrQuarter>09-30-2026</reportCalendarOrQuarter>{am}"
            f"<reportType>{rtype}</reportType></coverPage></formData></edgarSubmission>\n</XML>\n</DOCUMENT>\n"
            f"<DOCUMENT>\n<TYPE>INFORMATION TABLE\n<XML>\n<{p}informationTable xmlns=\"http://www.sec.gov/edgar/document/thirteenf/informationtable\">\n{body}</{p}informationTable>\n</XML>\n</DOCUMENT>\n")


GLD = ("SPDR GOLD TR", "GOLD SHS", "78463V107")
IAU = ("ISHARES GOLD TR", "ISHARES NEW", "464285204")
BASE_ROWS = [(*GLD, 3_000_000, 10_000, "SH", ""), (*GLD, 900_000, 3_000, "SH", "Put"), (*GLD, 50_000, 500, "PRN", ""),
             (*IAU, 70_000, 2_000, "SH", ""), ("NEWMONT CORP", "COM", "651639106", 99_000, 7_000, "SH", ""),
             ("ISHARES GOLD TR", "ISHARES NEW", "464285204", 35_000, 1_000, "SH", "")]
period, amend, rtype, funds, n = F.parse_13f_filing(filing("2026-09-30", BASE_ROWS, p="ns1:"))
check(period == "2026-09-30" and funds == {"GLD": 10_000, "IAU": 3_000} and n == 6 and amend == "" and "HOLDINGS" in rtype,
      f"filing: shares of the gold funds only; options, principal amounts and miners are left out, namespaced tags are read ({funds})")


def job(q="2026-09-30"):
    return {"quarter": q, "tracked": ["1", "2", "3", "4"], "days": [], "missing": [], "queue": [], "seen": [], "filed": {}, "hold": {}, "failed": []}


j = job()
F.f13_apply(j, "1", "2026-11-10", "13F-HR", filing("2026-09-30", BASE_ROWS))
F.f13_apply(j, "1", "2026-11-20", "13F-HR/A", filing("2026-09-30", [(*GLD, 1, 4_000, "SH", "")], amend="NEW HOLDINGS"))
check(j["hold"]["1"] == {"GLD": 14_000, "IAU": 3_000} and j["filed"]["1"] == "2026-11-20", f"amendment 'new holdings' is added to the original ({j['hold']['1']})")
F.f13_apply(j, "1", "2026-11-25", "13F-HR/A", filing("2026-09-30", [(*GLD, 1, 9_000, "SH", "")], amend="RESTATEMENT"))
check(j["hold"]["1"] == {"GLD": 9_000}, f"amendment 'restatement' replaces what came before ({j['hold']['1']})")
F.f13_apply(j, "1", "2026-11-26", "13F-HR/A", filing("2026-06-30", [(*GLD, 1, 1, "SH", "")], amend="RESTATEMENT"))
F.f13_apply(j, "1", "2026-11-27", "13F-HR", filing("2026-09-30", [], rtype="13F NOTICE"))
check(j["hold"]["1"] == {"GLD": 9_000}, "an amendment of another quarter and a notice change nothing")
check(F.f13_apply(j, "2", "2026-11-10", "13F-HR", filing("2026-09-30", [("NEWMONT CORP", "COM", "651639106", 1, 5, "SH", "")])) is None
      and j["hold"]["2"] == {} and "2" in j["filed"], "a filer with no gold fund is recorded as filed with nothing held")
check(F.f13_apply(j, "3", "2026-11-10", "13F-HR", filing("2026-09-30", [])) == "no holdings table parsed" and "3" not in j["filed"],
      "an original report whose table cannot be read is a recorded failure, not a filer with nothing")
check(F.f13_apply(j, "3", "2026-11-10", "13F-HR", "<html>blocked</html>") == "no report period", "a page that is not a filing is a recorded failure")
F.f13_apply(j, "1", "2026-11-28", "13F-HR", filing("2026-09-30", [(*GLD, 1, 77, "SH", "")], rtype="13F NOTICE"))
check(j["hold"]["1"] == {"GLD": 9_000}, "a notice is ignored even when it carries a table")
F.f13_apply(j, "1", "2026-11-29", "13F-HR/A", filing("2026-09-30", [("NEWMONT CORP", "COM", "651639106", 1, 5, "SH", "")], amend="RESTATEMENT"))
check(j["hold"]["1"] == {"GLD": 9_000}, "a restatement with no gold fund leaves the holding as the quarterly file does")
check(F.f13_apply(j, "4", "2026-11-20", "13F-HR/A", filing("2026-09-30", [(*GLD, 1, 4_000, "SH", "")], amend="NEW HOLDINGS")) == "amendment without a readable original"
      and F.f13_apply(j, "4", "2026-11-21", "13F-HR/A", filing("2026-09-30", [("NEWMONT CORP", "COM", "651639106", 1, 5, "SH", "")], amend="RESTATEMENT")) == "amendment without a readable original"
      and "4" not in j["filed"] and "4" not in j["hold"], "an amendment with no readable original before it does not make the institution a filer with a partial holding")
F.f13_apply(j, "4", "2026-11-22", "13F-HR/A", filing("2026-09-30", [(*IAU, 1, 300, "SH", "")], amend="RESTATEMENT"))
check(j["hold"]["4"] == {"IAU": 300} and j["filed"]["4"] == "2026-11-22", "a restatement that carries the holding stands in for a missing original")

# ------------------------------------------------------------------ التقدّم بميزانية محدودة
D = dt.date
check(F.f13_window("2026-09-30", D(2026, 12, 26))[0] == "2026-10-01" and F.f13_window("2026-09-30", D(2026, 12, 26))[-1] == "2026-11-30"
      and len(F.f13_window("2026-09-30", D(2026, 12, 26))) == 43 and F.f13_window("2026-12-31", D(2026, 12, 26)) == []
      and F.f13_window("2026-12-31", D(2027, 1, 6)) == ["2027-01-01", "2027-01-04", "2027-01-05"],
      "window: weekdays from the day after the quarter to the end of the second month, never today")
A, B = "edgar/data/1/0000000001-26-000001.txt", "edgar/data/2/0000000002-26-000001.txt"
WEB = {"20261001": idx(("13F-HR", "ALPHA", "1", "20261001", "0000000001-26-000001")),
       "20261002": idx(("13F-HR", "BETA  CAPITAL", "2", "20261002", "0000000002-26-000001"), ("13F-HR", "ALPHA", "1", "20261001", "0000000001-26-000001")),
       A: filing("2026-09-30", [(*GLD, 1, 100, "SH", "")]), B: filing("2026-09-30", [(*IAU, 1, 700, "SH", "")])}
asked = []


def get(url):
    asked.append(url)
    key = url.replace(F.EDGAR, "")
    if "daily-index" in key:
        return WEB.get(key.split("form.")[1][:8], HEAD if key.split("form.")[1][:8] not in ("20261005",) else None)
    return WEB.get(key)


Q, TODAY = ("2026-09-30", "2026-12-31"), D(2026, 12, 26)
st = F.f13_early_step({}, Q, {"1", "2", "3", "4"}, TODAY, get, budget=3)
b = st["jobs"]["2026-09-30"]
check(len(asked) == 3 and b["days"] == ["2026-10-01", "2026-10-02"] and b["hold"] == {"1": {"GLD": 100}} and len(b["queue"]) == 1,
      f"step: three requests and no more; the filing of the first day is applied before the next index is read ({asked[-1][-30:]})")
check("/2026/QTR4/form.20261001.idx" in asked[0], f"step: the daily index address ({asked[0]})")
st = F.f13_early_step(st, Q, {"1", "2", "3", "4"}, TODAY, get, budget=500)
b = st["jobs"]["2026-09-30"]
check(b["hold"] == {"1": {"GLD": 100}, "2": {"IAU": 700}} and len(b["days"]) == 43 and b["missing"] == ["2026-10-05"] and not b["queue"]
      and sum(u.endswith(A) for u in asked) == 1, "step: resumes where it stopped, a filing listed twice is read once, a day with no index is a holiday")
real_parse = F.parse_13f_filing
F.parse_13f_filing = lambda text: 1 / 0
try:
    boom = F.f13_early_step({}, Q, {"1"}, TODAY, lambda u: WEB["20261001"] if "form.20261001" in u else "x" if "edgar/data" in u else HEAD, budget=500)
finally:
    F.parse_13f_filing = real_parse
bj = boom["jobs"]["2026-09-30"]
check(len(bj["days"]) == 43 and not bj["queue"] and len(bj["failed"]) == 1 and bj["failed"][0][3].startswith("unreadable"),
      "step: a file whose reading crashes is recorded and does not block the queue")
n0 = len(asked)
F.f13_early_step(st, Q, {"1", "2", "3", "4"}, TODAY, get, budget=500)
check(len(asked) == n0, "step: nothing left to ask once the window is done")
check("address may have changed" in raises(lambda: F.f13_early_step({}, Q, {"1"}, TODAY, lambda u: None, budget=50)),
      "step: no index at all for six business days is an error, not six holidays")
live_state = F.f13_early_step({}, ("2026-09-30", "2026-12-31"), {"1"}, D(2027, 1, 6), lambda u: None if "daily-index/2027" in u else HEAD, budget=500)
check(live_state["jobs"]["2026-12-31"]["days"] == ["2027-01-01"] == live_state["jobs"]["2026-12-31"]["missing"],
      "step: a missing index of the last few days (4 and 5 January) is asked again later; only the old one (1 January) is a holiday")
order = []
F.f13_early_step({}, Q, {"1"}, D(2027, 1, 20), lambda u: order.append(u) or HEAD, budget=4)
check(all("daily-index/2027" in u for u in order), "step: the current quarter is served before the check of the old one")

# ------------------------------------------------------------------ العرض والمطابقة
conv = {"GLD": 0.09, "IAU": 0.018}
kg = lambda sh, f: sh * conv[f] * F.OZ_KG
hist = {"names": {"1": "ALPHA", "2": "BETA CAPITAL", "3": "GAMMA", "4": "DELTA"},
        "periods": {"2026-09-30": {"filers": {"1": "2026-10-01", "2": "2026-10-02", "3": "2026-11-12"},
                                   "hold": {"1": {"GLD": 100}, "2": {"IAU": 900}, "3": {"GLD": 50}}}}}
v = F.f13_early_view(st, Q, hist, conv, TODAY)
c = v["check"]
check(c["done"] and c["compared"] == 3 and c["equal"] == 1 and {x["c"]: x["why"] for x in c["diffs"]} == {"2": "shares_differ", "3": "not_in_index"} and c["ok"] is False,
      f"check: each institution compared with the quarterly file, and every difference carries its reason ({c['equal']}/{c['compared']})")


def gate(n_equal, big_differs):
    """40 مؤسسة: n_equal مطابقة، والباقي يختلف بسهم واحد، إلا الكبرى إن طُلب."""
    ids = [str(100 + i) for i in range(40)]
    jb = {**job(), "tracked": ids, "days": F.f13_window("2026-09-30", TODAY), "filed": {i: "2026-11-01" for i in ids},
          "hold": {i: {"GLD": 1000 + (0 if k < n_equal else 1)} for k, i in enumerate(ids)}}
    hs = {"names": {}, "periods": {"2026-09-30": {"filers": {i: "2026-11-01" for i in ids}, "hold": {i: {"GLD": 1000} for i in ids}}}}
    if big_differs:
        jb["hold"][ids[0]], hs["periods"]["2026-09-30"]["hold"][ids[0]] = {"GLD": 500_000}, {"GLD": 900_000}
    return F.f13_early_view({"jobs": {"2026-09-30": jb, "2026-12-31": job("2026-12-31")}}, Q, hs, conv, TODAY)["check"]


check(gate(38, False)["ok"] is True and gate(37, False)["ok"] is False, "gate: 38 of 40 institutions (95%) opens it, 37 does not")
check(gate(37, False)["why"] == {"not_in_index": 0, "not_in_bulk": 0, "shares_differ": 3}, "check: differences are counted by reason for all of them, not only the listed ones")
g = gate(40, True)
check(g["equal"] == 39 and g["ok"] is False, f"gate: 39 of 40 match but the largest differs, so the total is off by more than 2% and the gate stays shut ({g['early_kg']} vs {g['bulk_kg']})")
check(v["quarter"] == "2026-12-31" and v["filed"] == 0 and v["tracked"] == 4 and v["filed_share"] == 0 and v["movers"] == [] and v["latest_filed"] is None,
      "view: before anyone files, nobody is counted as a seller")
half = F.f13_early_step({}, Q, {"1", "2", "3", "4"}, TODAY, get, budget=3)
check(not F.f13_early_view(half, Q, hist, conv, TODAY)["check"]["done"], "check: not reported as done while days or filings are still waiting")
live = st["jobs"]["2026-12-31"]
F.f13_apply(live, "1", "2027-01-20", "13F-HR", filing("2026-12-31", [(*GLD, 9_999_999, 100, "SH", "")]))      # الأسهم نفسها بقيمة أعلى
F.f13_apply(live, "2", "2027-01-21", "13F-HR", filing("2026-12-31", [(*IAU, 1, 1_800, "SH", "")]))
v = F.f13_early_view(st, Q, hist, conv, D(2027, 1, 22))
check(v["movers"] == [] and v["prev_kg"] is None and v["now_kg"] is None and v["filed"] == 2,
      "gate shut: no holding figure of the current quarter is written at all, only who has filed")
b["hold"].update({"2": {"IAU": 900}, "3": {"GLD": 50}}); b["filed"]["3"] = "2026-11-12"                    # الربع المعاد بناؤه صار يطابق الملف المجمّع
v = F.f13_early_view(st, Q, hist, conv, D(2027, 1, 22))
check(v["check"]["ok"] is True and v["check"]["equal"] == 3, "gate open once the rebuilt quarter equals the quarterly file")
m = {r["c"]: r for r in v["movers"]}
check(m["1"]["a"] == m["1"]["b"] == round(kg(100, "GLD")), "price alone: the same shares at a higher reported value show no purchase")
check(v["filed"] == 2 and v["tracked"] == 4 and abs(v["filed_share"] - (kg(100, "GLD") + kg(900, "IAU")) / (kg(150, "GLD") + kg(900, "IAU"))) < 1e-4
      and v["latest_filed"] == "2027-01-21", f"coverage: 2 of 4 filed, weighted by what they held before ({v['filed_share']})")
check(v["now_kg"] - v["prev_kg"] == round(kg(1_800, "IAU")) - round(kg(900, "IAU")) and "3" not in m,
      "change: counted only for those who filed; the one who has not filed yet is not a seller")
F.f13_apply(live, "4", "2027-01-22", "13F-HR", filing("2026-12-31", [(*GLD, 1, 50_000, "SH", "")]))          # «4» لم تفصح في الربع السابق
v2 = F.f13_early_view(st, Q, hist, conv, D(2027, 1, 23))
check(v2["filed"] == 3 and v2["no_prev"] == 1 and v2["now_kg"] == v["now_kg"] and all(r["c"] != "4" for r in v2["movers"]),
      "change: a filer with no filing in the previous quarter is left out, its whole holding is not shown as a purchase")

# ------------------------------------------------------------------ تغطية البنوك المركزية
ms = [f"2026-{i:02d}-01" for i in range(1, 12)]
countries = {"AAA": [[d, 1000 + 10 * i] for i, d in enumerate(ms)],              # 1000 → 1100، نشاط 90 حتى أكتوبر، وأفصحت عن نوفمبر
             "BBB": [[d, 3000] for d in ms[:10]],                                # 3000 ثابتة، لم تفصح عن نوفمبر
             "CCC": [[d, 500 + 30 * i] for i, d in enumerate(ms[:9])],           # نشاط 240، آخرها سبتمبر
             "OLD": [["2025-01-01", 9000]]}                                      # خارج المرجع: لا إفصاح منذ أكثر من 6 أشهر
cov = {r["month"]: r for r in F.cb_coverage(countries, "2026-10-01")}
check(cov["2026-10-01"] == {"month": "2026-10-01", "countries": 2, "of": 3, "reserves": round(4090 / 4830, 4), "activity": round(90 / 330, 4)},
      f"central banks: three measures for the complete month ({cov['2026-10-01']})")
check(cov["2026-11-01"]["countries"] == 1 and cov["2026-11-01"]["reserves"] == round(1090 / 4830, 4) and cov["2026-11-01"]["activity"] == round(90 / 330, 4),
      f"central banks: one country of three is 23% of reserves and 27% of past activity ({cov['2026-11-01']})")

# ------------------------------------------------------------------ التعريف والتوصيل
class Resp:
    def __init__(self, code, body):
        self.status_code, self.content = code, body


real_get = F.requests.get
answers = {"missing": Resp(403, b'<?xml version="1.0"?><Error><Code>AccessDenied</Code><Message>Access Denied</Message></Error>'),
           "gone": Resp(404, b"<Error><Code>NoSuchKey</Code></Error>"), "ok": Resp(200, "caf\xe9".encode("latin-1")),
           "blocked": Resp(403, b"<html><body><h1>Your Request Originates from an Undeclared Automated Tool</h1></body></html>")}
sent = {}
F.requests.get = lambda url, headers=None, timeout=None: sent.update(headers or {}) or answers[url]
try:
    check(F.sec_text("missing") is None and F.sec_text("gone") is None and F.sec_text("ok") == "caf\xe9",
          "SEC: a file that does not exist (404, or the file store's 403) is 'not there', not a failure")
    check("Undeclared Automated Tool" in raises(lambda: F.sec_text("blocked")), "SEC: the site's own refusal is an error, never read as a missing day")
    os.environ.pop("SEC_CONTACT", None)
    F.sec_text("ok")
    check(sent.get("User-Agent") == F.sec_ua() == "GoldFlowsDashboard abduswaidan-glitch@users.noreply.github.com",
          "SEC: every request carries the platform's declared identity, with no personal address")
finally:
    F.requests.get = real_get
os.environ.pop("SEC_CONTACT", None)
src = open(os.path.join(ROOT, "fetch_gold.py"), encoding="utf-8").read()
body = src[src.index("def sec_text(url):"):src.index("def edgar_daily_13f")]
check(F.sec_ua() == "GoldFlowsDashboard abduswaidan-glitch@users.noreply.github.com" and "sec_ua()" in body and "impersonate" not in body,
      "SEC requests carry the platform's declared identity, with no personal address and no browser disguise")
digest = src[src.index("def ai_digest(d):"):src.index("\ndef ", src.index("def ai_digest(d):") + 10)]
check("f13_early" in F.SECTIONS and "f13_early" not in F.MAJOR and "f13_early" not in digest
      and "f13_early" not in open(os.path.join(ROOT, "ai_pipeline.py"), encoding="utf-8").read(),
      "wiring: a source of its own that neither triggers a paid AI report nor enters its inputs")
check(F.latest_of("f13_early", {"f13_early": v}) == "2027-01-21" and F.latest_of("f13_early", {"f13_early": {"latest_filed": None}}) is None,
      "latest: the newest filing date, nothing before the first filing")

print(f"\n{len(FAILS)} failure(s)")
sys.exit(1 if FAILS else 0)
