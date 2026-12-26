"""احتياطي الصين من SAFE مباشرة (المرحلة 3أ من «الرصد المبكر»). بلا شبكة: صفحات اصطناعية ببنية صفحات SAFE.
    python tests/test_safe.py

ما يثبته:
1) قراءة الكمية بالأونصات من صف «万盎司» لا من صف القيمة بالدولار: نوفمبر 2026 = 78.94 مليون أونصة.
2) الفهرس ← صفحة السنة ← صفحة الجدول، والسنة السابقة تكمل السلسلة.
3) بنية غير متوقعة = فشل واضح، لا رقم خاطئ.
4) فحص البيانات: مدى معقول، وتعارض مع IMF في الشهر نفسه يُرفض.
5) موعد الفحص: كل 3 ساعات حتى يصل رقم الشهر السابق، ثم مرة يوميًا.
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


def table(year, oz, usd=True):
    """جدول ببنية SAFE: رأس الشهور، صف القيمة (دولار وSDR لكل شهر)، ثم صف الكمية مكررة مرتين لكل شهر."""
    head = "".join(f"<td colspan=2>{year}.{m:02d}</td>" for m in range(1, 13))
    val = "".join("<td>3695.82</td><td>2674.51</td>" if i < len(oz) else "<td>&nbsp;</td><td></td>" for i in range(12))
    qty = "".join(f"<td>{v}万盎司</td><td>{v}万盎司</td>" if v else "<td>&nbsp;</td><td></td>" for v in oz + [None] * (12 - len(oz)))
    return (f"<table><tr><td>官方储备资产 Official reserve assets</td></tr><tr><td>项目 Item</td>{head}</tr>"
            + (f"<tr><td>4. 黄金 Gold</td>{val}</tr>" if usd else "") + f"<tr><td>&nbsp;</td>{qty}</tr></table>")


OZ26 = [7419, 7422, 7438, 7464, 7496, 7544, 7608, 7673, 7747, 7830, 7894]
t = F.safe_gold_table(table(2026, OZ26))
check(t["2026-11-01"] == 78_940_000 and t["2026-10-01"] == 78_300_000 and len(t) == 11 and "2026-12-01" not in t,
      f"table: November 2026 is 78.94 million ounces, from the quantity row; an empty month is not a zero ({t.get('2026-11-01')})")
check(round(t["2026-11-01"] * F.OZ_KG / 1000, 1) == 2455.3, "table: 78.94 million ounces = 2,455.3 tonnes")

INDEX = ('<a href="/safe/2026/0205/27113.html" title="x">官方储备资产（2026年）</a><a href="/safe/2026/0228/27175.html">国际储备与外币流动性数据模板（2026年）</a>'
         '<a href="/safe/2025/0206/25745.html">官方储备资产（2025年）</a>')
PAGES = {F.SAFE_INDEX: INDEX,
         F.SAFE_HOST + "/safe/2026/0205/27113.html": '<a href="/safe/2026/0206/27116.html">HTML</a><a href="/safe/file/x.xlsx">xlsx</a>',
         F.SAFE_HOST + "/safe/2026/0206/27116.html": table(2026, OZ26),
         F.SAFE_HOST + "/safe/2025/0206/25745.html": table(2025, [7345, 7361, 7370, 7377, 7383, 7390, 7396, 7402, 7406, 7409, 7412, 7415])}
asked = []


class Resp:
    def __init__(self, text):
        self.content = text.encode("utf-8")


def fake_get(url, **k):
    asked.append(url)
    if url not in PAGES:
        raise RuntimeError("HTTP 404")
    return Resp(PAGES[url])


F.get, F.log = fake_get, lambda *a: None
real_date = dt.date


class D26(dt.date):
    @classmethod
    def today(cls):
        return real_date(2026, 12, 26)


F.dt.date = D26
try:
    out = F.fetch_safe()["china_safe"]
finally:
    F.dt.date = real_date
s = dict(out["series"])
check(len(out["series"]) == 23 and out["series"][0][0] == "2025-01-01" and out["series"][-1][0] == "2026-11-01"
      and s["2026-11-01"] == round(78_940_000 * F.OZ_KG) and out["source"].endswith("/27116.html"),
      f"fetch: index -> year page -> table page; last year completes the series ({len(out['series'])} months, {out['source']})")
check(F.SAFE_HOST + "/safe/2026/0228/27175.html" not in asked, "fetch: the liquidity template page is not mistaken for the reserve table")
check(F.latest_of("safe", {"china_safe": out}) == "2026-11-01", "latest month for the source clock")


def raises(fn):
    try:
        fn()
    except Exception as e:      # noqa: BLE001
        return str(e)
    return ""


check("gold quantity row" in raises(lambda: F.safe_gold_table(table(2026, OZ26).replace("万盎司", "oz"))), "table: no quantity row -> clear failure")
check("disagree" in raises(lambda: F.safe_gold_table(table(2026, OZ26).replace("<td>7894万盎司</td><td>7894万盎司</td>", "<td>7894万盎司</td><td>7984万盎司</td>"))),
      "table: the two columns of a month disagree -> failure, not a guess")
loose = table(2026, OZ26).replace("<td>7894万盎司</td><td>7894万盎司</td>", "<td><span>7,894</span>\n<span>万盎司</span></td><td>7894&nbsp;万盎司</td>")
check(F.safe_gold_table(loose).get("2026-11-01") == 78_940_000, "table: spaces, commas and split markup inside a cell do not drop the month")
check("unexpected" in raises(lambda: F.safe_gold_table(table(2026, OZ26).replace("<td>7894万盎司</td><td>7894万盎司</td>", "<td>约7894万盎司</td><td></td>"))),
      "table: a non-empty cell in an unknown form -> failure, the month is not dropped silently")


def fetch_on(day, pages):
    class D(real_date):
        @classmethod
        def today(cls):
            return day
    old, F.dt.date = dict(PAGES), D
    PAGES.update(pages)
    try:
        return F.fetch_safe()["china_safe"]["series"]
    finally:
        F.dt.date = real_date
        PAGES.clear()
        PAGES.update(old)


T26, DEC26 = F.SAFE_HOST + "/safe/2026/0206/27116.html", real_date(2026, 12, 26)
check("gold quantity row" in raises(lambda: fetch_on(DEC26, {T26: table(2026, OZ26).replace("万盎司", "oz")})),
      "fetch: a broken table on the newest year's page fails the source, last year's data alone is not passed off as current")
Y27 = {F.SAFE_INDEX: INDEX + '<a href="/safe/2027/0105/28001.html">官方储备资产（2027年）</a>',
       F.SAFE_HOST + "/safe/2027/0105/28001.html": table(2027, []),
       T26: table(2026, OZ26 + [7950])}
jan = fetch_on(real_date(2027, 1, 10), Y27)
check(len(jan) == 12 and jan[-1] == ["2026-12-01", round(79_500_000 * F.OZ_KG)],
      "fetch: in January a new year's page with no figure yet does not block December from last year's page")
check(raises(lambda: fetch_on(real_date(2027, 3, 10), Y27)) != "", "fetch: the same empty page in March is a failure")
PAGES[F.SAFE_INDEX] = "<html>maintenance</html>"
check("index" in raises(F.fetch_safe), "fetch: an index without the yearly pages -> clear failure")

# ------------------------------------------------------------------ فحص البيانات
imf = [[m, kg] for m, kg in out["series"] if m <= "2026-10-01"]
check(F.check_data("safe", {"china_safe": out, "countries": {"CHN": imf}}) == [], "data check: SAFE equals IMF in the months both have")
bad = [[m, kg * 1.01 if m == "2026-10-01" else kg] for m, kg in imf]
check(any("differs from IMF" in x for x in F.check_data("safe", {"china_safe": out, "countries": {"CHN": bad}})),
      "data check: a 1% gap with IMF in the same month is rejected")
tons = {"series": [[m, kg / 1000] for m, kg in out["series"]]}
check(F.check_data("safe", {"china_safe": tons}), "data check: a wrong unit (tonnes instead of kilograms) is rejected")

# ------------------------------------------------------------------ موعد الفحص
now = dt.datetime(2026, 12, 8, 9, tzinfo=dt.timezone.utc)
ago = lambda h: (now - dt.timedelta(hours=h)).isoformat()
have_oct = {"china_safe": {"series": [["2026-10-01", 1]]}}
check(F.is_due("safe", {"checked": ago(3)}, have_oct, now=now) and not F.is_due("safe", {"checked": ago(2)}, have_oct, now=now),
      "schedule: every 3 hours while last month's figure is still missing")
check(not F.is_due("safe", {"checked": ago(12)}, {"china_safe": out}, now=now) and F.is_due("safe", {"checked": ago(24)}, {"china_safe": out}, now=now),
      "schedule: once a day after it arrives")
check("safe" in F.SECTIONS and "safe" in F.CLOCK and "safe" not in F.MAJOR, "wiring: a source with a clock row; it does not trigger a paid AI report")

print(f"\n{len(FAILS)} failure(s)")
sys.exit(1 if FAILS else 0)
