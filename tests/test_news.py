#!/usr/bin/env python3
"""أخبار الصحف والقنوات (RSS) بدل FinancialJuice، بلا شبكة:

    python tests/test_news.py

1) rss_items: تاريخ RFC 822 إلى UTC، ومصدر Google News من <source> ويُحذف من آخر العنوان، و«عاجل» يعلّم الخبر.
2) rss_read: فشل خلاصة لا يوقف غيرها، وفشلها كلها يعيد None فيبقى news.json السابق.
3) publish_news: يحفظ المصدر لكل خبر، ويعلّم العربي المؤثر في الذهب، ولا يرسل العربي إلى الترجمة.
"""
import os
import shutil
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
import fetch_gold as F  # noqa: E402

FAILS = []


def check(cond, msg):
    print(("ok   " if cond else "FAIL ") + msg)
    if not cond:
        FAILS.append(msg)


GN = b"""<?xml version="1.0"?><rss version="2.0"><channel>
<item><title>Gold hits record as Fed signals cut - Reuters</title><link>https://news.google.com/a</link>
<pubDate>Mon, 07 Dec 2026 18:30:00 GMT</pubDate><source url="https://www.reuters.com">Reuters</source></item>
<item><title>No date here</title><link>https://news.google.com/b</link></item>
</channel></rss>"""
AR = """<?xml version="1.0" encoding="utf-8"?><rss version="2.0"><channel>
<item><title>عاجل: الفيدرالي يبقي الفائدة دون تغيير</title><link>https://www.alarabiya.net/x</link>
<pubDate>Mon, 07 Dec 2026 21:05:00 +0200</pubDate></item>
<item><title>نتائج مباراة الأمس</title><link>https://www.alarabiya.net/y</link>
<pubDate>Mon, 07 Dec 2026 17:00:00 +0000</pubDate></item>
</channel></rss>""".encode()


class Resp:
    def __init__(self, c):
        self.content = c


def main():
    g = F.rss_items("Reuters/Bloomberg/WSJ/FT/AP", GN)
    check(len(g) == 1, f"item without a date is dropped ({len(g)})")
    check(g[0]["title"] == "Gold hits record as Fed signals cut" and g[0]["src"] == "Reuters",
          f"Google News source taken from <source> and cut from the title ({g[0]['title']!r}, {g[0]['src']!r})")
    check(g[0]["datePublished"] == "2026-12-07T18:30:00+00:00", f"GMT date in UTC ({g[0]['datePublished']})")
    a = F.rss_items("العربية", AR)
    check(a[0]["datePublished"] == "2026-12-07T19:05:00+00:00", f"+0200 date converted to UTC ({a[0]['datePublished']})")
    check(a[0]["breaking"] and not a[1]["breaking"] and a[0]["src"] == "العربية", "«عاجل» marks breaking; feed name is the source")
    check(a[0]["title"] == "الفيدرالي يبقي الفائدة دون تغيير", f"«عاجل:» cut from the title, shown as the tag only ({a[0]['title']!r})")

    real_get, feeds = F.browser_get, F.NEWS_FEEDS
    tmp = tempfile.mkdtemp()
    os.chdir(tmp)
    try:
        F.NEWS_FEEDS = (("bad", "https://bad"), ("Reuters/Bloomberg/WSJ/FT/AP", "https://gn"), ("العربية", "https://ar"))

        def fake_get(url, headers=None, allow_html=False):
            if url == "https://bad":
                raise RuntimeError("HTTP 403")
            return Resp(GN if url == "https://gn" else AR)
        F.browser_get = fake_get
        r = F.rss_read()
        check(r is not None and len(r["news"]) == 3, f"one failing feed does not stop the others ({r and len(r['news'])})")
        F.browser_get = lambda *a, **k: (_ for _ in ()).throw(RuntimeError("down"))
        check(F.rss_read() is None, "all feeds failing gives None (old news.json kept)")

        sent = {}
        F._translate = lambda todo, key: sent.update(todo) or {k: "ترجمة" for k in todo}
        os.environ["ANTHROPIC_API_KEY"] = "test"
        now = F.dt.datetime.now(F.dt.timezone.utc)
        fj = {"news": {}, "cal": {}, "deleted": set(), "source": "rss"}
        for x in F.rss_items("Reuters/Bloomberg/WSJ/FT/AP", GN) + F.rss_items("العربية", AR):
            fj["news"][x["newsId"]] = {**x, "datePublished": now.isoformat()}       # داخل نافذة 24 ساعة
        check(F.publish_news(fj) is True, "news.json written")
        out = F.load(F.NEWS_OUT, {})
        rows = {x["en"]: x for x in out["items"]}
        check(out["source"] == "rss", f"source recorded as rss ({out['source']})")
        check(rows["Gold hits record as Fed signals cut"].get("src") == "Reuters", "each item keeps its outlet")
        check(rows["الفيدرالي يبقي الفائدة دون تغيير"]["gold"] and not rows["نتائج مباراة الأمس"]["gold"],
              "Arabic gold/Fed headline flagged, sports headline not")
        check(list(sent.values()) == ["Gold hits record as Fed signals cut"],
              f"only English headlines go to translation ({list(sent.values())})")
    finally:
        F.browser_get, F.NEWS_FEEDS = real_get, feeds
        os.chdir(ROOT)
        shutil.rmtree(tmp, ignore_errors=True)
    print(f"\n{len(FAILS)} failure(s)")
    sys.exit(1 if FAILS else 0)


if __name__ == "__main__":
    main()
