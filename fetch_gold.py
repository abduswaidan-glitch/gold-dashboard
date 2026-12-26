#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
fetch_gold.py
يجلب بيانات الذهب من المصادر الرسمية ويكتبها في data.json.
يعمل تلقائيًا عبر GitHub Actions، ولا يحتاج إلى أي تعديل.

المصادر:
  IMF IRFCL   حيازات الذهب الرسمية لكل دولة (شهري)
  CFTC COT    مراكز Swap Dealers و Producer/Merchant في عقود COMEX Gold (أسبوعي)
  CME         مخزون مستودعات COMEX: Registered و Eligible (يومي)
  SPDR GLD    الذهب داخل صندوق GLD (يومي)

كل الكميات تُحفظ بالكيلوغرام. إذا فشل مصدر، تبقى آخر بياناته الناجحة كما هي.
"""
import bisect
import csv
import hashlib
import html
import datetime as dt
import email.utils
import io
import json
import math
import os
import re
import statistics
import traceback
import xml.etree.ElementTree as ET
from zoneinfo import ZoneInfo

import requests

OZ_KG = 0.0311034768           # troy ounce -> kg
CONTRACT_OZ = 100              # COMEX GC = 100 oz
MAX_COUNTRY_KG = 9_000_000     # سقف منطقي: أكبر حائز (الولايات المتحدة) ~8,133 طن
START_MONTH = "2022-01"
START_DAY = "2022-01-01"
START_DAY_PRICES = "2008-01-01"

OUT = "data.json"
STATUS_OUT = "status.json"              # يتغير كل ساعة: حالة الفحص فقط
PRICES_OUT = "prices.json"              # سعر الذهب: كل ساعة
COMEX_HIST = os.path.join("data", "comex_history.json")
DELIV_HIST = os.path.join("data", "deliveries_history.json")
F13_HIST = os.path.join("data", "f13_history.json")
GLD_OZPS = os.path.join("data", "gld_ozps.json")
ETF_HIST = os.path.join("data", "etf_history.json")
SGE_HIST = os.path.join("data", "sge_history.json")
GLD_LBMA = os.path.join("data", "gld_lbma_pm.json")
WEEKLY_BRIEF = os.path.join("data", "weekly_brief.json")   # خلاصة نشرة خبراء أسبوعية بصياغتنا، تكتبها Routine كل اثنين
GLD_CLOSE = os.path.join("data", "gld_close.json")       # إغلاق سهم GLD اليومي، لتحويل مستويات GEX إلى GC
STATE = os.path.join("data", "state.json")
RELEASES = os.path.join("data", "releases.json")
WGC_HIST = os.path.join("data", "wgc_etf.json")
GEX_HIST = os.path.join("data", "gex_history.json")
F13_TYPES = os.path.join("data", "f13_types.json")
OUTLOOK_LOG = os.path.join("data", "outlook_log.json")

# منذ 4 نوفمبر 2026 (IRFCL الإصدار 12) لا يُعرف المعرّف وحده («No such dataflow»)، فيلزم اسم الوكالة IMF.STA
IMF_URL = "https://api.imf.org/external/sdmx/2.1/data/IMF.STA,IRFCL/.IRFCLDT1_IRFCL56V_FTO..M"
IMF_SECTOR_PREF = {"S1XS1311": 0, "S1X": 1, "S1311": 2}   # السلطة النقدية والحكومة معًا أولًا، كي لا يُخلط قطاعان
# «الآجلة وحدها» لا غير (المرحلة 0، 26 ديسمبر 2026): كان فشلها يبدّل السلسلة كلها إلى Futures + Options بلا تنبيه
COT_URLS = ["https://publicreporting.cftc.gov/resource/72hh-3qpy.json"]   # Disaggregated, Futures only
GOLD_CODE = "088691"
LEGACY_URLS = [
    "https://publicreporting.cftc.gov/resource/6dca-aqww.json",   # Legacy, Futures only
    "https://publicreporting.cftc.gov/resource/jun7-fc8e.json",   # Legacy, Futures + Options: لسلسلة oi_fo المنفصلة وحدها
]
# 21 ديسمبر 2026 (بطلب Abdu): تمركز المضاربين في عقود مؤشر الدولار، للعرض فقط في تبويب «العوائد والدولار». ليس داخل أي
# إشارة أو تقدير أو تقرير ذكي حتى يثبت اختبار المختبر أن له قيمة للذهب. CFTC غيّرت اسم السوق في فبراير 2022
# («U.S. DOLLAR INDEX» ثم «USD INDEX»)، فالجلب برمز العقد لا بالاسم كي لا ينقطع التاريخ.
USD_CODE = "098662"
TFF_URLS = ["https://publicreporting.cftc.gov/resource/gpe5-46if.json"]   # Traders in Financial Futures, Futures only
CME_URL = "https://www.cmegroup.com/delivery_reports/Gold_Stocks.xls"
CME_ISSUES_URL = "https://www.cmegroup.com/delivery_reports/MetalsIssuesAndStopsReport.pdf"
CME_ISSUES_MTD_URL = "https://www.cmegroup.com/delivery_reports/MetalsIssuesAndStopsMTDReport.pdf"
GLD_PAGE = "https://www.spdrgoldshares.com/usa/historical-data/"
GLD_PAGES = [GLD_PAGE, "https://www.spdrgoldshares.com/usa/"]
GLD_CANDIDATES = [
    "https://api.spdrgoldshares.com/api/v1/historical-archive?product=gld&exchange=NYSE&lang=en",
    "https://www.spdrgoldshares.com/assets/dynamic/GLD/GLD_US_archive_EN.xlsx",
    "https://www.spdrgoldshares.com/assets/dynamic/GLD/GLD_US_archive_EN.csv",
]

HEADERS = {
    "User-Agent": ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                   "(KHTML, like Gecko) Chrome/124.0 Safari/537.36"),
    "Accept-Language": "en-US,en;q=0.9",
}
TIMEOUT = 90


# ---------------------------------------------------------------- helpers
# سجل Actions عام (الدليل 1.4، F27): السطر يحمل الحالة والعدد والتاريخ فقط، لا سعرًا ولا GEX ولا منطقة ولا أطنانًا ولا كلفة.
# _quiet شبكة أمان: يستبدل # بكل رقم عشري أو بعلامة $ أو بفواصل آلاف أو بوحدة (M/B/K/t/oz/%/bp) وكل عدد من 3 خانات فأكثر،
# ويُبقي التواريخ والأوقات و«HTTP ###». فالعدّ حتى 99 يظهر، وما فوقه يظهر #.
_LOG_KEEP = re.compile(r"\d{4}-\d{2}-\d{2}(?:[T ]\d{2}:\d{2}(?::\d{2})?(?:\.\d+)?)?(?:Z|[+-]\d{2}:?\d{2})?"
                       r"|\b\d{4}-\d{2}\b|\b\d{2}:\d{2}(?::\d{2})?\b|\bHTTP \d{3}\b")
_LOG_NUM = re.compile(r"\$\s*[-+]?\d[\d,]*(?:\.\d+)?|[-+]?\d[\d,]*\.\d+|\d{1,3}(?:,\d{3})+"
                      r"|(?<![\w.])[-+]?\d+(?=\s*(?:M|B|K|t|oz|%|bp)(?!\w))|(?<![\w.])[-+]?\d{3,}(?!\w)")


def _quiet(text):
    out, i = [], 0
    for m in _LOG_KEEP.finditer(text):
        out += [_LOG_NUM.sub("#", text[i:m.start()]), m.group(0)]
        i = m.end()
    return "".join(out + [_LOG_NUM.sub("#", text[i:])])


def _err(e):
    """نوع الاستثناء ورمز HTTP فقط: نصه قد يحمل أرقام بيانات أو نصًا من المصدر. التفصيل الكامل يبقى في status.json (gold-data)."""
    tag = getattr(e, "tag", None)
    if callable(tag):
        return f"{type(e).__name__} HTTP {tag()}"
    code = getattr(getattr(e, "response", None), "status_code", None)
    return type(e).__name__ + (f" HTTP {code}" if code else "")


def log(*a):
    print("[gold]", _quiet(" ".join(_err(x) if isinstance(x, BaseException) else str(x) for x in a)), flush=True)


def load(path, default):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return default


def save(path, obj):
    folder = os.path.dirname(path)
    if folder:
        os.makedirs(folder, exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, separators=(",", ":"))


def get(url, **kw):
    h = dict(HEADERS)
    h.update(kw.pop("headers", {}))
    r = requests.get(url, headers=h, timeout=TIMEOUT, **kw)
    r.raise_for_status()
    return r


def ensure(module, package=None):
    """يستورد مكتبة، ويثبّتها تلقائيًا إن لم تكن موجودة."""
    import importlib
    try:
        return importlib.import_module(module)
    except ImportError:
        import subprocess
        import sys
        subprocess.run([sys.executable, "-m", "pip", "install", "-q", package or module], check=False)
        return importlib.import_module(module)


def browser_get(url, headers=None, allow_html=False):
    """جلب يحاكي متصفح Chrome (بصمة TLS) لتجاوز حجب Akamai/Cloudflare لخوادم GitHub."""
    errors = []
    try:
        creq = ensure("curl_cffi.requests", "curl_cffi")
        for imp in ("chrome", "safari", "edge"):
            try:
                r = creq.get(url, impersonate=imp, headers=headers or {}, timeout=TIMEOUT)
                if r.status_code == 200 and (allow_html or not looks_like_html(r.content)):
                    return r
                errors.append(f"{imp}: HTTP {r.status_code} {page_hint(r.content)}")
            except Exception as e:
                errors.append(f"{imp}: {e}")
    except Exception as e:
        errors.append(f"curl_cffi: {e}")
    try:
        r = requests.get(url, headers={**HEADERS, **(headers or {})}, timeout=TIMEOUT)
        if r.status_code == 200 and (allow_html or not looks_like_html(r.content)):
            return r
        errors.append(f"requests: HTTP {r.status_code} {page_hint(r.content)}")
    except Exception as e:
        errors.append(f"requests: {e}")
    raise RuntimeError(" | ".join(errors)[:280])


def looks_like_html(content):
    head = content[:400].lstrip().lower()
    return head.startswith(b"<!doctype html") or head.startswith(b"<html") or b"<head" in head


def page_hint(content):
    m = re.search(rb"<title>(.*?)</title>", content[:3000], re.I | re.S)
    return ("[" + m.group(1).decode("utf-8", "replace").strip()[:60] + "]") if m else ""


def num(x):
    if x is None:
        return None
    if isinstance(x, (int, float)):
        return float(x)
    s = str(x).strip().replace(",", "")
    if not s:
        return None
    try:
        return float(s)
    except ValueError:
        return None


def period_to_date(p):
    """'2026-M08' / '2026-08' -> '2026-08-01'"""
    p = str(p or "").strip()
    m = re.match(r"^(\d{4})-M?(\d{1,2})$", p)
    if m:
        return dt.date(int(m.group(1)), int(m.group(2)), 1).isoformat()
    m = re.match(r"^(\d{4})-(\d{2})-(\d{2})", p)
    if m:
        return p[:10]
    return None


def parse_day(s):
    s = str(s or "").strip()
    for fmt in ("%d-%b-%Y", "%d-%b-%y", "%m/%d/%Y", "%Y-%m-%d", "%d %b %Y", "%d/%m/%Y"):
        try:
            return dt.datetime.strptime(s, fmt).date().isoformat()
        except ValueError:
            pass
    return None


def value_at(series, date):
    """آخر قيمة بتاريخ <= date في سلسلة مرتبة [[date, v], ...]"""
    dates = [d for d, _ in series]
    i = bisect.bisect_right(dates, date) - 1
    return series[i][1] if i >= 0 else None


def upsert(series, date, value):
    for row in series:
        if row[0] == date:
            row[1] = value
            break
    else:
        series.append([date, value])
    series.sort(key=lambda r: r[0])


# ---------------------------------------------------------------- IMF
def _tag(el):
    return el.tag.split("}")[-1]


def imf_rows(text):
    """يقرأ ردّ SDMX بصيغة CSV أو XML ويعيد (country, period, value)."""
    t = text.lstrip("\ufeff").lstrip()
    rows = []
    if t.startswith("<"):
        root = ET.fromstring(t.encode("utf-8"))
        for s in root.iter():
            if _tag(s) != "Series":
                continue
            key = dict(s.attrib)
            for v in s.iter():                      # generic SDMX: SeriesKey/Value
                if _tag(v) == "Value" and v.get("id") and v.get("id") not in key:
                    key[v.get("id")] = v.get("value")
            area = key.get("COUNTRY") or key.get("REF_AREA")
            for o in s:
                if _tag(o) != "Obs":
                    continue
                per, val = o.get("TIME_PERIOD"), o.get("OBS_VALUE")
                if per is None or val is None:
                    for c in o:
                        if _tag(c) == "ObsDimension":
                            per = c.get("value")
                        elif _tag(c) == "ObsValue":
                            val = c.get("value")
                rows.append((area, per, val, key.get("SECTOR")))
    else:
        for r in csv.DictReader(io.StringIO(t)):
            area = r.get("COUNTRY") or r.get("REF_AREA")
            rows.append((area, r.get("TIME_PERIOD"), r.get("OBS_VALUE"), r.get("SECTOR")))
    return rows


def fetch_imf():
    rows, errors = [], []
    for accept in ("application/vnd.sdmx.data+csv;version=1.0.0",
                   "application/vnd.sdmx.structurespecificdata+xml;version=2.1",
                   "application/xml"):
        try:
            r = get(IMF_URL, params={"startPeriod": START_MONTH}, headers={"Accept": accept})
            rows = imf_rows(r.text)
            if rows:
                break
            errors.append(f"{accept}: empty")
        except Exception as e:
            errors.append(f"{accept}: {e}")
            log("IMF", accept, e)
    if not rows:
        raise RuntimeError("IMF: no data — " + (errors[-1] if errors else "")[:200])

    raw, rejected, rank = {}, [], {}
    for area, per, val, sector in rows:
        if not area or not re.fullmatch(r"[A-Z]{3}", str(area)):
            continue
        d, v = period_to_date(per), num(val)
        if not d or v is None or v < 0 or d < START_MONTH:
            continue
        kg = v * OZ_KG
        if kg > MAX_COUNTRY_KG:                      # خطأ وحدات في بيانات الدولة
            rejected.append(f"{area}:{d}")
            continue
        pr = IMF_SECTOR_PREF.get(sector, 3)          # دولة تنشر أكثر من قطاع: نأخذ الأشمل لا آخر ما ورد
        if pr > rank.get((area, d), 9):
            continue
        rank[(area, d)] = pr
        raw.setdefault(area, {})[d] = kg

    countries = {}
    for area, s in raw.items():
        med = statistics.median(s.values())
        clean = {}
        for d, kg in s.items():
            # قفزة 20 ضعفًا عن الوسيط = خطأ مقياس وليس شراءً حقيقيًا
            if med > 1000 and (kg > med * 20 or kg < med / 20):
                rejected.append(f"{area}:{d}")
                continue
            clean[d] = round(kg)
        if clean:
            countries[area] = sorted([d, v] for d, v in clean.items())

    if not countries:
        raise RuntimeError("IMF: parsed 0 countries")
    if rejected:
        log(f"IMF rejected {len(rejected)} implausible values")

    # الإجمالي العالمي: نستعمل الدول المتوفرة منذ بداية النافذة لتجنّب قفزات مصطنعة
    months = sorted({d for s in countries.values() for d, _ in s})
    first = months[0]
    first_plus = (dt.date.fromisoformat(first) + dt.timedelta(days=95)).isoformat()
    core = {c: s for c, s in countries.items() if s[0][0] <= first_plus}
    count = {m: 0 for m in months}
    for s in core.values():
        for d, _ in s:
            count[d] += 1
    maxc = max(count.values())
    complete = [m for m in months if count[m] >= 0.8 * maxc]
    last = complete[-1]
    total = []
    for m in months:
        if m > last:
            break
        total.append([m, round(sum(value_at(s, m) or 0 for s in core.values()))])

    log(f"IMF ok: {len(countries)} countries, total as of {last}")
    return {
        "countries": countries,
        "central_banks": {
            "series": total,
            "as_of": last,
            "reporting": count[last],
            "in_total": len(core),
        },
    }


def cb_coverage(countries, as_of, months=24):
    """كم يغطي ما وصل من بيانات البنوك المركزية، لآخر شهر مكتمل ولكل شهر بعده، بثلاثة قياسات (المرحلة 3ب من «الرصد المبكر»):
    عدد الدول، ونسبة ما تحوزه من الاحتياطي، ونسبة نشاطها التاريخي (مجموع تغيّراتها الشهرية المطلقة في آخر `months` شهرًا).
    المرجع: الدول التي أفصحت في أي من الأشهر الستة المنتهية بآخر شهر مكتمل. قياس وصفي للتغطية لا تقدير للشهر."""
    floor = add_months(dt.date.fromisoformat(as_of), -5).isoformat()
    upto = {c: [r for r in s if r[0] <= as_of] for c, s in countries.items()}
    uni = [c for c, s in upto.items() if s and s[-1][0] >= floor]
    held = {c: upto[c][-1][1] for c in uni}
    act = {c: sum(abs(b[1] - a[1]) for a, b in zip(upto[c][-(months + 1):], upto[c][-(months + 1):][1:])) for c in uni}
    th, ta = sum(held.values()), sum(act.values())
    out = []
    for m in sorted({r[0] for s in countries.values() for r in s if r[0] >= as_of}):
        rep = [c for c in uni if any(r[0] == m for r in countries[c])]
        out.append({"month": m, "countries": len(rep), "of": len(uni), "reserves": round(sum(held[c] for c in rep) / th, 4) if th else None,
                    "activity": round(sum(act[c] for c in rep) / ta, 4) if ta else None})
    return out


# ---------------------------------------------------------------- احتياطي الصين من SAFE مباشرة (المرحلة 3أ من «الرصد المبكر»)
# هيئة النقد الأجنبي الصينية تنشر «官方储备资产» نحو 7 من كل شهر، قبل أن يصل الرقم عبر IMF بنحو 50 يومًا. رقم رسمي لا تقدير.
# الفهرس يسرد صفحة لكل سنة، وفيها رابط الجدول. نقرأ صف الكمية (万盎司 = عشرة آلاف أونصة) لا صف القيمة بالدولار.
SAFE_INDEX = "https://www.safe.gov.cn/safe/whcb/index.html"
SAFE_HOST = "https://www.safe.gov.cn"


def safe_gold_table(html_text):
    """{شهر: أونصات} من جدول الاحتياطيات الرسمية. رؤوس الأعمدة 2026.01 …، وصف الكمية خلاياه «7894万盎司» مكررة مرتين
    (عمود الدولار وعمود SDR)، فالعدد الواحد يُقرأ مرة لكل شهر."""
    cell = lambda c: re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", "", c))).strip()
    rows = [[cell(c) for c in re.findall(r"<t[dh][^>]*>(.*?)</t[dh]>", r, flags=re.S)]
            for r in re.findall(r"<tr[^>]*>(.*?)</tr>", html_text, flags=re.S)]
    months = next(([m.replace(".", "-") for m in r if re.fullmatch(r"20\d\d\.\d\d", m)] for r in rows
                   if sum(bool(re.fullmatch(r"20\d\d\.\d\d", m)) for m in r) >= 6), None)
    oz_row = next((r for r in rows if any("万盎司" in c for c in r)), None)
    if not months or not oz_row:
        raise RuntimeError("SAFE: the reserve table or its gold quantity row was not found")
    vals = [re.sub(r"[\s,，]+", "", c) for c in oz_row[1:]]   # الخلية الأولى عنوان الصف
    odd = [c for c in vals if c and not re.fullmatch(r"\d+万盎司", c)]
    if odd:                                                 # خلية غير فارغة بصيغة غير متوقعة: فشل، لا شهر يسقط بصمت
        raise RuntimeError(f"SAFE: unexpected gold quantity cell {odd[0][:30]!r}")
    out = {}
    for i, m in enumerate(months):
        pair = vals[2 * i:2 * i + 2]
        nums = {int(c[:-3]) for c in pair if c}
        if len(nums) > 1:
            raise RuntimeError(f"SAFE: the two columns of {m} disagree {sorted(nums)}")
        if nums:
            out[m + "-01"] = nums.pop() * 10_000
    if not out:
        raise RuntimeError("SAFE: no monthly gold quantity parsed")
    return out


def fetch_safe():
    idx = get(SAFE_INDEX).content.decode("utf-8", "replace")
    year = dt.date.today().year
    pages = {int(y): u for u, y in re.findall(r'href="(/safe/20\d\d/\d{4}/\d+\.html)"[^>]*>\s*官方储备资产（(20\d\d)年）', idx)}
    if not pages:
        raise RuntimeError("SAFE: the yearly reserve pages were not found in the index")
    oz, src = {}, None
    for y in (year - 1, year):                              # السنة السابقة تكمل ديسمبر ويناير
        if y not in pages:
            continue
        page = get(SAFE_HOST + pages[y]).content.decode("utf-8", "replace")
        link = next((u for u in re.findall(r'href="(/safe/20\d\d/\d{4}/\d+\.html)"', page) if u != pages[y]), None)
        if "万盎司" not in page and link:                    # صفحة السنة تحيل إلى صفحة الجدول
            page, src = get(SAFE_HOST + link).content.decode("utf-8", "replace"), SAFE_HOST + link
        else:
            src = SAFE_HOST + pages[y]
        try:
            oz.update(safe_gold_table(page))
        except RuntimeError as e:
            # صفحة أحدث سنة تفشل المصدر، إلا صفحة السنة الجديدة في يناير وفبراير قبل أول رقم فيها والسنة السابقة مقروءة
            if y == max(pages) and not (oz and y == year and dt.date.today().month <= 2):
                raise
            log("SAFE", y, _err(e))
    if not oz:
        raise RuntimeError("SAFE: no table for this year or the last")
    series = [[m, round(v * OZ_KG)] for m, v in sorted(oz.items())]
    log(f"SAFE ok: {len(series)} months, latest {series[-1][0][:7]}")
    return {"china_safe": {"series": series, "oz": sorted(oz.items()), "source": src}}


# ---------------------------------------------------------------- CFTC COT
# جدول النشر الرسمي (20 ديسمبر 2026، بطلب Abdu): من 16 ديسمبر 2026 يصدر COT مرتين أسبوعيًا الساعة 15:30 بتوقيت نيويورك.
# إصدار الأربعاء بمراكز الإثنين السابق، وإصدار الجمعة بمراكز الأربعاء السابق. العطل الرسمية تؤخر الإصدار، والجدول يذكرها
# (النجمة في صفحة CFTC = «تأخر بسبب عطلة رسمية»). قبل 16 ديسمبر: مراكز الثلاثاء تصدر الجمعة. الجدول «مبدئي» عند CFTC:
# حين ينتهي أو يتغير يُنسخ من الصفحة كما هو.
COT_SCHEDULE_URL = "https://www.cftc.gov/MarketReports/CommitmentsofTraders/ReleaseSchedule/index.htm"
COT_TWICE_WEEKLY_FROM = "2026-12-16"
COT_RELEASE_ET = (15, 30)
COT_DELAYED = {"2027-01-04", "2027-06-21", "2027-11-15", "2027-11-29", "2027-12-27"}
COT_RELEASES = tuple(f"{y}-{m:02d}-{d:02d}" for y, m, days in (
    (2026, 12, (4, 11, 16, 18, 23, 30)),
    (2027, 1, (4, 6, 8, 13, 15, 20, 22, 27, 29)), (2027, 2, (3, 5, 10, 12, 17, 19, 24, 26)),
    (2027, 3, (3, 5, 10, 12, 17, 19, 24, 26, 31)), (2027, 4, (2, 7, 9, 14, 16, 21, 23, 28, 30)),
    (2027, 5, (5, 7, 12, 14, 19, 21, 26, 28)), (2027, 6, (2, 4, 9, 11, 16, 21, 23, 25, 30)),
    (2027, 7, (2, 7, 9, 14, 16, 21, 23, 28, 30)), (2027, 8, (4, 6, 11, 13, 18, 20, 25, 27)),
    (2027, 9, (1, 3, 8, 10, 15, 17, 22, 24, 29)), (2027, 10, (1, 6, 8, 13, 15, 20, 22, 27, 29)),
    (2027, 11, (3, 5, 10, 15, 17, 19, 24, 29)), (2027, 12, (1, 3, 8, 10, 15, 17, 22, 27, 29))) for d in days)
COT_HISTORY_YEARS = 14                      # عمق السجل بالزمن لا بعدد الصفوف: الإصداران أسبوعيًا يضاعفان الصفوف


def cot_release_utc(day):
    """لحظة إصدار COT في يوم الإصدار: 15:30 بتوقيت نيويورك (مع التوقيت الصيفي)، بتوقيت UTC."""
    return dt.datetime.combine(dt.date.fromisoformat(day), dt.time(*COT_RELEASE_ET), NEW_YORK).astimezone(dt.timezone.utc)


def cot_positions_of(release):
    """تاريخ المراكز الذي يغطيه إصدار في الجدول. قبل 16 ديسمبر 2026: ثلاثاء الأسبوع نفسه. بعده: إصدار الأربعاء = الإثنين
    السابق، وإصدار الجمعة أو إصدار مؤجَّل بعطلة (الإثنين بنجمة) = الأربعاء السابق."""
    r = dt.date.fromisoformat(release)
    if release < COT_TWICE_WEEKLY_FROM:
        return (r - dt.timedelta(days=3)).isoformat()
    if r.weekday() == 2 and release not in COT_DELAYED:
        return (r - dt.timedelta(days=2)).isoformat()
    back = (r.weekday() - 2) % 7 or 7
    return (r - dt.timedelta(days=back)).isoformat()


COT_RELEASE_OF = {cot_positions_of(r): r for r in COT_RELEASES}
# إصدارات خالف موعدها قاعدة «الثلاثاء + 3 أيام» بأكثر من عطلة (المرحلة 6 من «الرصد المبكر»، قاعدة وقت التوفر ق8):
# تاريخ المراكز -> تاريخ النشر كما أعلنته CFTC في صفحة COT Historical Special Announcements (قُرئت 26 ديسمبر 2026).
# 13 موعدًا لتوقف الحكومة في 2025 (جدول إشعار 9 ديسمبر 2025؛ ما بعد 9 ديسمبر فيه «مواعيد مقصودة»)، و7 لحادثة ION في
# 2023 (إشعارات 24 فبراير إلى 21 مارس 2023، كل منها يسمّي التقرير الذي صدر يومها).
COT_RELEASE_EXCEPTIONS = {
    "2025-09-30": "2025-11-19", "2025-10-07": "2025-11-21", "2025-10-14": "2025-11-25", "2025-10-21": "2025-12-02",
    "2025-10-28": "2025-12-05", "2025-11-04": "2025-12-09", "2025-11-10": "2025-12-10", "2025-11-18": "2025-12-12",
    "2025-11-25": "2025-12-15", "2025-12-02": "2025-12-17", "2025-12-09": "2025-12-19", "2025-12-16": "2025-12-23",
    "2025-12-23": "2025-12-29",
    "2023-01-31": "2023-02-24", "2023-02-07": "2023-03-03", "2023-02-14": "2023-03-08", "2023-02-21": "2023-03-10",
    "2023-02-28": "2023-03-14", "2023-03-07": "2023-03-16", "2023-03-14": "2023-03-21",
}
# توقف 2018–2019: CFTC أعلنت قاعدة (تقرير كل ثلاثاء وجمعة من 1 فبراير 2019 حتى اللحاق) لا موعدًا لكل تقرير. لا يُخترع موعد:
# مراكز هذه الفترة (أول وآخر تاريخ) لا تدخل اختبار gate_test.py. اختبار مؤشر COT في الصفحة (index.html) أقدم من هذا
# الجدول ولا يعرفه، ويسعّر الدخول عند تاريخ المراكز نفسه.
COT_RELEASE_UNKNOWN = ("2018-12-24", "2019-02-26")


def cot_release_of(positions, labels=None):
    """(تاريخ الإصدار، الأساس) لتاريخ مراكز. أولًا ما سُجّل لحظة وصولها (labels = data["cot_releases"]: في الموعد، أو
    متأخرًا، أو مبكرًا، أو خارج الجدول). ثم schedule = من جدول CFTC، وcftc_notice = من COT_RELEASE_EXCEPTIONS (توقف 2025
    وحادثة 2023)، وrule = تقدير بالقاعدة لما قبل الجدول (الثلاثاء + 3 أيام) أو لإصدار لم يُسجَّل (الإثنين أو الأربعاء + يومان)."""
    lab = (labels or {}).get(positions) or {}
    if lab.get("utc"):
        return dt.datetime.fromisoformat(lab["utc"]).astimezone(NEW_YORK).date().isoformat(), lab.get("basis", "schedule")
    if positions in COT_RELEASE_OF:
        return COT_RELEASE_OF[positions], "schedule"
    if positions in COT_RELEASE_EXCEPTIONS:
        return COT_RELEASE_EXCEPTIONS[positions], "cftc_notice"
    p = dt.date.fromisoformat(positions)
    return (p + dt.timedelta(days=3 if p.weekday() == 1 else 2)).isoformat(), "rule"


def cot_last_release(now):
    """آخر إصدار في الجدول حلّت لحظته، أو None."""
    past = [r for r in COT_RELEASES if cot_release_utc(r) <= now]
    return past[-1] if past else None


def cot_next_release(now):
    """أول إصدار في الجدول لم تحل لحظته بعد، أو None إن انتهى الجدول."""
    return next((r for r in COT_RELEASES if cot_release_utc(r) > now), None)


def cot_due(last_positions, now, checked=None, labels=None):
    """هل نفحص CFTC الآن؟ نعم إن حلّ موعد إصدار في الجدول ولم نحفظ مراكزه: في كل تحديث خلال 48 ساعة من الموعد، ثم كل 3
    ساعات (عطلة أو تأخير غير معلن). لا فحص بين إصدارين. بعد نهاية الجدول: القاعدة (يومان بعد آخر إصدار) مع تحذير."""
    if not last_positions:
        return True
    have = cot_release_of(last_positions, labels)[0]
    due = cot_last_release(now)
    if due is None or (cot_next_release(now) is None and now > cot_release_utc(COT_RELEASES[-1]) + dt.timedelta(days=7)):
        log(f"COT schedule: no listed release for now; using the rule. Copy the new schedule from {COT_SCHEDULE_URL}")
        due = (dt.date.fromisoformat(have) + dt.timedelta(days=2)).isoformat()
        if cot_release_utc(due) > now:
            return False
    elif have >= due:
        return False
    late_h = (now - cot_release_utc(due)).total_seconds() / 3600
    return late_h < 48 or hours_since(checked, now) >= 2.8


COT_PROBE_URL = "https://publicreporting.cftc.gov/resource/72hh-3qpy.json"        # Disaggregated، Futures only
COT_META_URL = "https://publicreporting.cftc.gov/api/views/72hh-3qpy.json"         # فيه rowsUpdatedAt: لحظة تحديث CFTC للبيانات
_COT_PROBE = {}


def cot_probe(now):
    """مراقبة خفيفة (20 ديسمبر 2026، بطلب Abdu: ما تنشره CFTC خارج جدولها يجب أن يظهر): أحدث تاريخ مراكز لعقد الذهب في CFTC
    بطلب واحد صغير (نحو 40 بايت). تُطلب مرة لكل تشغيل وتخدم cot وcot_legacy معًا."""
    if _COT_PROBE.get("t") and abs((now - _COT_PROBE["t"]).total_seconds()) < 300:
        if "error" in _COT_PROBE:
            raise RuntimeError(_COT_PROBE["error"])
        return _COT_PROBE.get("latest")
    _COT_PROBE.clear()
    _COT_PROBE["t"] = now
    try:
        rows = get(COT_PROBE_URL, params={"$select": "max(report_date_as_yyyy_mm_dd) as latest",
                                          "$where": f"cftc_contract_market_code='{GOLD_CODE}'"},
                   headers={"Accept": "application/json"}).json()
        latest = str((rows or [{}])[0].get("latest") or "")[:10] or None
    except Exception as e:
        _COT_PROBE["error"] = _err(e)
        raise
    _COT_PROBE["latest"] = latest
    return latest


def cot_is_due(last_positions, now, checked=None, labels=None):
    """هل نجلب COT الآن؟ كل تشغيل نسأل CFTC عن أحدث تاريخ مراكز: إن كان أحدث مما عندنا نجلبه فورًا، داخل الجدول أو خارجه.
    وإن تعذّر السؤال نرجع إلى جدول CFTC الرسمي وحده (cot_due)."""
    if not last_positions:
        return True
    try:
        newest = cot_probe(now)
    except Exception as e:
        log("COT watch FAILED, using the CFTC schedule:", _err(e))
        return cot_due(last_positions, now, checked, labels)
    if newest and newest > last_positions:
        listed = newest in COT_RELEASE_OF
        log(f"COT watch: CFTC has positions {newest}, stored {last_positions}"
            f"{'' if listed else ' (not in the listed CFTC releases)'}; fetching")
        return True
    return False


def cot_release_label(positions, updated_utc, newest):
    """تاريخ إصدار مراكز وصلت للتو، وأساسه. updated_utc = لحظة تحديث CFTC للبيانات (rowsUpdatedAt) وتخص أحدثها فقط.
    schedule: في موعدها في الجدول (بفارق ساعة على الأكثر). late أو early: بعد موعدها أو قبله. off_schedule: إصدار لا يذكره
    الجدول. للأقدم في الدفعة نفسها (استدراك بعد توقف) لا نعرف اللحظة: موعده في الجدول إن وُجد، وإلا بلا وقت."""
    sched = COT_RELEASE_OF.get(positions)
    s_utc = cot_release_utc(sched) if sched else None
    if positions != newest or updated_utc is None:
        return ({"utc": s_utc.isoformat(), "basis": "schedule", "listed": sched} if sched
                else {"utc": None, "basis": "off_schedule", "listed": None})
    if not sched:
        return {"utc": updated_utc.isoformat(), "basis": "off_schedule", "listed": None}
    gap = (updated_utc - s_utc).total_seconds() / 60
    basis = "schedule" if abs(gap) <= 60 else ("late" if gap > 0 else "early")
    return {"utc": (s_utc if basis == "schedule" else updated_utc).isoformat(), "basis": basis, "listed": sched}


def cot_label_new(data, before, now):
    """يسجّل في data["cot_releases"] تاريخ إصدار كل تاريخ مراكز جديد وأساسه، من rowsUpdatedAt في CFTC."""
    new = [r[0] for r in (data.get("cot_disagg") or {}).get("swap") or [] if not before or r[0] > before]
    if not new or not before:
        return
    try:
        up = num(get(COT_META_URL, headers={"Accept": "application/json"}).json().get("rowsUpdatedAt"))
        updated = dt.datetime.fromtimestamp(up, dt.timezone.utc) if up else None
    except Exception as e:
        log("COT release time FAILED:", _err(e))
        updated = None
    labels = dict(data.get("cot_releases") or {})
    for p in new:
        labels[p] = cot_release_label(p, updated, new[-1])
        if labels[p]["basis"] != "schedule":
            log(f"COT release of positions {p}: {labels[p]['basis']} (listed {labels[p]['listed'] or 'none'})")
    data["cot_releases"] = dict(sorted(labels.items())[-300:])


def cot_week_back(recs, i, weeks=1, tol=3):
    """فهرس السجل الأقرب إلى «تاريخ السجل i ناقص أسبوع × weeks» (بفارق 3 أيام على الأكثر)، أو None. مع إصدارين أسبوعيًا
    لا يساوي الإصدار السابق أسبوعًا: المقارنة الأسبوعية تُبنى على تاريخ المراكز لا على ترتيب الصفوف."""
    if i is None or i <= 0:
        return None
    target = dt.date.fromisoformat(recs[i][0]) - dt.timedelta(days=7 * weeks)
    best = None
    for j in range(i - 1, -1, -1):
        gap = (dt.date.fromisoformat(recs[j][0]) - target).days
        if gap < -tol:
            break
        if abs(gap) <= tol and (best is None or abs(gap) < best[0]):
            best = (abs(gap), j)
    return best[1] if best else None


def cot_since(recs, weeks, end=None):
    """السجلات خلال آخر weeks أسبوعًا حتى السجل end (افتراضيًا الأخير): نافذة زمنية لا عدد صفوف."""
    end = len(recs) - 1 if end is None else end
    if end < 0:
        return []
    start = (dt.date.fromisoformat(recs[end][0]) - dt.timedelta(weeks=weeks)).isoformat()
    return [r for r in recs[:end + 1] if r[0] > start]


def cot_schedule_info(d, now):
    """ما تعرضه الصفحة ويقرؤه التقرير: لكل مصدر تاريخ المراكز وتاريخ إصدارها، والإصدار المستحق الأخير والقادم."""
    last_rel, nxt = cot_last_release(now), cot_next_release(now)
    out = {"source": COT_SCHEDULE_URL, "time_et": "15:30", "twice_weekly_from": COT_TWICE_WEEKLY_FROM,
           "until": COT_RELEASES[-1], "releases": [[r, cot_positions_of(r), r in COT_DELAYED] for r in COT_RELEASES],
           "last_due": {"release": last_rel, "positions": cot_positions_of(last_rel)} if last_rel else None,
           "next": {"release": nxt, "positions": cot_positions_of(nxt), "utc": cot_release_utc(nxt).isoformat()} if nxt else None}
    labels = d.get("cot_releases") or {}
    for name in ("cot", "cot_legacy", "cot_usd"):
        p = latest_of(name, d)
        if p:
            rel, basis = cot_release_of(p, labels)
            out[name] = {"positions": p, "release": rel, "basis": basis, "missed": bool(last_rel and rel < last_rel)}
    return out


AVOID = ("change", "pct", "traders", "conc", "old", "other")


def find_key(row, must, avoid=AVOID):
    keys = [k for k in row
            if all(m in k.lower() for m in must) and not any(a in k.lower() for a in avoid)]
    keys.sort(key=len)
    return keys[0] if keys else None


def socrata_gold(urls, limit=170, years=None, code=GOLD_CODE):
    where = f"cftc_contract_market_code='{code}'"
    if years:
        since = (dt.date.today() - dt.timedelta(days=round(365.25 * years))).isoformat()
        where += f" AND report_date_as_yyyy_mm_dd >= '{since}'"
    params = {
        "$where": where,
        "$order": "report_date_as_yyyy_mm_dd DESC",
        "$limit": str(limit),
    }
    errors = []
    for url in urls:
        try:
            rows = get(url, params=params, headers={"Accept": "application/json"}).json()
            if rows:
                return rows
            errors.append(f"{url.rsplit('/', 1)[-1]}: empty")
        except Exception as e:
            errors.append(f"{url.rsplit('/', 1)[-1]}: {e}")
            log("COT", url, e)
    raise RuntimeError("no data — " + " | ".join(errors)[:220])


def cot_source(urls):
    """معرّف مجموعة البيانات في CFTC التي جاءت منها السلسلة."""
    return urls[0].rsplit("/", 1)[-1].removesuffix(".json")


def cot_records(rows, keys):
    """[[date, v1, v2, ...]] بالعقود، مرتبة تصاعديًا. مفتاح None = خانة صفرية مقصودة (Producer بلا spread)؛ العمود الإلزامي
    الغائب يرفضه المستدعي قبلها. وأحدث تقرير ناقص القيمة = فشل، لا حذف صامت يُظهر التقرير السابق كأنه الأحدث."""
    out = {}
    for r in rows:
        d = str(r.get("report_date_as_yyyy_mm_dd", ""))[:10]
        vals = [num(r.get(k)) if k else 0.0 for k in keys]
        if d and all(v is not None for v in vals):
            out[d] = [d] + [int(v) for v in vals]
    newest = max((str(r.get("report_date_as_yyyy_mm_dd", ""))[:10] for r in rows), default="")
    if newest and newest not in out:
        raise RuntimeError(f"COT: the newest report {newest} came with an empty column")
    return [out[d] for d in sorted(out)]


def fetch_cot():
    rows = socrata_gold(COT_URLS, limit=3000, years=COT_HISTORY_YEARS)
    s = rows[0]
    k = {
        "sl": find_key(s, ("swap", "positions", "long")),
        "ss": find_key(s, ("swap", "positions", "short")),
        "sp": find_key(s, ("swap", "positions", "spread")),
        "pl": find_key(s, ("prod_merc", "positions", "long")),
        "ps": find_key(s, ("prod_merc", "positions", "short")),
        "ml": find_key(s, ("m_money", "positions", "long")),
        "ms": find_key(s, ("m_money", "positions", "short")),
        "msp": find_key(s, ("m_money", "positions", "spread")),
    }
    if not all(k.values()):
        raise RuntimeError(f"COT: fields not found {[x for x, v in k.items() if not v]}")
    swap = cot_records(rows, [k["sl"], k["ss"], k["sp"]])          # [d, long, short, spread]
    prod = cot_records(rows, [k["pl"], k["ps"], None])
    mm = cot_records(rows, [k["ml"], k["ms"], k["msp"]])
    if not swap:
        raise RuntimeError("COT: parsed 0 rows")
    to_kg = CONTRACT_OZ * OZ_KG
    last = swap[-1]
    banks = {
        "swap_net": [[r[0], round((r[1] - r[2]) * to_kg)] for r in swap],
        "prod_net": [[r[0], round((r[1] - r[2]) * to_kg)] for r in prod],
        "latest": {"date": last[0], "swap_long": round(last[1] * to_kg), "swap_short": round(last[2] * to_kg),
                   "prod_long": round(prod[-1][1] * to_kg), "prod_short": round(prod[-1][2] * to_kg)},
    }
    log(f"COT ok: {len(swap)} reports, latest positions {last[0]} (released {cot_release_of(last[0])[0]})")
    return {"banks": banks, "cot_disagg": {"swap": swap, "prod": prod, "mm": mm, "source": cot_source(COT_URLS)}}


def fetch_cot_legacy():
    rows = socrata_gold(LEGACY_URLS[:1], limit=3000, years=COT_HISTORY_YEARS)
    s = rows[0]
    k = [
        find_key(s, ("noncomm", "long")),
        find_key(s, ("noncomm", "short")),
        find_key(s, ("noncomm", "spread")),
        find_key(s, ("open_interest",)),
        find_key(s, ("comm", "long"), AVOID + ("noncomm",)),
        find_key(s, ("comm", "short"), AVOID + ("noncomm",)),
        find_key(s, ("nonrept", "long")),
        find_key(s, ("nonrept", "short")),
    ]
    if not all(k):
        names = ("noncomm long", "noncomm short", "noncomm spread", "open_interest", "comm long", "comm short", "nonrept long", "nonrept short")
        raise RuntimeError(f"COT legacy: fields not found {[n for n, v in zip(names, k) if not v]}")
    recs = cot_records(rows, k)     # [d, long, short, spread, oi, comm_l, comm_s, nonrept_l, nonrept_s]
    if not recs:
        raise RuntimeError("COT legacy: parsed 0 rows")
    log(f"COT non-commercial ok: {len(recs)} reports, latest positions {recs[-1][0]}")
    out = {"noncomm": recs, "noncomm_source": cot_source(LEGACY_URLS)}
    try:
        out["cot_extra"] = legacy_extra(rows)
    except Exception as e:
        log("COT concentration/traders FAILED:", _err(e))
    try:
        fo = socrata_gold(LEGACY_URLS[1:], limit=600, years=3.1)
        ko = find_key(fo[0], ("open_interest",))
        out["oi_fo"] = [[r[0], r[1]] for r in cot_records(fo, [ko])] if ko else []
    except Exception as e:
        log("COT futures+options OI FAILED:", _err(e))
    return out


EXTRA_AVOID = ("change", "pct", "old", "other")
EXTRA_FIELDS = (("traders_total", ("traders", "tot")), ("traders_nc_long", ("traders", "noncomm", "long")),
                ("traders_nc_short", ("traders", "noncomm", "short")), ("traders_c_long", ("traders", "comm", "long")),
                ("traders_c_short", ("traders", "comm", "short")),
                ("g4_long", ("conc", "gross", "4", "long")), ("g4_short", ("conc", "gross", "4", "short")),
                ("g8_long", ("conc", "gross", "8", "long")), ("g8_short", ("conc", "gross", "8", "short")),
                ("n4_long", ("conc", "net", "4", "long")), ("n4_short", ("conc", "net", "4", "short")),
                ("n8_long", ("conc", "net", "8", "long")), ("n8_short", ("conc", "net", "8", "short")))


def legacy_extra(rows):
    """من تقرير Legacy نفسه: عدد المتداولين في كل فئة، وتركّز المراكز لدى أكبر 4 و8 متداولين (٪ من Open Interest)."""
    s = rows[0]
    keys = {}
    for name, must in EXTRA_FIELDS:
        avoid = EXTRA_AVOID + (("noncomm", "rept") if name.startswith("traders_c_") else ("rept",) if name == "traders_total" else ())
        keys[name] = find_key(s, must, avoid)
    if not keys["g4_long"] or not keys["traders_total"]:
        raise RuntimeError(f"fields not found: {[n for n, k in keys.items() if not k]}")
    out = {}
    for r in rows:
        d = str(r.get("report_date_as_yyyy_mm_dd", ""))[:10]
        if d:
            out[d] = [d] + [num(r.get(keys[n])) if keys[n] else None for n, _ in EXTRA_FIELDS]
    recs = [out[d] for d in sorted(out)]
    return {"columns": [n for n, _ in EXTRA_FIELDS], "rows": cot_since(recs, 160)}


def _net_index(recs, weeks=156):
    """موضع الصافي الآن داخل نطاقه خلال weeks أسبوعًا بالزمن: 0 أدنى صافٍ، 100 أعلاه. وصف للموضع لا إشارة اتجاه."""
    r = cot_since(recs, weeks)
    if len(r) < 20:
        return None
    nets = [x[1] - x[2] for x in r]
    lo, hi = min(nets), max(nets)
    return {"value": round((nets[-1] - lo) / (hi - lo) * 100) if hi > lo else 50, "lo": lo, "hi": hi,
            "n": len(r), "from": r[0][0], "weeks": weeks}


def _net_changes(recs):
    """الصافي الآن، وتغيره عن الإصدار السابق، وخلال أسبوع و4 أسابيع بتاريخ المراكز (لا بعدد الإصدارات)."""
    i = len(recs) - 1
    net = lambda r: r[1] - r[2]
    out = {"positions_date": recs[i][0], "net": net(recs[i])}
    if i > 0:
        out.update(previous_positions_date=recs[i - 1][0], net_change_since_previous_report=net(recs[i]) - net(recs[i - 1]))
    for w in (1, 4):
        j = cot_week_back(recs, i, w)
        if j is not None:
            out[f"net_change_{w}w"] = net(recs[i]) - net(recs[j])
            out[f"net_change_{w}w_from"] = recs[j][0]
    return out


def usd_cot_summary(u):
    nc = u.get("noncomm") or []
    if not nc:
        return {}
    L = nc[-1]
    s = {"noncomm": {**_net_changes(nc), "long": L[1], "short": L[2], "oi": L[4],
                     "net_pct_oi": round((L[1] - L[2]) / L[4] * 100, 1) if L[4] else None, "index_3y": _net_index(nc)}}
    for k in ("lev", "am"):
        r = (u.get("tff") or {}).get(k) or []
        if r:
            s[k] = {**_net_changes(r), "long": r[-1][1], "short": r[-1][2], "index_3y": _net_index(r)}
    return s


def fetch_cot_usd():
    """COT لعقود مؤشر الدولار (ICE، الرمز 098662): Non-Commercial من Legacy أساسًا لأن تاريخه أطول، ومن TFF صناديق
    الرافعة (Leveraged Funds) ومديرو الأصول (Asset Managers). الإصدار نفسه لتقرير الذهب، فيتبع جدول CFTC ومراقبته."""
    rows = socrata_gold(LEGACY_URLS[:1], limit=3000, years=COT_HISTORY_YEARS, code=USD_CODE)
    s = rows[0]
    k = [find_key(s, ("noncomm", "long")), find_key(s, ("noncomm", "short")),
         find_key(s, ("noncomm", "spread")), find_key(s, ("open_interest",))]
    if not all(k):
        raise RuntimeError(f"USD COT: fields not found {k}")
    nc = cot_records(rows, k)                     # [d, long, short, spread, oi]
    if not nc:
        raise RuntimeError("USD COT: parsed 0 rows")
    names = sorted({str(r.get("market_and_exchange_names") or "") for r in rows} - {""})
    out = {"code": USD_CODE, "market": str(s.get("market_and_exchange_names") or ""), "names": names, "noncomm": nc}
    try:
        t = socrata_gold(TFF_URLS, limit=3000, years=COT_HISTORY_YEARS, code=USD_CODE)
        t0 = t[0]
        tff = {}
        for name, cat in (("lev", "lev_money"), ("am", "asset_mgr")):
            kk = [find_key(t0, (cat, "positions", "long")), find_key(t0, (cat, "positions", "short")),
                  find_key(t0, (cat, "positions", "spread"))]
            if all(kk):
                tff[name] = cot_since(cot_records(t, kk), 160)    # [d, long, short, spread]، آخر 3 سنوات تقريبًا تكفي المؤشر
        out["tff"] = tff
    except Exception as e:
        log("USD COT (TFF) FAILED:", _err(e))
        out["tff"] = (load(OUT, {}).get("usd_cot") or {}).get("tff") or {}      # السابق بتواريخه، لا حذف حتى الإصدار التالي
    out["summary"] = usd_cot_summary(out)
    log(f"USD COT ok: {len(nc)} reports, latest positions {nc[-1][0]}, non-commercial net {nc[-1][1] - nc[-1][2]:+,}")
    return {"usd_cot": out}


# ---------------------------------------------------------------- daily open interest (CME, best effort)
OI_DAILY = os.path.join("data", "oi_daily.json")
CME_VOL_URL = "https://www.cmegroup.com/CmeWS/mvc/Volume/Details/F/437/{}/P"      # 437 = COMEX Gold (GC)


def fetch_oi_daily():
    """الـ Open Interest اليومي لعقود GC من نشرة CME اليومية؛ أسرع من تقرير COT الأسبوعي بثلاثة أيام.
    النشرة نفسها تفصّل العقود المفتوحة لكل شهر عقد، فتُحفظ أقرب الأشهر لمؤشر ضغط التسليم (المرحلة 4 من «الرصد المبكر»)."""
    hist = load(OI_DAILY, [])
    months = load(OI_MONTHS, {})
    have = {h[0] for h in hist} & set(months)
    errors, added = [], 0
    day = dt.date.today()
    # السجل القصير يُكمَّل حتى ~25 جلسة (لقراءة 15 جلسة)، ثم يكفي آخر أسبوع؛ وحدّ للطلبات في التشغيل الواحد
    depth, asked = (40 if min(len(hist), len(months)) < 20 else 8), 0
    for back in range(1, depth):
        d = day - dt.timedelta(days=back)
        if not is_session(d, "cme") or d.isoformat() in have or asked >= 30:
            continue
        asked += 1
        try:
            j = browser_get(CME_VOL_URL.format(d.strftime("%Y%m%d")), headers={"Accept": "application/json"}).json()
            t = j.get("totals") or {}
            oi = num(t.get("atClose") or t.get("openInterest"))
            vol = num(t.get("totalVolume"))
            if oi:
                hist.append([d.isoformat(), int(oi), int(vol or 0)])
                added += 1
            by_month = {m["month"]: int(num(m.get("atClose")) or 0) for m in (j.get("monthData") or [])[:6] if m.get("month")}
            if by_month:
                months[d.isoformat()] = by_month
        except Exception as e:
            errors.append(f"{d}: {str(e)[:80]}")
    hist = sorted({h[0]: h for h in hist}.values())[-260:]
    if not hist:
        raise RuntimeError("CME daily OI: " + (" | ".join(errors) or "no data")[:240])
    save(OI_DAILY, hist)
    save(OI_MONTHS, dict(sorted(months.items())[-200:]))
    log(f"CME daily OI ok: {len(hist)} days, latest {hist[-1]}" + (f" ({len(errors)} days failed)" if errors else ""))
    return {"oi_daily": hist[-120:]}


# ---------------------------------------------------------------- ضغط تسليم COMEX (المرحلة 4 من «الرصد المبكر»)
# مؤشر وصفي لا توقّع: عقود شهر التسليم القادم المفتوحة (العقد 100 أونصة) مقابل المخزون المسجَّل الجاهز للتسليم،
# مقارنةً بالدورة السابقة عند العدد نفسه من الجلسات قبل أول يوم إشعار، لأن معظم العقود تُرحَّل قبل ذلك اليوم.
OI_MONTHS = os.path.join("data", "oi_months.json")
GC_DELIVERY = (2, 4, 6, 8, 10, 12)                          # أشهر التسليم النشطة لعقد الذهب
GC_OZ = 100                                                 # أونصات العقد الواحد
MONTH_ABBR = ("JAN", "FEB", "MAR", "APR", "MAY", "JUN", "JUL", "AUG", "SEP", "OCT", "NOV", "DEC")


def first_notice(year, month):
    """أول يوم إشعار لعقد GC: آخر جلسة (تقويم CME) من الشهر السابق لشهر التسليم. يونيو 2027: 28 مايو لأن 31 مايو عطلة."""
    d = dt.date(year, month, 1) - dt.timedelta(days=1)
    while not is_session(d, "cme"):
        d -= dt.timedelta(days=1)
    return d


def sessions_between(a, b):
    """جلسات GC (تقويم CME) بعد a حتى b."""
    n = 0
    while a < b:
        a += dt.timedelta(days=1)
        n += is_session(a, "cme")
    return n


def registered_flows(deps, days=20):
    """ما جرى للمخزون المسجَّل في آخر `days` تقريرًا، بالأونصات، لكل مستودع ويوم على حدة:
    انخفاض المسجَّل الذي قابله ارتفاع «المؤهَّل» في المستودع نفسه واليوم نفسه نقلٌ بين الفئتين يبقى داخل الخزائن، والباقي خرج منها فعلًا."""
    dates = sorted({r[0] for s in deps.values() for r in s})[-(days + 1):]
    if len(dates) < 2:
        return None
    kg = {"to_eligible": 0.0, "left": 0.0, "from_eligible": 0.0, "arrived": 0.0}
    for s in deps.values():
        s = sorted(s)
        days = [r[0] for r in s]

        def at(day):                                        # مستودع لم يظهر بعد أو اختفى من التقرير: رصيده صفر؛ ويوم ناقص في الوسط: آخر رصيد
            i = bisect.bisect_right(days, day) - 1
            return (0, 0) if i < 0 or day > days[-1] else s[i][1:3]
        for d0, d1 in zip(dates, dates[1:]):
            a, b = at(d0), at(d1)
            dr, de = b[0] - a[0], b[1] - a[1]
            if dr < 0:
                t = min(-dr, max(de, 0))
                kg["to_eligible"] += t
                kg["left"] += -dr - t
            elif dr > 0:
                t = min(dr, max(-de, 0))
                kg["from_eligible"] += t
                kg["arrived"] += dr - t
    return {"from": dates[0], "to": dates[-1], **{k: round(v / OZ_KG) for k, v in kg.items()}}


def delivery_pressure(months, comex, today):
    """عقود شهر التسليم القادم مقابل المسجَّل، ومقارنتها بالدورة السابقة عند العدد نفسه من الجلسات قبل أول إشعار."""
    reg = sorted(comex.get("registered") or [])
    reg_days = [r[0] for r in reg]

    def cycle(y, m):
        name, fnd = f"{MONTH_ABBR[m - 1]} {y}", first_notice(y, m)
        rows = []
        for day in sorted(months):
            oi, i = (months[day] or {}).get(name), bisect.bisect_right(reg_days, day) - 1
            if oi is None or i < 0 or day >= fnd.isoformat():
                continue                                    # بعد أول إشعار يصير المتبقي «قائمًا للتسليم»: قراءة أخرى
            oz = reg[i][1] / OZ_KG
            rows.append([day, sessions_between(dt.date.fromisoformat(day), fnd), oi, round(oi * GC_OZ / oz, 4), round(oz), reg[i][0]])
        return {"contract": name, "first_notice": fnd.isoformat(), "rows": rows}

    y, m = today.year, today.month
    cycles = [(yy, mm) for yy in (y - 1, y, y + 1) for mm in GC_DELIVERY]
    nxt = next(i for i, c in enumerate(cycles) if first_notice(*c) > today)
    cur, prev = cycle(*cycles[nxt]), cycle(*cycles[nxt - 1])
    if not cur["rows"]:
        return None
    day, left, oi, ratio, reg_oz, reg_day = cur["rows"][-1]
    near = min(prev["rows"], key=lambda r: abs(r[1] - left), default=None)
    return {"asof": day, "contract": cur["contract"], "first_notice": cur["first_notice"], "sessions_left": left,
            "oi": oi, "oz": oi * GC_OZ, "registered_oz": reg_oz, "registered_date": reg_day, "ratio": ratio,
            "series": [r[:4] for r in cur["rows"][-40:]],
            "prev": {"contract": prev["contract"], "first_notice": prev["first_notice"],
                     "same": near[:4] if near and abs(near[1] - left) <= 1 else None,
                     "first": prev["rows"][0][:4] if prev["rows"] else None,
                     "eve": prev["rows"][-1][:4] if prev["rows"] and prev["rows"][-1][1] <= 2 else None},
            "flows": registered_flows(comex.get("depositories") or {})}


# ---------------------------------------------------------------- CME COMEX
def fetch_comex():
    import xlrd
    r = browser_get(CME_URL, headers={
        "Referer": "https://www.cmegroup.com/clearing/operations-and-deliveries/nymex-delivery-notices.html",
    })
    sh = xlrd.open_workbook(file_contents=r.content).sheet_by_index(0)

    def row_text(i):
        return " ".join(str(c) for c in sh.row_values(i) if isinstance(c, str)).upper()

    report_date = None
    for label in ("ACTIVITY DATE", "REPORT DATE", "DATE"):
        for i in range(min(sh.nrows, 25)):
            t = row_text(i)
            m = re.search(r"(\d{1,2})/(\d{1,2})/(\d{4})", t)
            if label in t and m:
                report_date = dt.date(int(m.group(3)), int(m.group(1)), int(m.group(2))).isoformat()
                break
        if report_date:
            break
    report_date = report_date or dt.date.today().isoformat()

    vals, deps, current = {}, {}, None
    for i in range(sh.nrows):
        row = sh.row_values(i)
        strs = [c.strip() for c in row if isinstance(c, str) and c.strip()]
        t = re.sub(r"\s+", " ", " ".join(strs).upper()).strip()
        nums = [c for c in row if isinstance(c, float)]
        if not nums:
            # سطر يحوي نصًا واحدًا فقط = اسم مستودع (عناوين الأعمدة تحوي عدة نصوص)
            if (len(strs) == 1 and len(t) > 3 and not re.search(r"\d{1,2}/\d{1,2}/\d{4}", t)
                    and not any(w in t for w in ("TROY", "OUNCE", "WAREHOUSE STOCKS", "COMEX", "DISCLAIMER", "INFORMATION"))):
                current = strs[0]
            continue
        if "TOTAL REGISTERED" in t:
            vals["registered"] = nums[-1]
        elif "TOTAL ELIGIBLE" in t:
            vals["eligible"] = nums[-1]
        elif "COMBINED TOTAL" in t:
            vals["total"] = nums[-1]
        elif current and "REGISTERED" in t and "TOTAL" not in t:
            deps.setdefault(current, {})["registered"] = nums[-1]
        elif current and "ELIGIBLE" in t and "TOTAL" not in t:
            deps.setdefault(current, {})["eligible"] = nums[-1]
    if "registered" not in vals or "eligible" not in vals:
        raise RuntimeError(f"CME: totals not found in sheet (found {list(vals)})")
    vals.setdefault("total", vals["registered"] + vals["eligible"])

    hist = load(COMEX_HIST, {"registered": [], "eligible": [], "total": []})
    for name in ("registered", "eligible", "total"):
        upsert(hist.setdefault(name, []), report_date, round(vals[name] * OZ_KG))
    dh = hist.setdefault("depositories", {})
    for name, v in deps.items():
        reg, eli = v.get("registered", 0.0), v.get("eligible", 0.0)
        series = dh.setdefault(name, [])
        series[:] = [x for x in series if x[0] != report_date] + [[report_date, round(reg * OZ_KG), round(eli * OZ_KG)]]
        series.sort()
    save(COMEX_HIST, hist)
    log(f"COMEX ok: {report_date}, {len(deps)} depositories")


# ---------------------------------------------------------------- CME Issues & Stops (per bank)
def _is_num(w):
    return re.fullmatch(r"[\d,]+", w) is not None


def parse_issues_pdf(content):
    """يقرأ تقرير Issues and Stops ويعيد {date, firms: {name: {H:[issued, stopped], C:[...]}}} لعقود الذهب."""
    pdfplumber = ensure("pdfplumber")
    report_date, firms, gold_sections = None, {}, 0
    in_gold, cols = False, None
    with pdfplumber.open(io.BytesIO(content)) as pdf:
        for page in pdf.pages:
            words = page.extract_words(keep_blank_chars=False, use_text_flow=False)
            lines = {}
            for w in words:
                lines.setdefault(round(w["top"] / 3), []).append(w)
            for key in sorted(lines):
                ws = sorted(lines[key], key=lambda w: w["x0"])
                toks = [w["text"] for w in ws]
                text = " ".join(toks).upper()
                if report_date is None:
                    m = re.search(r"BUSINESS DATE:?\s*(\d{1,2})/(\d{1,2})/(\d{4})", text)
                    if m:
                        report_date = dt.date(int(m.group(3)), int(m.group(1)), int(m.group(2))).isoformat()
                if "CONTRACT:" in text:
                    in_gold = ("GOLD" in text and not any(x in text for x in ("MICRO", "KILO", "MINI", "SILVER")))
                    gold_sections += in_gold
                    cols = None
                    continue
                if "ISSUED" in text and "STOPPED" in text:
                    cols = {w["text"].upper(): (w["x0"] + w["x1"]) / 2 for w in ws if w["text"].upper() in ("ISSUED", "STOPPED")}
                    continue
                if not in_gold or len(toks) < 3:
                    continue
                if not (re.fullmatch(r"\d{3}", toks[0]) and toks[1].upper() in ("H", "C")):
                    continue
                j = len(ws)
                while j > 2 and _is_num(ws[j - 1]["text"]):
                    j -= 1
                name = " ".join(toks[2:j]).strip().upper()
                if not name:
                    continue
                iss = stp = 0
                for w in ws[j:]:
                    v = int(w["text"].replace(",", ""))
                    xc = (w["x0"] + w["x1"]) / 2
                    if cols and "ISSUED" in cols and "STOPPED" in cols:
                        if abs(xc - cols["ISSUED"]) <= abs(xc - cols["STOPPED"]):
                            iss += v
                        else:
                            stp += v
                    else:
                        stp += v
                rec = firms.setdefault(name, {}).setdefault(toks[1].upper(), [0, 0])
                rec[0] += iss
                rec[1] += stp
    return {"date": report_date, "firms": firms, "gold_sections": gold_sections}


def fetch_deliveries():
    hist = load(DELIV_HIST, {"daily": {}, "mtd": {}})
    ref = {"Referer": "https://www.cmegroup.com/clearing/operations-and-deliveries/nymex-delivery-notices.html"}
    daily = parse_issues_pdf(browser_get(CME_ISSUES_URL, headers=ref).content)
    if not daily["date"]:
        raise RuntimeError("Issues&Stops: business date not found in PDF")
    hist["daily"][daily["date"]] = daily["firms"]
    for d in sorted(hist["daily"])[:-400]:
        del hist["daily"][d]
    msg = f"{daily['date']}: {len(daily['firms'])} firms in {daily['gold_sections']} gold sections"
    try:
        mtd = parse_issues_pdf(browser_get(CME_ISSUES_MTD_URL, headers=ref).content)
        if mtd["firms"]:
            hist["mtd"] = {"date": mtd["date"] or daily["date"], "firms": mtd["firms"]}
            msg += f"; MTD {len(mtd['firms'])} firms"
    except Exception as e:
        log("Issues&Stops MTD skipped:", e)
    save(DELIV_HIST, hist)
    log("Issues&Stops ok:", msg)


# ---------------------------------------------------------------- SPDR GLD
def table_sheets(content):
    """يحوّل ملف XLSX أو CSV إلى قائمة أوراق: [(اسم الورقة, صفوف)]."""
    head = content[:8]
    if head.startswith(b"%PDF"):
        raise RuntimeError("file is a PDF, not data")
    if head.startswith(b"PK"):                       # xlsx
        openpyxl = ensure("openpyxl")
        wb = openpyxl.load_workbook(io.BytesIO(content), read_only=True, data_only=True)
        return [(ws.title, [list(r) for r in ws.iter_rows(values_only=True)]) for ws in wb.worksheets]
    text = content.decode("utf-8-sig", errors="replace")
    return [("csv", list(csv.reader(text.splitlines())))]


def parse_gld_sheets(sheets, save_ozps=True):
    errors = []
    for name, rows in sheets:
        try:
            return parse_gld_rows(rows, save_ozps)
        except Exception as e:
            errors.append(f"[{name}] {e}")
    raise RuntimeError(" ; ".join(errors)[:240])


def cell_day(v):
    if isinstance(v, dt.datetime):
        return v.date().isoformat()
    if isinstance(v, dt.date):
        return v.isoformat()
    return parse_day(v)


def parse_gld_rows(rows, save_ozps=True):
    def low(r):
        return [str(c or "").strip().lower() for c in r]
    hi = next((i for i, r in enumerate(rows[:300])
               if any("date" in c for c in low(r)) and any(("tonnes" in c or "ounces" in c) for c in low(r))), None)
    if hi is None:
        dated = [str(c)[:40] for r in rows[:300] for c in r if c and "date" in str(c).lower()][:3]
        raise RuntimeError(f"header not found ({len(rows)} rows; date cells: {dated})")
    header = low(rows[hi])
    di = next(i for i, h in enumerate(header) if "date" in h)
    tcols = [i for i, h in enumerate(header) if "tonnes" in h]
    ocols = [i for i, h in enumerate(header) if "ounces" in h]
    if tcols:
        ci, factor = next((i for i in tcols if "trust" in header[i]), tcols[0]), 1000.0
    else:
        ci, factor = next((i for i in ocols if "trust" in header[i]), ocols[0]), OZ_KG
    hn = [re.sub(r"\s+", " ", h) for h in header]
    gi = next((i for i, h in enumerate(hn) if "total" not in h and (
        "in gold" in h or ("per share" in h and ("ounce" in h or "gold" in h)) or ("ounces of gold" in h and "share" in h))), None)  # ذهب لكل سهم
    ni = next((i for i, h in enumerate(hn) if "nav" in h and ("share" in h or "per gld" in h)
               and "in gold" not in h and "total" not in h), None)                                   # قيمة السهم بالدولار
    li = next((i for i, h in enumerate(hn) if "lbma" in h or "gold price" in h), None)              # سعر LBMA إن وُجد صراحة
    ci_close = next((i for i, h in enumerate(hn) if "close" in h or "closing" in h), None)
    toz_i = next((i for i, h in enumerate(hn) if "total" in h and "ounce" in h), None)              # إجمالي الأونصات
    tnav_i = next((i for i, h in enumerate(hn) if "total net asset value" in h and "ounce" not in h and "tonne" not in h), None)
    if save_ozps:
        log("GLD archive columns:", " | ".join(f"{i}:{h[:38]}" for i, h in enumerate(hn))[:600])
    out, ozps, lbma, closes = {}, {}, {}, {}
    for r in rows[hi + 1:]:
        if len(r) <= max(di, ci):
            continue
        d, v = cell_day(r[di]), num(r[ci])
        if save_ozps and d and d >= "2025-01-01" and ci_close is not None and len(r) > ci_close:
            cl = num(r[ci_close])
            if cl and 50 < cl < 5000:
                closes[d] = round(cl, 2)
        if d and gi is not None and len(r) > gi and d >= "2015-01-01":
            g = num(r[gi])
            oz = g / 1000 if g and 50 < g < 110 else (g if g and 0.05 < g < 0.11 else None)   # بالألف أونصة أو بالأونصة
            if oz:
                ozps[d[:7]] = round(oz, 6)                                                     # آخر قيمة في كل شهر
                if d >= "2023-01-01":
                    px = num(r[li]) if li is not None and len(r) > li else None
                    if not (px and 500 < px < 30000):
                        nav = num(r[ni]) if ni is not None and len(r) > ni else None
                        px = nav / oz if nav else None                                        # سعر LBMA PM الذي يُقيَّم به GLD
                    if not (px and 500 < px < 30000) and toz_i is not None and tnav_i is not None and len(r) > max(toz_i, tnav_i):
                        toz, tnav = num(r[toz_i]), num(r[tnav_i])
                        px = tnav / toz if toz and tnav else None                             # إجمالي قيمة الصندوق ÷ إجمالي أونصاته
                    if not (px and 500 < px < 30000) and ci_close is not None and len(r) > ci_close:
                        cl = num(r[ci_close])
                        px = cl / oz if cl else None                                          # بديل أخير: سعر إغلاق السهم
                    if px and 500 < px < 30000:
                        lbma[d] = round(px, 2)
        if d and v and d >= START_DAY:
            out[d] = round(v * factor)
    if not out:
        raise RuntimeError(f"parsed 0 rows (columns: {header[:5]})")
    if ozps and save_ozps:
        save(GLD_OZPS, ozps)
    if save_ozps:
        log(f"GLD-derived London price: {len(lbma)} days; gold-per-share col={gi}, NAV col={ni}, LBMA col={li}"
            + (f", latest {max(lbma)}" if lbma else ""))
        if lbma:
            save(GLD_LBMA, lbma)
        if closes:
            save(GLD_CLOSE, dict(sorted(closes.items())[-60:]))
    return sorted([d, v] for d, v in out.items())


def find_archive_links(page_url, html):
    """يلتقط روابط ملفات xlsx/csv من الصفحة، بما فيها الروابط المخبّأة داخل JSON."""
    from urllib.parse import urljoin
    text = (html.decode("utf-8", "replace").replace("\\/", "/")
            .replace("\\u002F", "/").replace("&amp;", "&"))
    found = []
    for m in re.finditer(r"""(?:https?:)?//[^\s"'<>()]+?\.(?:xlsx|csv)(?:\?[^\s"'<>()]*)?"""
                         r"""|https?://[^\s"'<>()]*historical-archive[^\s"'<>()]*"""
                         r"""|(?<=["'(])/[^\s"'<>()]+?\.(?:xlsx|csv)(?:\?[^\s"'<>()]*)?""", text, re.I):
        u = m.group(0)
        u = ("https:" + u) if u.startswith("//") else urljoin(page_url, u)
        low = u.lower()
        if "gldm" in low or u in found:
            continue
        found.append(u)
    # الأرجح أولًا: ما يحمل كلمة archive أو historical أو اسم GLD
    found.sort(key=lambda u: -sum(k in u.lower() for k in ("archive", "histor", "gld")))
    return found


def fetch_gld():
    errors, urls = [], []
    for page_url in GLD_PAGES:
        try:
            html = browser_get(page_url, allow_html=True).content
            links = find_archive_links(page_url, html)
            log(f"GLD links on {page_url}: {links[:5] or 'none'}")
            if not links:
                i = html.lower().find(b"archive")
                if i >= 0:
                    log("GLD page context:", html[max(0, i - 300):i + 300].decode("utf-8", "replace").replace("\n", " "))
            urls += [u for u in links if u not in urls]
        except Exception as e:
            errors.append(f"page: {e}")
    urls += [u for u in GLD_CANDIDATES if u not in urls]
    i = 0
    while i < min(len(urls), 10):
        u = urls[i]
        i += 1
        try:
            content = browser_get(u, headers={"Referer": GLD_PAGE}).content
            if content.lstrip()[:1] in (b"{", b"["):        # API أعاد JSON يحوي رابط الملف
                inner = find_archive_links(u, content)
                inner += re.findall(r'https?://[^\s"]+', content.decode("utf-8", "replace").replace("\\/", "/"))
                urls[i:i] = [x for x in inner if x not in urls][:3]
                raise RuntimeError("JSON response, following file link")
            series = parse_gld_sheets(table_sheets(content))
            log(f"GLD ok: {len(series)} days, latest {series[-1][0]} ({u})")
            return {"etf": {"GLD": series}}
        except Exception as e:
            errors.append(f"{u.rsplit('/', 1)[-1][:50]}: {e}")
    raise RuntimeError("GLD: " + " | ".join(errors)[:260])


# ---------------------------------------------------------------- more gold ETFs
GLDM_URL = "https://api.spdrgoldshares.com/api/v1/historical-archive?product=gldm&exchange=NYSE&lang=en"
IAU_PAGE = "https://www.ishares.com/us/products/239561/ishares-gold-trust-fund"


def fetch_etfs():
    """GLDM (أرشيف SPDR كامل) و IAU (صفحة iShares اليومية، يُبنى سجلها يوميًا)."""
    hist = load(ETF_HIST, {})
    out, errors = {}, []
    try:
        out["GLDM"] = parse_gld_sheets(table_sheets(browser_get(GLDM_URL, headers={"Referer": GLD_PAGE}).content), save_ozps=False)
        log(f"GLDM ok: {len(out['GLDM'])} days, latest {out['GLDM'][-1][0]}")
    except Exception as e:
        errors.append(f"GLDM: {e}")
        log("GLDM FAILED:", e)
    try:
        html = browser_get(IAU_PAGE, allow_html=True).content.decode("utf-8", "replace")
        text = re.sub(r"<[^>]+>", " ", html)
        text = re.sub(r"\s+", " ", text)
        m = re.search(r"Tonnes in Trust\s*([\d,]+\.?\d*)\s*as of\s*([A-Za-z]{3}\s+\d{1,2},\s*\d{4})", text)
        if not m:
            m2 = re.search(r"Ounces in Trust\s*([\d,]+\.?\d*)\s*as of\s*([A-Za-z]{3}\s+\d{1,2},\s*\d{4})", text)
            if not m2:
                raise RuntimeError("IAU: 'Tonnes in Trust' not found on page")
            kg, d = num(m2.group(1)) * OZ_KG, m2.group(2)
        else:
            kg, d = num(m.group(1)) * 1000, m.group(2)
        day = dt.datetime.strptime(re.sub(r"\s+", " ", d.replace(",", ", ")).replace(" ,", ","), "%b %d, %Y").date().isoformat()
        series = hist.setdefault("IAU", [])
        upsert(series, day, round(kg))
        out["IAU"] = series
        log(f"IAU ok: {day} ({len(series)} days in history)")
    except Exception as e:
        errors.append(f"IAU: {e}")
        log("IAU FAILED:", e)
        if hist.get("IAU"):
            out["IAU"] = hist["IAU"]
    save(ETF_HIST, hist)
    if not out:
        raise RuntimeError(" | ".join(errors)[:280])
    return {"etf2": out, "etf2_errors": errors}


# ---------------------------------------------------------------- physical market: EFP & Shanghai premium
LBMA_PM = "https://prices.lbma.org.uk/json/gold_pm.json"
LBMA_AM = "https://prices.lbma.org.uk/json/gold_am.json"
YAHOO = "https://query1.finance.yahoo.com/v8/finance/chart/{}?range=2y&interval=1d"
YAHOO2 = "https://query2.finance.yahoo.com/v8/finance/chart/{}?range=2y&interval=1d"
SGE_API = "https://www.sge.com.cn/graph/DayilyJzj"
SGE_HOME = "https://www.sge.com.cn/"
FX_URL = "https://api.frankfurter.app/{}..?from=USD&to=CNY"


def lbma_series(url):
    rows = browser_get(url, headers={"Accept": "application/json"}).json()
    out = {}
    for r in rows:
        d, v = r.get("d"), (r.get("v") or [None])[0]
        if d and v:
            out[d[:10]] = float(v)
    return out


def yahoo_series(symbol):
    errors = []
    for base in (YAHOO, YAHOO2):
        try:
            j = browser_get(base.format(symbol), headers={"Accept": "application/json"}).json()
            res = j["chart"]["result"][0]
            ts, cl = res["timestamp"], res["indicators"]["quote"][0]["close"]
            return {dt.datetime.fromtimestamp(t, dt.timezone.utc).date().isoformat(): float(c) for t, c in zip(ts, cl) if c}
        except Exception as e:
            errors.append(str(e)[:80])
    raise RuntimeError(f"Yahoo {symbol}: " + " | ".join(errors))


def sge_series():
    hist = load(SGE_HIST, {})
    try:
        creq = ensure("curl_cffi.requests", "curl_cffi")
        r = creq.post(SGE_API, impersonate="chrome", timeout=TIMEOUT,
                      data={"start": (dt.date.today() - dt.timedelta(days=760)).isoformat(), "end": dt.date.today().isoformat()},
                      headers={"Referer": "https://www.sge.com.cn/sjzx/jzj", "X-Requested-With": "XMLHttpRequest"})
        j = r.json()
        for key in ("wp", "zp"):
            for ts, v in j.get(key, []):
                d = dt.datetime.fromtimestamp(ts / 1000 + 8 * 3600, dt.timezone.utc).date().isoformat()
                if v:
                    hist.setdefault(d, {})["pm" if key == "wp" else "am"] = float(v)
        log(f"SGE API ok: {len(hist)} days")
    except Exception as e:
        log("SGE API failed, trying homepage:", _err(e))
        html = browser_get(SGE_HOME, allow_html=True).content.decode("utf-8", "replace")
        text = re.sub(r"<[^>]+>", " ", html)
        text = re.sub(r"\s+", " ", text)
        md = re.search(r"行情日期[:：]\s*(\d{4}-\d{2}-\d{2})", text)
        am = re.search(r"上海金早盘价[^\d]*([\d.]+)", text)
        pm = re.search(r"上海金午盘价[^\d]*([\d.]+)", text)
        if not (md and (am or pm)):
            raise RuntimeError("SGE: benchmark not found on homepage")
        rec = hist.setdefault(md.group(1), {})
        if am:
            rec["am"] = float(am.group(1))
        if pm:
            rec["pm"] = float(pm.group(1))
        log(f"SGE homepage ok: {md.group(1)}")
    for d in sorted(hist)[:-800]:
        del hist[d]
    save(SGE_HIST, hist)
    return {d: v.get("pm") or v.get("am") for d, v in hist.items() if v.get("pm") or v.get("am")}


def fx_usdcny():
    start = (dt.date.today() - dt.timedelta(days=760)).isoformat()
    try:
        j = get(FX_URL.format(start)).json()
        return {d: v["CNY"] for d, v in j.get("rates", {}).items() if v.get("CNY")}
    except Exception as e:
        log("FX frankfurter failed, trying Yahoo:", _err(e))
        return yahoo_series("CNY=X")


def value_on_or_before(table, d, max_days=4):
    for k in range(max_days + 1):
        x = (dt.date.fromisoformat(d) - dt.timedelta(days=k)).isoformat()
        if x in table:
            return table[x]
    return None


def fetch_physical():
    errors, out = [], {}
    try:
        pm = lbma_series(LBMA_PM)
        am = lbma_series(LBMA_AM)
        out["london_src"] = "LBMA"
    except Exception as e:
        # LBMA تحجب خوادم GitHub (Cloudflare). البديل: سعر LBMA PM المستخرج من أرشيف GLD الرسمي،
        # لأن الصندوق يُقيَّم يوميًا بهذا السعر بالضبط: السعر = NAV للسهم ÷ الذهب في السهم.
        log("LBMA blocked, using LBMA PM derived from the GLD archive:", _err(e))
        pm = load(GLD_LBMA, {})
        am = pm
        out["london_src"] = "GLD"
        if not pm:
            raise RuntimeError(f"London price unavailable (LBMA: {str(e)[:120]}; GLD-derived: empty)")
    cut = (dt.date.today() - dt.timedelta(days=730)).isoformat()
    try:
        gc = yahoo_series("GC=F")
        efp = []
        for d in sorted(gc):
            if d >= cut and d in pm:
                efp.append([d, round(gc[d] - pm[d], 2), round(gc[d], 2), round(pm[d], 2)])
        out["efp"] = efp
        log(f"EFP ok: {len(efp)} days, latest {efp[-1][0] if efp else '-'}")
    except Exception as e:
        errors.append(f"EFP: {e}")
        log("EFP FAILED:", e)
    try:
        sge = sge_series()
        fx = fx_usdcny()
        prem = []
        for d in sorted(sge):
            ref = am.get(d) or pm.get(d)
            rate = value_on_or_before(fx, d)
            if d >= cut and ref and rate:
                usd = sge[d] * 31.1034768 / rate
                prem.append([d, round(usd - ref, 2), round(usd, 2), round(ref, 2)])
        out["sh"] = prem
        log(f"Shanghai premium ok: {len(prem)} days, latest {prem[-1][0] if prem else '-'}")
    except Exception as e:
        errors.append(f"SGE: {e}")
        log("Shanghai premium FAILED:", e)
    if not out.get("efp") and not out.get("sh"):
        raise RuntimeError(" | ".join(errors)[:280])
    out["errors"] = errors
    log(f"Physical: London price source = {out['london_src']}")
    return {"physical": out}


# ---------------------------------------------------------------- gold price (hourly)
def yahoo_chart(symbol, rng, interval, period=None, ohlc=False):
    errors = []
    span = f"period1={period[0]}&period2={period[1]}" if period else f"range={rng}"
    for host in ("query1", "query2"):
        url = f"https://{host}.finance.yahoo.com/v8/finance/chart/{symbol}?{span}&interval={interval}"
        try:
            res = browser_get(url, headers={"Accept": "application/json"}).json()["chart"]["result"][0]
            q = res["indicators"]["quote"][0]
            if ohlc:
                return res.get("meta", {}), [(t, float(o or c), float(h), float(lo), float(c)) for t, o, h, lo, c in
                                             zip(res["timestamp"], q["open"], q["high"], q["low"], q["close"]) if c and h and lo]
            return res.get("meta", {}), [(t, float(c)) for t, c in zip(res["timestamp"], q["close"]) if c]
        except Exception as e:
            errors.append(f"{host}: {str(e)[:80]}")
    raise RuntimeError(f"Yahoo {symbol} {interval}: " + " | ".join(errors))


# ---------------------------------------------------------------- Volume Profile وTPO من شموع GC كل 5 دقائق (Yahoo)
# Yahoo يعطي شموع 5 دقائق لآخر 60 يومًا فقط، فنحفظها في data/gc_5m.csv ونضيف إليها كل يوم: السجل يطول مع الوقت.
# Volume Profile تقريبي: حجم كل شمعة يُوزَّع بالتساوي على أسعار مداها، لا من الصفقات نفسها (تلك تحتاج بيانات tick).
GC_5M = os.path.join("data", "gc_5m.csv")
VP_BIN = 1.0                 # عرض خانة السعر بالدولار
VP_VA = 0.70                 # منطقة القيمة: 70٪ من الحجم حول POC
RTH = ((8, 20), (13, 30))    # جلسة COMEX النهارية بتوقيت نيويورك: منها يُبنى TPO والـ single prints


def yahoo_5m(symbol="GC=F", rng="60d"):
    errors = []
    for host in ("query1", "query2"):
        url = f"https://{host}.finance.yahoo.com/v8/finance/chart/{symbol}?range={rng}&interval=5m"
        try:
            res = browser_get(url, headers={"Accept": "application/json"}).json()["chart"]["result"][0]
            q = res["indicators"]["quote"][0]
            return [(int(t), float(o), float(h), float(lo), float(c), int(v or 0))
                    for t, o, h, lo, c, v in zip(res["timestamp"], q["open"], q["high"], q["low"], q["close"], q["volume"])
                    if c and h and lo and o]
        except Exception as e:
            errors.append(f"{host}: {str(e)[:80]}")
    raise RuntimeError(f"Yahoo {symbol} 5m: " + " | ".join(errors))


def _load_5m():
    out = {}
    try:
        with open(GC_5M, encoding="utf-8") as f:
            for row in csv.reader(f):
                if row and row[0].isdigit():
                    out[int(row[0])] = (int(row[0]), *map(float, row[1:5]), int(float(row[5])))
    except OSError:
        pass
    return out


def _save_5m(bars):
    folder = os.path.dirname(GC_5M)
    os.makedirs(folder, exist_ok=True)
    with open(GC_5M, "w", encoding="utf-8", newline="") as f:
        w = csv.writer(f)
        w.writerow(["ts", "open", "high", "low", "close", "volume"])
        for b in sorted(bars.values()):
            w.writerow([b[0], f"{b[1]:.1f}", f"{b[2]:.1f}", f"{b[3]:.1f}", f"{b[4]:.1f}", b[5]])


def _gc_session(ts):
    """جلسة GC تبدأ 18:00 نيويورك وتنتهي 17:00 في اليوم التالي، وتُنسب إلى يوم انتهائها."""
    ny = dt.datetime.fromtimestamp(ts, dt.timezone.utc).astimezone(NEW_YORK)
    return (ny + dt.timedelta(hours=6)).date().isoformat(), ny


def volume_profile(bars):
    """POC وVAH وVAL من شموع تُوزَّع أحجامها على مداها بخانات VP_BIN."""
    vol = {}
    for _, o, h, lo, c, v in bars:
        if v <= 0:
            continue
        a, b = int(math.floor(lo / VP_BIN)), int(math.floor(h / VP_BIN))
        share = v / (b - a + 1)
        for k in range(a, b + 1):
            vol[k] = vol.get(k, 0.0) + share
    if not vol:
        return None
    total = sum(vol.values())
    keys = sorted(vol)
    mid = (keys[0] + keys[-1]) / 2
    poc = max(keys, key=lambda k: (vol[k], -abs(k - mid)))
    lo_k = hi_k = poc
    acc = vol[poc]
    while acc < VP_VA * total and (lo_k > keys[0] or hi_k < keys[-1]):
        up = vol.get(hi_k + 1, 0.0) + vol.get(hi_k + 2, 0.0) if hi_k < keys[-1] else -1
        dn = vol.get(lo_k - 1, 0.0) + vol.get(lo_k - 2, 0.0) if lo_k > keys[0] else -1
        if up >= dn:
            for k in (hi_k + 1, hi_k + 2):
                if k <= keys[-1]:
                    acc += vol.get(k, 0.0)
                    hi_k = k
        else:
            for k in (lo_k - 1, lo_k - 2):
                if k >= keys[0]:
                    acc += vol.get(k, 0.0)
                    lo_k = k
    c = lambda k: round((k + 0.5) * VP_BIN, 1)
    return {"poc": c(poc), "vah": round((hi_k + 1) * VP_BIN, 1), "val": round(lo_k * VP_BIN, 1),
            "volume": int(total), "high": round((keys[-1] + 1) * VP_BIN, 1), "low": round(keys[0] * VP_BIN, 1)}


def single_prints(rth_bars, min_bins=3):
    """TPO من فترات 30 دقيقة في الجلسة النهارية: أسعار لمستها فترة واحدة فقط، في وسط المدى لا عند طرفيه (تلك ذيول)."""
    periods = {}
    for b in rth_bars:
        periods.setdefault(b[0] // 1800, []).append(b)
    count = {}
    for ps in periods.values():
        lo, h = min(x[3] for x in ps), max(x[2] for x in ps)
        for k in range(int(math.floor(lo / VP_BIN)), int(math.floor(h / VP_BIN)) + 1):
            count[k] = count.get(k, 0) + 1
    if len(periods) < 4 or not count:
        return []
    keys = sorted(count)
    runs, cur = [], []
    for k in keys:
        if count[k] == 1 and (not cur or k == cur[-1] + 1):
            cur.append(k)
        else:
            if len(cur) >= min_bins:
                runs.append(cur)
            cur = [k] if count[k] == 1 else []
    if len(cur) >= min_bins:
        runs.append(cur)
    inner = [r for r in runs if r[0] > keys[0] and r[-1] < keys[-1]]       # الذيول عند الطرفين ليست single prints
    inner.sort(key=len, reverse=True)
    return [{"lo": round(r[0] * VP_BIN, 1), "hi": round((r[-1] + 1) * VP_BIN, 1)} for r in inner[:2]]


def _gc_open_session(now):
    """الجلسة التي لم تنتهِ بعد: جلسة اليوم D تنتهي 17:00 نيويورك، فمن تلك اللحظة تُعدّ مكتملة (كما في _session_done)."""
    return (now.astimezone(NEW_YORK) + dt.timedelta(hours=7)).date().isoformat()


def _last_closed_session(now):
    """آخر جلسة GC انتهت (17:00 نيويورك) قبل اللحظة now، متجاوزة السبت والأحد وأيام CME بلا تاريخ تداول."""
    ny = now.astimezone(NEW_YORK)
    d = ny.date() if (ny.hour, ny.minute) >= (17, 0) else ny.date() - dt.timedelta(days=1)
    while not is_session(d, "cme"):
        d -= dt.timedelta(days=1)
    return d.isoformat()


def fetch_vp(now=None):
    now = now or dt.datetime.now(dt.timezone.utc)
    stored = _load_5m()
    new = yahoo_5m()
    for b in new:
        stored[b[0]] = b
    _save_5m(stored)
    by_sess, rth = {}, {}
    for b in stored.values():
        s, ny = _gc_session(b[0])
        by_sess.setdefault(s, []).append(b)
        if RTH[0] <= (ny.hour, ny.minute) < RTH[1]:
            rth.setdefault(s, []).append(b)
    today = _gc_open_session(now)
    done = sorted(s for s in by_sess if s < today and not _weekend(s) and len(by_sess[s]) >= 120)
    if not done:
        raise RuntimeError("VP: no complete GC session in the 5-minute bars")
    sessions = []
    for s in done[-10:]:
        p = volume_profile(by_sess[s])
        if p:
            sessions.append({"session": s, **p, "singles": single_prints(rth.get(s, []))})
    last = dt.date.fromisoformat(done[-1])
    wk_end = last if last.weekday() >= 4 else last - dt.timedelta(days=last.weekday() + 3)
    wk = [b for s in done if wk_end - dt.timedelta(days=6) <= dt.date.fromisoformat(s) <= wk_end for b in by_sess[s]]
    week = volume_profile(wk) if wk else None
    log(f"VP ok: {len(stored)} bars stored ({len(new)} fetched), last session {done[-1]}")
    return {"vp": {"asof": now.replace(microsecond=0).isoformat(), "sessions": sessions,
                   "week": {"end": wk_end.isoformat(), **week} if week else None,
                   "bars_stored": len(stored), "first_bar": min(stored), "method": "approx-5m"}}



def _weekend(day):
    """جلسة GC التي تفتح مساء الأحد تخص الاثنين؛ Yahoo يؤرّخها أحيانًا بالأحد فتظهر جلسة وهمية قصيرة."""
    return dt.date.fromisoformat(day).weekday() >= 5


def _day(t):
    return dt.datetime.fromtimestamp(t, dt.timezone.utc).date().isoformat()


def yahoo_daily(symbol, start):
    """إغلاقات يومية فعلية من تاريخ معيّن: range الطويل يعيد نقاطًا شهرية، فنطلب الفترة بتواريخ صريحة على دفعات."""
    a0 = int(dt.datetime.combine(start, dt.time(), dt.timezone.utc).timestamp())
    end = int(dt.datetime.now(dt.timezone.utc).timestamp())
    out = {}
    for a in range(a0, end, 1500 * 86400):
        _, rows = yahoo_chart(symbol, None, "1d", (a, min(a + 1500 * 86400, end)))
        out.update((_day(t), round(c, 3)) for t, c in rows)
    return out


def fetch_prices():
    """سعر الذهب (عقود COMEX الأقرب GC=F): إغلاقات يومية منذ 2008، وأسعار الساعة لآخر 5 أيام."""
    stored = load(PRICES_OUT, {})
    d = dict(stored.get("daily") or [])
    meta, bars = yahoo_chart("GC=F", "1mo", "1d", ohlc=True)
    recent = [(t, c) for t, _, _, _, c in bars]
    # أعلى وأدنى كل جلسة (لخريطة المستويات في فلتر الاتجاه): آخر 60 جلسة
    ohlc = {r[0]: r for r in stored.get("ohlc") or []}
    ohlc.update((_day(t), [_day(t), round(o, 2), round(h, 2), round(lo, 2), round(c, 2)]) for t, o, h, lo, c in bars)
    # range=max يعيد نقطة شهرية واحدة لا إغلاقات يومية، فنعيد بناء السجل مرة واحدة بفترات صريحة
    if sum(1 for k in d if k >= START_DAY_PRICES) < 3000:
        full = {}
        try:
            full = {k: round(v, 2) for k, v in yahoo_daily("GC=F", dt.date(2008, 1, 1)).items()}
        except Exception as e:
            log("daily price backfill failed:", _err(e))
        if len(full) >= 3000:
            d = full
            log(f"daily price history rebuilt: {len(full)} closes")
        elif full:
            log(f"daily price backfill returned only {len(full)} points; keeping the stored history")
    for t, c in recent:
        d[_day(t)] = round(c, 2)
    d = {k: v for k, v in d.items() if k >= START_DAY_PRICES and not _weekend(k)}
    ohlc = {k: v for k, v in ohlc.items() if not _weekend(k)}
    try:
        _, hourly = yahoo_chart("GC=F", "5d", "60m")
        h = [[dt.datetime.fromtimestamp(t, dt.timezone.utc).replace(microsecond=0).isoformat(), round(c, 2)] for t, c in hourly]
    except Exception as e:
        log("hourly prices failed:", e)
        h = (load(PRICES_OUT, {}).get("hourly") or [])
    price = meta.get("regularMarketPrice") or (h[-1][1] if h else None)
    ptime = meta.get("regularMarketTime")
    last = {"price": round(float(price), 2) if price else None,
            "time": dt.datetime.fromtimestamp(ptime, dt.timezone.utc).isoformat() if ptime else (h[-1][0] if h else None),
            # الإغلاق السابق = إغلاق الجلسة التي قبل الجلسة الأخيرة (chartPreviousClose يخص بداية النطاق، لا أمس)
            "prev_close": round(recent[-2][1], 2) if len(recent) > 1 else None}
    out = {"symbol": "GC=F", "updated_utc": dt.datetime.now(dt.timezone.utc).replace(microsecond=0).isoformat(),
           "last": last, "daily": sorted([k, v] for k, v in d.items()), "hourly": h[-150:],
           "ohlc": [ohlc[k] for k in sorted(ohlc)][-60:]}
    problems = series_issues("gold price", out["daily"], 300, 20000, jump=0.08, max_gap=5, tail=60)
    if last["price"] and last["prev_close"] and abs(last["price"] / last["prev_close"] - 1) > 0.08:
        problems.append(f"gold price: {(last['price'] / last['prev_close'] - 1) * 100:+.1f}% vs previous close")
    if problems:
        raise RuntimeError("data check: " + "; ".join(problems))
    save(PRICES_OUT, out)
    log(f"price ok: at {last['time']} ({len(d)} daily closes, {len(h)} hourly)")
    return {}


# ---------------------------------------------------------------- macro drivers: real yield, nominal yield, breakeven, dollar
FRED_CSV = "https://fred.stlouisfed.org/graph/fredgraph.csv?id={}&cosd={}"
MACRO_FRED = {"real10": "DFII10", "nom10": "DGS10", "be10": "T10YIE", "vix": "VIXCLS",
              "fedu": "DFEDTARU", "effr": "DFF", "y2": "DGS2", "cpi": "CPIAUCSL", "core": "CPILFESL"}
MACRO_LONG = ("real10", "vix", "fedu", "effr", "y2")       # سجل منذ 2008 للاختبار التاريخي والرسوم الطويلة
MACRO_MONTHLY = ("cpi", "core")                           # CPI شهري: نجلبه منذ 2007 لنحسب التغير السنوي منذ 2008
MACRO_SHOW = "2018-01-01"                       # ما يُعرض في الصفحة؛ الاختبار التاريخي يستخدم السجل منذ 2008


def fred_series(sid, start=MACRO_SHOW):
    content = browser_get(FRED_CSV.format(sid, start), headers={"Accept": "text/csv"}).content.decode("utf-8", "replace")
    rows = []
    for line in content.splitlines()[1:]:
        day, _, v = line.partition(",")
        try:
            rows.append([day.strip(), round(float(v), 3)])
        except ValueError:
            pass                                    # "." = يوم عطلة بلا قيمة
    if len(rows) < 200:
        raise RuntimeError(f"FRED {sid}: only {len(rows)} rows")
    return rows


def fetch_macro():
    """محرّكات الذهب الكبرى: العائد الحقيقي 10 سنوات (TIPS)، والاسمي، والتضخم المتوقع، ومؤشر VIX (FRED)،
    ومؤشر الدولار DXY وعقود Nasdaq 100 (NQ) من Yahoo. ومنها مراقب البيع القسري."""
    full, errors = {}, []
    for key, sid in MACRO_FRED.items():
        try:
            full[key] = fred_series(sid, "2007-01-01" if key in MACRO_MONTHLY else "2008-01-01" if key in MACRO_LONG else MACRO_SHOW)
        except Exception as e:
            errors.append(f"{sid}: {str(e)[:90]}")
    for key, sym, start in (("dxy", "DX-Y.NYB", dt.date(2018, 1, 1)), ("nq", "NQ=F", dt.date(2008, 1, 1))):
        try:
            full[key] = sorted([k, round(v, 3)] for k, v in yahoo_daily(sym, start).items())
        except Exception as e:
            errors.append(f"{sym}: {str(e)[:90]}")
    if "real10" not in full:
        raise RuntimeError("macro: " + " | ".join(errors))
    out = {k: [r for r in v if r[0] >= MACRO_SHOW] for k, v in full.items() if k not in MACRO_MONTHLY + ("fedu", "effr", "y2")}
    try:
        out["fed"] = fed_inflation(full)
    except Exception as e:
        log("fed/CPI block FAILED:", _err(e))
    if errors:
        log("macro partial:", " | ".join(errors))
        prev = load(OUT, {}).get("macro") or {}
        out = {**{k: v for k, v in prev.items() if k not in out}, **out}
    res = {"macro": out}
    try:
        res["liquidation"] = liquidation_monitor(full)
    except Exception as e:
        log("liquidation monitor FAILED:", _err(e))
    return res


def _monthly(rows):
    """آخر قيمة لكل شهر من سلسلة يومية."""
    m = {}
    for d, v in rows:
        m[d[:7]] = v
    return m


def fed_inflation(m):
    """الفيدرالي والتضخم: سعر الفائدة (الحد الأعلى DFEDTARU والفعلي DFF)، وعائد السنتين ناقص الفعلي كإشارة مبكرة
    لما يسعّره السوق، وCPI الكلي والأساسي سنويًا وآخر 3 أشهر سنويًا (تسارع أو تباطؤ)، والفائدة الحقيقية للفيدرالي."""
    cpi, core = m.get("cpi") or [], m.get("core") or []
    if len(cpi) < 30 or not m.get("effr"):
        raise RuntimeError("not enough CPI / Fed data")
    def yoy(rows):
        v = {r[0][:7]: r[1] for r in rows}
        out = []
        for d, x in rows:
            y0 = f"{int(d[:4]) - 1}{d[4:7]}"
            if y0 in v:
                out.append([d[:7], round((x / v[y0] - 1) * 100, 2)])
        return out
    def ann3(rows):
        return round(((rows[-1][1] / rows[-4][1]) ** 4 - 1) * 100, 2) if len(rows) > 4 else None
    cy, ky = yoy(cpi), yoy(core)
    effr = _monthly(m["effr"]); fedu = _monthly(m.get("fedu") or []); y2 = _monthly(m.get("y2") or [])
    months = sorted(effr)
    hist = []
    for mo in months:
        if mo < "2008-01":
            continue
        c = next((x[1] for x in cy if x[0] == mo), None)
        hist.append([mo, fedu.get(mo), effr[mo], y2.get(mo), c, round(effr[mo] - c, 2) if c is not None else None])
    last_effr, last_y2 = m["effr"][-1], (m.get("y2") or [[None, None]])[-1]
    spread = round(last_y2[1] - last_effr[1], 2) if last_y2[1] is not None else None
    fedu_rows = m.get("fedu") or []
    change = next(({"date": fedu_rows[i][0], "from": fedu_rows[i - 1][1], "to": fedu_rows[i][1]}
                   for i in range(len(fedu_rows) - 1, 0, -1) if fedu_rows[i][1] != fedu_rows[i - 1][1]), None)
    return {"fed_upper": fedu_rows[-1] if fedu_rows else None, "effr": last_effr, "y2": last_y2, "y2_minus_effr": spread,
            "last_fed_change": change,
            "cpi": {"month": cy[-1][0], "yoy": cy[-1][1], "mom": round((cpi[-1][1] / cpi[-2][1] - 1) * 100, 2), "ann3m": ann3(cpi),
                    "yoy_prev": cy[-2][1]},
            "core": {"month": ky[-1][0], "yoy": ky[-1][1], "mom": round((core[-1][1] / core[-2][1] - 1) * 100, 2), "ann3m": ann3(core),
                     "yoy_prev": ky[-2][1]},
            "real_fed": round(last_effr[1] - cy[-1][1], 2),
            "history": hist}            # [شهر، الحد الأعلى، الفعلي، عائد السنتين، CPI سنوي، فائدة حقيقية]


# ---------------------------------------------------------------- trend & base rates (for the AI report's calibration)
def trend_and_base_rates():
    """اتجاه الذهب: البعد عن متوسطات 20 و50 و200 جلسة، والبعد عن أعلى سعر في سنة، وأيام الهبوط المتتالية، والتقلب الفعلي.
    والنسب التاريخية منذ 2008 لنتيجة 10 جلسات (صعود/عرضي/هبوط ±2٪) في كل الأيام وفي الأيام المشابهة لليوم."""
    rows = [r for r in (load(PRICES_OUT, {}).get("daily") or []) if r[0] >= "2008-01-01"]
    if len(rows) < 400:
        return None
    px = [r[1] for r in rows]
    ma = lambda n, i: sum(px[i - n + 1:i + 1]) / n
    lr = [math.log(px[i] / px[i - 1]) for i in range(1, len(px))]
    vol = lambda i, n=20: statistics.pstdev(lr[i - n:i]) * math.sqrt(252) * 100
    i = len(px) - 1
    streak = 0
    while streak < i and px[i - streak] < px[i - streak - 1]:
        streak += 1
    hi = max(px[-252:])
    now = {"date": rows[-1][0], "price": px[-1], "vs_ma20_pct": round((px[i] / ma(20, i) - 1) * 100, 2),
           "vs_ma50_pct": round((px[i] / ma(50, i) - 1) * 100, 2), "vs_ma200_pct": round((px[i] / ma(200, i) - 1) * 100, 2),
           "from_52w_high_pct": round((px[i] / hi - 1) * 100, 2), "down_days_in_a_row": streak,
           "ret_1w_pct": round((px[i] / px[i - 5] - 1) * 100, 2), "ret_1m_pct": round((px[i] / px[i - 21] - 1) * 100, 2),
           "ret_3m_pct": round((px[i] / px[i - 63] - 1) * 100, 2), "realized_vol_20d_pct": round(vol(i), 1)}
    wk = lambda j: px[j] / px[j - 5] - 1
    bucket = lambda r: "≤-4%" if r <= -0.04 else "-4..-2%" if r <= -0.02 else "-2..+2%" if r < 0.02 else "+2..+4%" if r < 0.04 else "≥+4%"
    groups = {"all_days": lambda j: True,
              f"week_return_{bucket(wk(i))}": lambda j: bucket(wk(j)) == bucket(wk(i)),
              "same_side_of_ma200": lambda j: (px[j] > ma(200, j)) == (px[i] > ma(200, i)),
              "same_week_bucket_and_ma200_side": lambda j: bucket(wk(j)) == bucket(wk(i)) and (px[j] > ma(200, j)) == (px[i] > ma(200, i))}
    base = {}
    for name, f in groups.items():
        c = {"up": 0, "flat": 0, "down": 0}
        for j in range(200, len(px) - 10):
            if f(j):
                r = px[j + 10] / px[j] - 1
                c["up" if r > 0.02 else "down" if r < -0.02 else "flat"] += 1
        n = sum(c.values())
        if n:
            base[name] = {**{k: round(v / n * 100) for k, v in c.items()}, "n": n}
    return {"now": now, "base_rates_10_sessions": base,
            "note": "outcome after 10 sessions (≈14 calendar days): up > +2%, down < −2%, flat otherwise; COMEX GC since 2008"}


# ---------------------------------------------------------------- forced-selling (margin liquidation) monitor
LIQ = {"gold3d": -2.5, "nq3d": -3.0, "vix": 25.0, "vix3d": 25.0, "real3d": 0.05}


def liquidation_monitor(m):
    """هل هبوط الذهب يشبه بيعًا قسريًا لتغطية Margin في أصول أخرى؟ أربعة شروط في آخر 3 جلسات:
    الذهب −2.5٪ أو أكثر، و NQ −3٪ أو أكثر، و VIX فوق 25 أو ارتفع 25٪، والعائد الحقيقي لم يرتفع أكثر من 5bp
    (أي أن الهبوط لا يفسّره المحرّك المعتاد). ثم نقيس ما فعله الذهب بعد كل حالة مشابهة منذ 2008."""
    gold = [r for r in (load(PRICES_OUT, {}).get("daily") or []) if r[0] >= "2008-01-01"]
    nq, vix, real = dict(m.get("nq") or []), m.get("vix") or [], m.get("real10") or []
    if len(gold) < 300 or len(nq) < 300 or len(vix) < 300:
        raise RuntimeError("not enough history")
    vd, vv = [r[0] for r in vix], [r[1] for r in vix]
    rd, rv = [r[0] for r in real], [r[1] for r in real]
    at = lambda ds, vs, d: vs[bisect.bisect_right(ds, d) - 1] if bisect.bisect_right(ds, d) else None
    days = [r[0] for r in gold if r[0] in nq]
    g = dict(gold)
    def state(i):
        d, d0 = days[i], days[i - 3]
        v, v0, r1, r0 = at(vd, vv, d), at(vd, vv, d0), at(rd, rv, d), at(rd, rv, d0)
        x = {"date": d, "gold3d": round((g[d] / g[d0] - 1) * 100, 2), "nq3d": round((nq[d] / nq[d0] - 1) * 100, 2),
             "vix": v, "vix3d": round((v / v0 - 1) * 100, 1) if v and v0 else None,
             "real3d": round(r1 - r0, 3) if r1 is not None and r0 is not None else None}
        x["met"] = {"gold": x["gold3d"] <= LIQ["gold3d"], "nq": x["nq3d"] <= LIQ["nq3d"],
                    "vix": bool(v and (v >= LIQ["vix"] or (x["vix3d"] or 0) >= LIQ["vix3d"])),
                    "real": x["real3d"] is not None and x["real3d"] <= LIQ["real3d"]}
        return x
    episodes, last_sig = [], -99
    for i in range(3, len(days)):
        x = state(i)
        if all(x["met"].values()):
            if i - last_sig > 10:                          # حالة جديدة إن مرّ أكثر من 10 جلسات على السابقة
                fwd = {n: round((g[days[i + n]] / g[x["date"]] - 1) * 100, 2) if i + n < len(days) else None for n in (5, 10, 20)}
                pre = g[days[i - 3]]
                rec = next((k for k in range(1, 21) if i + k < len(days) and g[days[i + k]] >= pre), None)
                episodes.append({**{k: x[k] for k in ("date", "gold3d", "nq3d", "vix", "real3d")},
                                 "fwd5": fwd[5], "fwd10": fwd[10], "fwd20": fwd[20], "recovered_in": rec})
            last_sig = i
    done = [e for e in episodes if e["fwd20"] is not None]
    summ = {"n": len(episodes)}
    if done:
        f10, f20 = sorted(e["fwd10"] for e in done), sorted(e["fwd20"] for e in done)
        summ.update(up10=round(sum(v > 0 for v in f10) / len(f10) * 100), up20=round(sum(v > 0 for v in f20) / len(f20) * 100),
                    med10=f10[len(f10) // 2], med20=f20[len(f20) // 2],
                    recovered20=round(sum(e["recovered_in"] is not None for e in done) / len(done) * 100), scored=len(done))
    today = state(len(days) - 1)
    today["score"] = sum(today["met"].values())
    return {"today": today, "episodes": episodes[-25:], "summary": summ, "params": LIQ, "since": days[0]}


# ---------------------------------------------------------------- direction filter: tested rules only
# اختبار تاريخي (2008–2026، 45 عاملًا × 4 آفاق): لا عامل يتنبأ باتجاه الجلسة التالية بدقة تُذكر، إلا قاعدة واحدة ثابتة
# عبر الحقب: يوم هابط والسعر فوق MA200 → الجلسة التالية صاعدة ~57٪. أما حجم الحركة فقابل للتنبؤ (تقلّب 20 جلسة).
# لذلك يعطي الفلتر: النظام، والميزة الإحصائية إن وُجدت، ونطاقات σ، وخريطة المستويات، ومستوى الإبطال، ويُقيَّم يوميًا.
FILTER_LOG = os.path.join("data", "filter_log.json")
NEW_YORK = ZoneInfo("America/New_York")
FILTER_BANDS = (1.0, 1.5, 2.0)
FILTER_ERAS = (("2008-01-01", "2019-12-31"), ("2020-01-01", "2099-12-31"))
FILTER_SWING = (5, 10)                      # نطاقات السوينغ: أسبوع وأسبوعان
LV_GROUPS = {"gex": ("zero_gamma", "call_wall", "put_wall", "put_2", "put_3", "call_2", "call_3"),
             "sigma": ("+1s", "-1s", "+1.5s", "-1.5s", "+2s", "-2s"), "prior": ("pdh", "pdl", "pwh", "pwl"),
             "ma": ("ma50", "ma200"), "vp": ("vp_poc", "vp_vah", "vp_val", "wk_poc", "sp")}
SCORECARD = os.path.join("data", "scorecard.json")


def _session_done(day, now=None):
    """جلسة GC بتاريخ معيّن تنتهي 17:00 بتوقيت نيويورك؛ قبلها يكون آخر سطر يومي سعرًا جاريًا لا إغلاقًا."""
    now = now or dt.datetime.now(dt.timezone.utc)
    return now >= dt.datetime.combine(dt.date.fromisoformat(day), dt.time(17, 0), NEW_YORK)


def _pct(xs):
    return round(sum(xs) / len(xs) * 100, 1) if xs else None


def direction_filter(d, now=None):
    P = load(PRICES_OUT, {})
    rows = [r for r in P.get("daily") or [] if r[1] and not _weekend(r[0])]
    if rows and not _session_done(rows[-1][0], now):
        rows = rows[:-1]
    if len(rows) < 600:
        raise RuntimeError("not enough price history")
    days, px = [r[0] for r in rows], [r[1] for r in rows]
    n = len(px)
    lr = [0.0] + [math.log(px[i] / px[i - 1]) for i in range(1, n)]
    cs = [0.0]
    for v in px:
        cs.append(cs[-1] + v)
    ma = lambda i, w: (cs[i + 1] - cs[i + 1 - w]) / w if i + 1 >= w else None
    vol = [None] * n
    for i in range(20, n):
        vol[i] = statistics.stdev(lr[i - 19:i + 1])
    feat = lambda i: (lr[i] < 0, px[i] > ma(i, 200))
    # إحصاءات تاريخية تُعاد حسابها كل يوم (لا أرقام مكتوبة باليد)
    buckets, cover, base = {}, {k: [] for k in FILTER_BANDS}, []
    # لكل حقبة: نتيجة القاعدة، ونسبة الصعود في كل جلسات الحقبة نفسها (الدليل 2.1: الميزة تُقاس بها لا بـ 50%)
    eras = [{"from": a[:4], "n": 0, "up1": [], "up10": [], "all1": [], "all10": []} for a, _ in FILTER_ERAS]
    reg10, swing_cov, stage_h = {}, {h: [] for h in FILTER_SWING}, {}
    stage_at = lambda i: sum(px[i] > ma(i, w) for w in (20, 50, 200))
    regime_at = lambda i: ("up" if px[i] > ma(i, 200) and px[i] > px[i - 120] else
                           "down" if px[i] < ma(i, 200) and px[i] < px[i - 120] else "mixed")
    for i in range(250, n - 1):
        dn, above = feat(i)
        if i + 10 < n:
            reg10.setdefault(regime_at(i), []).append(px[i + 10] > px[i])
            sh = stage_h.setdefault(stage_at(i), {"up5": [], "up10": []})
            sh["up5"].append(px[i + 5] > px[i])
            sh["up10"].append(px[i + 10] > px[i])
        for h in FILTER_SWING:
            if i + h < n:
                swing_cov[h].append(abs(math.log(px[i + h] / px[i])) <= vol[i] * math.sqrt(h))
        nx = lr[i + 1]
        b = buckets.setdefault(("down" if dn else "up") + "_" + ("above" if above else "below"), {"up1": [], "up5": []})
        b["up1"].append(nx > 0)
        if i + 5 < n:
            b["up5"].append(px[i + 5] > px[i])
        base.append(nx > 0)
        for k in FILTER_BANDS:
            cover[k].append(abs(nx) <= k * vol[i])
        for e, (a, z) in zip(eras, FILTER_ERAS):
            if a <= days[i] <= z:
                e["all1"].append(nx > 0)
                if i + 10 < n:
                    e["all10"].append(px[i + 10] > px[i])
                if dn and above:
                    e["up1"].append(nx > 0)
                    if i + 10 < n:
                        e["up10"].append(px[i + 10] > px[i])
    stats = {k: {"n": len(v["up1"]), "up1": _pct(v["up1"]), "up5": _pct(v["up5"])} for k, v in buckets.items()}
    eras = [{"from": e["from"], "n": len(e["up1"]), "up1": _pct(e["up1"]), "up10": _pct(e["up10"]), "n10": len(e["up10"]),
             "base_n": len(e["all1"]), "base_up1": _pct(e["all1"]), "base_n10": len(e["all10"]), "base_up10": _pct(e["all10"])}
            for e in eras]
    i = n - 1
    c, m200, m50, sig = px[i], ma(i, 200), ma(i, 50), vol[i]
    mom120 = math.log(c / px[i - 120]) * 100
    dn, above = feat(i)
    regime = "up" if above and mom120 > 0 else "down" if not above and mom120 < 0 else "mixed"
    signal = "long_edge" if dn and above else "none"
    su = c * sig
    bands = [{"k": k, "lo": round(c - k * su, 1), "hi": round(c + k * su, 1), "cover": _pct(cover[k])} for k in FILTER_BANDS]
    levels = [{"id": "close", "v": round(c, 1)}, {"id": "ma200", "v": round(m200, 1)}, {"id": "ma50", "v": round(m50, 1)}]
    for b in bands:
        levels += [{"id": f"+{b['k']:g}s", "v": b["hi"]}, {"id": f"-{b['k']:g}s", "v": b["lo"]}]
    bars = {r[0]: r for r in P.get("ohlc") or [] if not _weekend(r[0])}
    if days[i] in bars:
        levels += [{"id": "pdh", "v": bars[days[i]][2]}, {"id": "pdl", "v": bars[days[i]][3]}]
    # الأسبوع السابق = آخر أسبوع اكتمل (إن كان آخر إغلاق جمعة فهو أسبوعه)
    di = dt.date.fromisoformat(days[i])
    wk_end = di if di.weekday() >= 4 else di - dt.timedelta(days=di.weekday() + 3)
    wk = [r for k, r in bars.items() if wk_end - dt.timedelta(days=6) <= dt.date.fromisoformat(k) <= wk_end]
    if len(wk) >= 3:
        levels += [{"id": "pwh", "v": max(r[2] for r in wk)}, {"id": "pwl", "v": min(r[3] for r in wk)}]
    vp = d.get("vp") or {}
    ses = {s["session"]: s for s in vp.get("sessions") or []}
    if days[i] in ses:
        s = ses[days[i]]
        levels += [{"id": "vp_poc", "v": s["poc"]}, {"id": "vp_vah", "v": s["vah"]}, {"id": "vp_val", "v": s["val"]}]
        if s.get("singles"):
            sp = s["singles"][0]
            levels += [{"id": "sp", "v": round((sp["lo"] + sp["hi"]) / 2, 1), "lo": sp["lo"], "hi": sp["hi"]}]
    if (vp.get("week") or {}).get("end") and vp["week"]["end"] <= days[i]:
        levels += [{"id": "wk_poc", "v": vp["week"]["poc"]}]
    g, gex = d.get("gex") or {}, None
    if g.get("gc_ratio") and g.get("spot") and (g.get("zero_all") or g.get("total_m") is not None):
        r = g["gc_ratio"]
        lv = g.get("live") or {}
        # Tradytics لا يعطي Zero Gamma إلا قرب السعر (±5%): بدونه يُقرأ النظام من إشارة Net GEX عند السعر
        snap = g.get("total_m")
        gex = {"regime": lv.get("regime") or (None if snap is None else "positive" if snap > 0 else "negative" if snap < 0 else "neutral"),
               "total_m": lv["total_m"] if lv.get("total_m") is not None else g.get("total_m"),
               "basis": "live" if lv.get("regime") else "snapshot", "live_utc": lv.get("utc"), "price_gc": lv.get("price_gc"),
               "asof": g.get("asof"), "market": g.get("market") or gex_market(g), "snapshot_total_m": g.get("total_m"),
               "zero": round(g["zero_all"] * r, 1) if g.get("zero_all") else None, "call_wall": round((g.get("call_wall") or 0) * r, 1) or None,
               "put_wall": round((g.get("put_wall") or 0) * r, 1) or None, **({"stale": g["stale"]} if g.get("stale") else {})}
        levels += [{"id": "zero_gamma", "v": gex["zero"]}] if gex["zero"] else []
        levels += [{"id": k, "v": gex[k], "k": g.get(k)} for k in ("call_wall", "put_wall") if gex[k]]
        # ثاني وثالث أكبر تركّز للـ Puts وللـ Calls (الجدار وحده يُخفي Strikes قريبة منه في الحجم)
        walls = {g.get("put_wall"), g.get("call_wall")}
        for side, col in (("put", 2), ("call", 1)):
            top = sorted((x for x in g.get("strikes") or [] if x[0] not in walls and (x[col] < 0 if side == "put" else x[col] > 0)),
                         key=lambda x: -abs(x[col]))[:2]
            levels += [{"id": f"{side}_{j}", "v": round(x[0] * r, 1), "k": x[0], "m": x[col]} for j, x in enumerate(top, 2)]
    if signal == "long_edge":
        inval = {"kind": "long_void_below", "v": round(max(m200, c - 2 * su), 1)}
    elif not above:
        inval = {"kind": "regime_up_above", "v": round(m200, 1)}
    else:
        inval = {"kind": "wait_down_close", "v": round(m200, 1)}
    cur = {"date": days[i], "close": round(c, 2), "signal": signal, "regime": regime, "above200": above,
           "sigma": round(sig * 100, 3), "z": round(lr[i] / vol[i - 1], 2) if vol[i - 1] else None,
           "gex": gex and gex["regime"], "zero": gex and gex["zero"],
           "levels": [[x["id"], x["v"]] for x in levels if x["id"] != "close"]}
    m20 = ma(i, 20)
    mas = {"ma20": m20, "ma50": m50, "ma200": m200}
    up_ = [(v, k) for k, v in mas.items() if v > c]
    dn_ = [(v, k) for k, v in mas.items() if v <= c]
    step = lambda x: x and {"id": x[1], "v": round(x[0], 1), "sig": round((x[0] - c) / su, 2) if su else None}
    stages = {"now": stage_at(i), "ma20": round(m20, 1), "above": {k: c > v for k, v in mas.items()},
              "up": step(min(up_) if up_ else None), "down": step(max(dn_) if dn_ else None),
              "hist": {str(k): {"n": len(v["up10"]), "up5": _pct(v["up5"]), "up10": _pct(v["up10"])}
                       for k, v in sorted(stage_h.items())}}
    swing = [{"days": h, "usd": round(su * math.sqrt(h), 1), "lo": round(c - su * math.sqrt(h), 1),
              "hi": round(c + su * math.sqrt(h), 1), "cover": _pct(swing_cov[h])} for h in FILTER_SWING]
    # لقطة GEX متوقفة (gex.stale، من 4 ديسمبر): مستوياتها تخرج من القائمة المعروضة والمناطق وسطر TradingView حتى تتجدد.
    # مدخل التقييم (cur.levels) لا يتغير: إخراجها من التقييم قرار لصاحب المنصة
    shown = [x for x in levels if not (g.get("stale") and x["id"] in LV_GROUPS["gex"])]
    return {"asof": days[i], "close": round(c, 2), "day_ret": round(lr[i] * 100, 2), "z": cur["z"],
            "ma200": round(m200, 1), "ma50": round(m50, 1), "mom120": round(mom120, 1), "above200": above,
            "regime": regime, "signal": signal, "bucket": ("down" if dn else "up") + "_" + ("above" if above else "below"),
            "sigma_pct": round(sig * 100, 2), "sigma_usd": round(su, 1), "bands": bands,
            "levels": sorted(shown, key=lambda x: -x["v"]), "gex": gex, "invalidation": inval, "stages": stages,
            "zones": level_zones(shown, c, su),
            "swing": swing, "regime_up10": {k: {"n": len(v), "up10": _pct(v)} for k, v in reg10.items()},
            "stats": {"buckets": stats, "base_up1": _pct(base), "base_n": len(base), "edge_eras": eras, "since": days[250]},
            "track": score_filter(cur, days, px, bars)}


TV_KEYS = {"zero_gamma": "ZG", "call_wall": "CW", "put_wall": "PW", "put_2": "P2", "put_3": "P3", "call_2": "C2",
           "call_3": "C3", "+1s": "U1", "-1s": "D1", "+1.5s": "U15", "-1.5s": "D15", "+2s": "U2", "-2s": "D2",
           "pdh": "PDH", "pdl": "PDL", "pwh": "PWH", "pwl": "PWL", "ma50": "MA50", "ma200": "MA200",
           "vp_poc": "POC", "vp_vah": "VAH", "vp_val": "VAL", "wk_poc": "WPOC", "sp": "SP"}


ZONE_WIDTH_SIGMA = 0.6                        # عرض نافذة منطقة التجمّع بـ σ
LV_WEIGHT = {"zero_gamma": 2, "call_wall": 2, "put_wall": 2, "pdh": 1.5, "pdl": 1.5, "pwh": 1.5, "pwl": 1.5,
             "ma50": 1.5, "ma200": 1.5}                       # الباقي (Strikes الثانوية ونطاقات σ) = 1


def level_zones(levels, close, su, max_zones=6):
    """مناطق التجمّع: نافذة عرضها 0.6σ تجمع أكبر وزن من المستويات المتقاربة، ثم تُحذف مستوياتها ونكرر.
    منطقة من نطاقات σ وحدها لا تُعدّ تجمّعًا، ومستوى منفرد لا يكون منطقة إلا إن كان Zero Gamma أو Wall."""
    pts = sorted((x["v"], x["id"]) for x in levels if x["id"] != "close")
    sig = set(LV_GROUPS["sigma"])
    W, pad, used, out = ZONE_WIDTH_SIGMA * su, 0.08 * su, set(), []
    while len(out) < max_zones:
        best = None
        for i, (p0, _) in enumerate(pts):
            if i in used:
                continue
            mem = []
            for j in range(i, len(pts)):
                if j in used or pts[j][0] - p0 > W:
                    break
                mem.append(j)
            ids = [pts[j][1] for j in mem]
            if all(k in sig for k in ids):
                continue
            score = sum(LV_WEIGHT.get(k, 1) for k in ids)
            if len(ids) < 2 and score < 2:
                continue
            key = (score, len(ids), -(pts[mem[-1]][0] - p0))
            if best is None or key > best[0]:
                best = (key, mem)
        if not best:
            break
        used.update(best[1])
        lo, hi = pts[best[1][0]][0] - pad, pts[best[1][-1]][0] + pad
        out.append({"lo": round(lo, 1), "hi": round(hi, 1), "score": best[0][0], "members": [pts[j][1] for j in best[1]],
                    "role": "support" if hi < close else "resistance" if lo > close else "pivot"})
    out.sort(key=lambda z: -z["hi"])
    for k, z in enumerate(out, 1):
        z["id"] = f"Z{k}"
    return out


ZONE_ANCHORS = ("call_wall", "put_wall", "zero_gamma")


def stable_zone_ids(df, state):
    """معرّفات ثابتة داخل الجلسة نفسها (asof نفسه): كل إعادة بناء كانت ترقّم Z1…Zn من جديد، فتتبدل المعرّفات حين
    تتغير مستويات GEX خلال اليوم، ويشير التقرير والنجمة والشارت إلى منطقة أخرى. المنطقة التي تتداخل مع منطقة محفوظة
    ترث معرّفها (الأكبر تداخلًا، واحد لواحد). ثم المرساة: منطقة بلا تطابق ترث معرّف منطقة محفوظة بلا تطابق تشترك معها
    في مرساة GEX نفسها (Call Wall أو Put Wall أو Zero Gamma)، واحد لواحد؛ عرض منطقة الجدار نحو 10 نقاط وStrike واحد
    في GLD نحو 11 نقطة على GC، فكل انتقال للجدار يعطي تداخلًا صفريًا. غير ذلك رقم لم يُستعمل قط في هذه الجلسة؛
    لا يُعاد معرّف متقاعد. النجمة مربوطة بالمعرّف فتتبعه. الترتيب بالسعر دائمًا، لا بالرقم. يُصفَّر حين يتغير asof."""
    zones, asof = df.get("zones") or [], df.get("asof")
    mem = state.get("zone_ids") or {}
    if mem.get("asof") != asof:
        mem = {"asof": asof, "zones": [], "used": []}
    old = mem.get("zones") or []
    pairs = sorted(((min(z["hi"], o["hi"]) - max(z["lo"], o["lo"]), i, j)
                    for i, z in enumerate(zones) for j, o in enumerate(old)), reverse=True)
    got, taken = {}, set()
    for ov, i, j in pairs:
        if ov <= 0:
            break
        if i in got or j in taken:
            continue
        got[i] = old[j]["id"]
        taken.add(j)
    anc = lambda z: {m for m in z.get("members") or [] if m in ZONE_ANCHORS}
    cand = sorted((-len(anc(z) & set(o.get("anchors") or [])), abs(z["lo"] + z["hi"] - o["lo"] - o["hi"]), i, j)
                  for i, z in enumerate(zones) if i not in got for j, o in enumerate(old) if j not in taken)
    for neg, _, i, j in cand:
        if neg == 0:
            break
        if i in got or j in taken:
            continue
        got[i] = old[j]["id"]
        taken.add(j)
        log(f"zone ids: {got[i]} kept by its GEX anchor ({'+'.join(sorted(anc(zones[i]) & set(old[j]['anchors'])))})")
    used = set(mem.get("used") or []) | {o["id"] for o in old}
    n = max([int(x[1:]) for x in used if x[1:].isdigit()] + [0])
    for i, z in enumerate(zones):
        if i in got:
            z["id"] = got[i]
        else:
            n += 1
            z["id"] = f"Z{n}"
        used.add(z["id"])
    mem["zones"] = [{"id": z["id"], "lo": z["lo"], "hi": z["hi"], "anchors": sorted(anc(z))} for z in zones]
    mem["used"] = sorted(used, key=lambda x: int(x[1:]) if x[1:].isdigit() else 0)
    state["zone_ids"] = mem
    return zones


# درجات المصادر: 1 رسمي (الناشر الأصلي للبيانات)، 2 وكالات وصحف مالية كبرى، 3 كل ما عداها (مواقع أسعار ومجمّعات ومدونات)
SOURCE_TIER1 = ("federalreserve.gov", "bls.gov", "bea.gov", "census.gov", "treasury.gov", "home.treasury.gov", "cftc.gov",
                "cmegroup.com", "sec.gov", "imf.org", "bis.org", "ecb.europa.eu", "bankofengland.co.uk", "pbc.gov.cn",
                "safe.gov.cn", "rbi.org.in", "nbp.pl", "tcmb.gov.tr", "cbr.ru", "boj.or.jp", "snb.ch", "gold.org",
                "lbma.org.uk", "sge.com.cn", "spdrgoldshares.com", "ishares.com", "fred.stlouisfed.org", "stlouisfed.org",
                "clevelandfed.org", "newyorkfed.org", "atlantafed.org", "dol.gov", "ism.org", "sca.isr.umich.edu")
SOURCE_TIER2 = ("reuters.com", "bloomberg.com", "wsj.com", "ft.com", "cnbc.com", "apnews.com", "marketwatch.com",
                "barrons.com", "nytimes.com", "economist.com", "nikkei.com", "asia.nikkei.com", "kitco.com", "mining.com",
                "scmp.com", "caixinglobal.com", "economictimes.indiatimes.com", "livemint.com", "business-standard.com",
                "theguardian.com", "bbc.com", "forexlive.com", "fxstreet.com", "investing.com", "finance.yahoo.com")


def source_tier(url):
    """درجة المصدر من نطاقه: 1 رسمي، 2 وكالة أو صحيفة مالية كبرى، 3 غير ذلك."""
    m = re.match(r"https?://([^/]+)", str(url or ""))
    host = (m.group(1).lower() if m else "").removeprefix("www.")
    for tier, doms in ((1, SOURCE_TIER1), (2, SOURCE_TIER2)):
        if any(host == d or host.endswith("." + d) for d in doms):
            return tier
    return 3 if host else None


URL_DATE = re.compile(r"(?<!\d)(20\d{2})[-/_]?(0[1-9]|1[0-2])[-/_]?(0[1-9]|[12]\d|3[01])")
MONTHS = ("january", "february", "march", "april", "may", "june", "july", "august", "september", "october",
          "november", "december")
SLUG_DATE = re.compile(r"(?:(" + "|".join(MONTHS) + r")[-_ ](\d{1,2})[-_ ,]+(20\d{2})|(\d{1,2})[-_ ](" + "|".join(MONTHS)
                       + r")[-_ ,]+(20\d{2}))", re.I)
REL_AGE = re.compile(r"(\d+)\s+(minute|hour|day|week)s?\s+ago", re.I)


def _date_from(text, today=None):
    """تاريخ من page_age في نتائج البحث ("November 2, 2026" أو "2 days ago") أو من الرابط (/2026/11/02/ أو 202611021107)."""
    if not text:
        return None
    t = str(text).strip()
    for fmt in ("%B %d, %Y", "%b %d, %Y", "%Y-%m-%d", "%d %B %Y", "%B %d %Y"):
        try:
            return dt.datetime.strptime(t, fmt).date().isoformat()
        except ValueError:
            pass
    m = REL_AGE.search(t)
    if m and today:
        n, unit = int(m.group(1)), m.group(2).lower()
        days = {"minute": 0, "hour": n // 24, "day": n, "week": 7 * n}[unit]
        return (dt.date.fromisoformat(today) - dt.timedelta(days=days)).isoformat()
    m = SLUG_DATE.search(t)
    if m:
        mon, day, yr = (m.group(1), m.group(2), m.group(3)) if m.group(1) else (m.group(5), m.group(4), m.group(6))
        try:
            return dt.date(int(yr), MONTHS.index(mon.lower()) + 1, int(day)).isoformat()
        except ValueError:
            pass
    m = URL_DATE.search(t)
    if m:
        try:
            return dt.date(int(m.group(1)), int(m.group(2)), int(m.group(3))).isoformat()
        except ValueError:
            return None
    return None


SOURCE_DATES = os.path.join("data", "source_dates.json")
PAGE_DATE_PATTERNS = (
    r'property=["\']article:published_time["\'][^>]*content=["\']([^"\']+)',
    r'content=["\']([^"\']+)["\'][^>]*property=["\']article:published_time',
    r'itemprop=["\']datePublished["\'][^>]*content=["\']([^"\']+)',
    r'"datePublished"\s*:\s*"([^"]+)"',
    r'name=["\'](?:pubdate|publish-date|publishdate|date|dc\.date\.issued|parsely-pub-date|sailthru\.date)["\'][^>]*content=["\']([^"\']+)',
    r'<time[^>]*datetime=["\']([^"\']+)',
)


def _page_date(url):
    """تاريخ نشر الصفحة كما تعلنه هي (article:published_time أو datePublished أو <time>)، لا كما نخمّنه."""
    try:
        creq = ensure("curl_cffi.requests", "curl_cffi")
        r = creq.get(url, impersonate="chrome", timeout=15)
        if r.status_code != 200:
            return None
        html = r.text[:400000]
    except Exception:
        return None
    for pat in PAGE_DATE_PATTERNS:
        m = re.search(pat, html, re.I)
        if m:
            d = _date_from(m.group(1)[:10]) or _date_from(m.group(1))
            if d:
                return d
    return None


def backfill_event_dates(ai, today, limit=10):
    """أي خبر بلا تاريخ في التقارير المنشورة: نفتح صفحة مصدره ونقرأ تاريخ نشرها، ونحفظ النتيجة كي لا نعيد الفتح."""
    if not ai:
        return 0
    cache = load(SOURCE_DATES, {})
    fetched, filled = 0, 0
    for rep in [ai.get("latest") or {}] + list(ai.get("history") or []):
        for lang in AI_LANGS:
            for e in (rep.get(lang) or {}).get("events") or []:
                u = e.get("source") or ""
                if "tier" not in e:
                    e["tier"] = source_tier(u)
                if e.get("date") or not u.startswith("https://"):
                    continue
                d, src = _date_from(u, today), "url"
                if not d:
                    c = cache.get(u)
                    if (c is None or (not c.get("d") and c.get("t") != today)) and fetched < limit:
                        c = cache[u] = {"d": _page_date(u), "t": today}
                        fetched += 1
                    d, src = (c or {}).get("d"), "page"
                if d and d <= today:
                    e["date"], e["date_from"] = d, src
                    filled += 1
    if fetched or filled:
        save(SOURCE_DATES, dict(list(cache.items())[-800:]))
        log(f"event dates: {filled} events dated (from the source URL or the page's own publish date); {fetched} pages opened")
    return filled


def _event_dates(rep, sources, today):
    """لكل حدث تاريخ: ما كتبه النموذج إن كان صالحًا ولم يتجاوز اليوم، وإلا عمر الصفحة من نتائج البحث، وإلا التاريخ في الرابط."""
    age = {x["url"]: x.get("age") for x in sources or []}
    for lang in AI_LANGS:
        for e in (rep.get(lang) or {}).get("events") or []:
            d = str(e.get("date") or "")[:10]
            ok = bool(re.fullmatch(r"\d{4}-\d{2}-\d{2}", d)) and d <= today
            if not ok:
                d = _date_from(age.get(e.get("source")), today) or _date_from(e.get("source"), today)
            if d and d <= today:
                e["date"] = d
            else:
                e.pop("date", None)


def _focus_zones(raw, df):
    """مناطق Fable: يختار من مناطق التجمّع بمعرّفاتها (Z1، Z2…) ولا يكتب أسعارًا."""
    if not isinstance(raw, list) or not df or not df.get("zones"):
        return None
    zs = {z["id"]: z for z in df["zones"]}
    picked, seen = [], set()
    for x in raw[:4]:
        zid = isinstance(x, dict) and x.get("zone")
        if zid in zs and zid not in seen:
            seen.add(zid)
            picked.append({"zone": zid, "why": str(x.get("why") or "")[:200]})
    return {"asof": df.get("asof"), "zones": picked} if picked else None


def _utc_stamp(iso):
    try:
        return dt.datetime.fromisoformat(str(iso)).astimezone(dt.timezone.utc).strftime("%Y-%m-%dT%H:%MZ")
    except ValueError:
        return "na"


# الدليل 2.1: السطر يحمل الحقائق والمثبت فقط: أرقام GEX كبيانات، ونطاقات σ، وMA200 (النظام)، والميزة.
# لا مناطق ولا نظام Gamma، ولا VP ولا القمم/القيعان ولا MA50 كمستويات.
TV_LINE_IDS = ("zero_gamma", "call_wall", "put_wall", "put_2", "put_3", "call_2", "call_3",
               "+1s", "-1s", "+1.5s", "-1.5s", "+2s", "-2s", "ma200")


def tv_code(df, ai, now=None):
    """سطر واحد يُلصق في مؤشر TradingView:
    GFL2|التاريخ|النظام|الميزة|na|KEY=price;…|none|وقت السطر|وقت سوق GEX|أساس GEX
    الصيغة GFL2 نفسها والحقول في أماكنها، فالمؤشر القديم (tradingview/gold_levels.pine) يقرؤه دون تعديل:
    حقل Gamma «na» فيعرض «—»، وحقل المناطق «none» بلا «:» فلا تُرسم منطقة، وحقل المستويات أرقام TV_LINE_IDS وحدها.
    وقت سوق GEX = وقت مدخلات اللقطة في GLD لا وقت الجلب: YYYY-MM-DDTHH:MMZ داخل الجلسة، وYYYY-MM-DDclose خارجها.
    يعيد (السطر، []): لا مناطق مختارة بعد خروج المناطق من المنصة."""
    now = now or dt.datetime.now(dt.timezone.utc)
    lv = ";".join(f"{TV_KEYS[x['id']]}={x['v']:.1f}" for x in df.get("levels") or [] if x.get("id") in TV_LINE_IDS)
    edge = "long" if df.get("signal") == "long_edge" else "none"
    gq = df.get("gex") or {}
    mk = gq.get("market") or {}       # وقت السوق لمدخلات اللقطة: داخل الجلسة وقتها UTC، وخارجها «YYYY-MM-DDclose»
    gt = (_utc_stamp(mk["utc"]) if mk.get("phase") == "rth" else f"{mk['session']}close") if mk.get("session") else "na"
    stamp = f"{_utc_stamp(now.isoformat())}|{gt}|{'live' if gq.get('basis') == 'live' else 'snap' if gq else 'na'}"
    return f"GFL2|{df.get('asof')}|{df.get('regime')}|{edge}|na|{lv}|none|{stamp}", []


def score_filter(cur, days, px, bars=None):
    """يسجّل قراءة كل جلسة مكتملة ويقيّمها بعد الجلسة التالية: هل صدقت الميزة؟ وهل بقي الإغلاق داخل نطاقات σ؟"""
    log_ = [e for e in load(FILTER_LOG, []) if not _weekend(e["date"])]
    by = {e["date"]: e for e in log_}
    by.setdefault(cur["date"], cur)
    by[cur["date"]].setdefault("levels", cur["levels"])     # القراءة تُجمَّد عند أول تسجيل؛ نكمل المستويات فقط إن نقصت
    pos = {k: j for j, k in enumerate(days)}
    for e in by.values():
        j = pos.get(e["date"])
        if j is None:
            continue
        if j + 1 < len(px):                         # يُعاد حسابها كل مرة: حتمية من الإغلاقات، وتصحح أي جلسة وهمية سابقة
            e["r1"] = round(math.log(px[j + 1] / px[j]) * 100, 3)
        else:
            e.pop("r1", None)
        if j + 5 < len(px):
            e["up5"] = px[j + 5] > px[j]
        # المستويات: هل لمسها سعر الجلسة التالية؟ وإن لمسها، هل صمدت (أغلق السعر على جهته الأصلية) أم كُسرت؟
        if "lv" in e and ("lv_next" not in e or e["lv_next"] != (days[j + 1] if j + 1 < len(days) else None)):
            e.pop("lv", None)
        if "lv" not in e and e.get("levels") and j + 1 < len(days) and (bars or {}).get(days[j + 1]):
            b = bars[days[j + 1]]
            hi, lo, c1 = b[2], b[3], px[j + 1]
            res = []
            for lid, v in e["levels"]:
                up = v > e["close"]
                t = hi >= v if up else lo <= v
                res.append([lid, int(t), (int(c1 < v) if up else int(c1 > v)) if t else None])
            e["lv"], e["lv_next"] = res, days[j + 1]
    log_ = [by[k] for k in sorted(by)][-500:]
    save(FILTER_LOG, log_)
    done = [e for e in log_ if "r1" in e]
    edge = [e for e in done if e["signal"] == "long_edge"]
    none = [e for e in done if e["signal"] != "long_edge"]
    out = {"since": log_[0]["date"], "scored": len(done),
           "edge_n": len(edge), "edge_up1": _pct([e["r1"] > 0 for e in edge]),
           "edge_up5": _pct([e["up5"] for e in edge if "up5" in e]),
           "none_up1": _pct([e["r1"] > 0 for e in none]),
           "cover": {f"{k:g}": _pct([abs(e["r1"]) <= k * e["sigma"] for e in done]) for k in FILTER_BANDS}}
    gx = {}
    for e in done:
        if e.get("gex"):
            gx.setdefault(e["gex"], []).append(abs(e["r1"]) / e["sigma"])
    out["gex_move_sigma"] = {k: {"n": len(v), "avg": round(sum(v) / len(v), 2)} for k, v in gx.items()}
    lv = {g_: {"touched": 0, "held": 0} for g_ in LV_GROUPS}
    by_id = {}
    for e in log_:
        for lid, t, h in e.get("lv") or []:
            grp = next((k for k, ids in LV_GROUPS.items() if lid in ids), None)
            x = by_id.setdefault(lid, {"touched": 0, "held": 0, "days": 0})
            x["days"] += 1
            if t:
                x["touched"] += 1
                x["held"] += h
                if grp:
                    lv[grp]["touched"] += 1
                    lv[grp]["held"] += h
    out["levels"] = {k: {"touched": v["touched"], "held": round(v["held"] / v["touched"] * 100, 1) if v["touched"] else None}
                     for k, v in lv.items()}
    out["levels_by_id"] = by_id
    out["rows"] = [{k: e.get(k) for k in ("date", "close", "signal", "regime", "sigma", "r1", "gex")} for e in log_[-15:]]
    return out


# ---------------------------------------------------------------- weekly scorecard (rules fixed in advance)
# قواعد الحكم مكتوبة مسبقًا كي لا تُفسَّر الأرقام لاحقًا لصالح المنصة. يقرأ هذا الملف التقرير الأسبوعي على البريد.
SC_RULES = {
    "bands": {"min_n": 60, "tol_pts": 5},          # كل نطاق σ في حدود ±5 نقاط من نسبته التاريخية بعد 60 جلسة
    "edge": {"min_n": 30, "pass_pct": 55},         # ميزة Long تصيب 55٪ أو أكثر بعد 30 إشارة
    "fable": {"prelim_windows": 13, "min_windows": 26},   # مهارة Brier موجبة مقابل المعدل التاريخي، بنوافذ 14 يومًا مستقلة
    "fable_direction": {"prelim_windows": 13, "min_windows": 26},   # في النوافذ التي تحرك فيها السعر أكثر من 2٪ فقط
    "levels": {"min_touch": 20, "margin_pts": 10},  # مستويات GEX تصمد أكثر من المستويات العادية بـ 10 نقاط
    "gex_regime": {"min_n": 20, "margin_sigma": 0.15},   # الحركة في Gamma سالبة أكبر منها في الموجبة
}


def _windows(dates, days=None):
    """عدد النوافذ المستقلة (لا تتداخل) بين تواريخ التوقعات."""
    days, n, last = days or OUTLOOK_DAYS, 0, None
    for d in sorted(dt.date.fromisoformat(x) for x in dates):
        if last is None or (d - last).days >= days:
            n, last = n + 1, d
    return n


def scorecard(data, now=None):
    now = now or dt.datetime.now(dt.timezone.utc)
    df = data.get("direction_filter") or {}
    tr = df.get("track") or {}
    R, out = SC_RULES, {"generated_utc": now.replace(microsecond=0).isoformat(), "rules": SC_RULES}
    # 1) نطاقات σ
    n = tr.get("scored") or 0
    exp = {f"{b['k']:g}": b["cover"] for b in df.get("bands") or []}
    got = tr.get("cover") or {}
    v = "not_yet" if n < R["bands"]["min_n"] else (
        "pass" if all(got.get(k) is not None and abs(got[k] - exp[k]) <= R["bands"]["tol_pts"] for k in exp) else "fail")
    out["bands"] = {"verdict": v, "n": n, "need": R["bands"]["min_n"], "actual": got, "expected": exp}
    # 2) ميزة Long
    n = tr.get("edge_n") or 0
    v = "not_yet" if n < R["edge"]["min_n"] else ("pass" if (tr.get("edge_up1") or 0) >= R["edge"]["pass_pct"] else "fail")
    out["edge"] = {"verdict": v, "n": n, "need": R["edge"]["min_n"], "hit_next": tr.get("edge_up1"), "hit_5": tr.get("edge_up5"),
                   "no_edge_days_up": tr.get("none_up1"), "signal_now": df.get("signal"), "regime_now": df.get("regime")}
    # 3) انحياز Fable
    ot = data.get("outlook_track") or {}
    s = ot.get("summary") or {}
    scored = [e for e in ot.get("rows") or [] if e.get("result")]
    # النوافذ المستقلة من السجل المقيَّم كاملًا (score_outlooks)، لا من rows: rows آخر 30 سطرًا فقط، فكانت النوافذ
    # لا تتجاوز 3 أو 4 مهما طال السجل، ولا يبلغ الحكم عتبة 13 أبدًا (أُصلح 6 نوفمبر؛ القواعد والعتبات كما هي)
    need, fin = R["fable"]["prelim_windows"], R["fable"]["min_windows"]
    w, wb = s.get("windows", 0), s.get("windows_base", 0)
    # معيار النجاح مهارة Brier مقابل المعدل التاريخي، فالحكم يُعدّ على النوافذ التي فيها هذه المقارنة فعلًا (توقع مقيَّم
    # له معدل تاريخي). قبل 13 منها، أو بلا مهارة محسوبة، يبقى «لم يكتمل»: غياب الدليل ليس حكمًا سلبيًا (أُصلح 6 نوفمبر)
    skill = s.get("skill") if wb >= need else None
    if skill is None:
        v = "not_yet"
    elif wb < fin:
        v = "preliminary_positive" if skill > 0 else "preliminary_negative"
    else:
        v = "pass" if skill > 0 else "fail"
    enough = w >= need and s.get("brier") is not None     # المتوسطات (الإصابة وBrier) بعد 13 نافذة مستقلة فقط
    week_ago = (now - dt.timedelta(days=7)).date().isoformat()
    out["fable"] = {"verdict": v, "model_now": AI_MODEL, "by_model": s.get("by_model") or {}, "scored": s.get("n", 0),
                    "pending": s.get("pending", 0), "independent_windows": w, "windows_with_base_rate": wb,
                    "progress": {"windows": wb, "need_prelim": need, "need_final": fin,
                                 "counted_on": "scored forecasts that carry a historical base rate"},
                    "need": fin, "metrics_withheld": not enough,
                    "hit_pct": s.get("hit") if enough else None, "brier": s.get("brier") if enough else None,
                    "brier_guess": s.get("brier_naive") if enough else None,
                    "beats_guessing": (s["brier"] < s["brier_naive"]) if enough else None,
                    "brier_paired": s.get("brier_paired") if skill is not None else None,
                    "brier_base_rate": s.get("brier_base") if skill is not None else None, "skill_vs_base_pct": skill,
                    # model: من سجل التوقع نفسه، لا من model_now (التوقعات القديمة كتبها نموذج آخر)
                    "scored_this_week": [{"date": e["date"], "bias": e["bias"], "p": dict(zip(e["dirs"], e["p"])),
                                          "outcome": e["result"]["outcome"], "ret": e["result"]["ret"], "brier": e["result"]["brier"],
                                          "model": e.get("model")}
                                         for e in scored if e["result"]["date"] >= week_ago]}
    # 3ب) اتجاه Fable وحده (النوافذ الحاسمة فقط): تحتاج نحو سنتين لـ 26 نافذة مستقلة. قاعدة الحكم كما هي (المادة 19)؛
    # المتوسطات تغيب قبل العتبة الأولية (الملخص لا يحملها أصلًا قبلها)
    dr = s.get("direction") or {}
    w = dr.get("windows", 0)
    good = (dr.get("skill") or 0) > 0 if dr.get("skill") is not None else ((dr.get("hit") or 0) > 50 and (dr.get("brier") or 1) < 0.25)
    if w < R["fable_direction"]["prelim_windows"]:
        v = "not_yet"
    elif w < R["fable_direction"]["min_windows"]:
        v = "preliminary_positive" if good else "preliminary_negative"
    else:
        v = "pass" if good else "fail"
    dok = w >= R["fable_direction"]["prelim_windows"]
    out["fable_direction"] = {"verdict": v, "decisive": dr.get("n", 0), "independent_windows": w,
                              "need": R["fable_direction"]["min_windows"], "metrics_withheld": not dok,
                              "lean_hit_pct": dr.get("hit") if dok else None, "n_lean": dr.get("n_lean", 0),
                              "brier": dr.get("brier") if dok else None, "brier_coin": 0.25 if dok else None,
                              "brier_base_rate": dr.get("brier_base") if dok else None,
                              "skill_vs_base_pct": dr.get("skill") if dok else None}
    # 4) المستويات: GEX مقابل المستويات العادية (σ وأعلى/أدنى سابق)
    lv = tr.get("levels") or {}
    gx = lv.get("gex") or {}
    ctrl_t = sum((lv.get(k) or {}).get("touched", 0) for k in ("sigma", "prior"))
    ctrl_h = sum(((lv.get(k) or {}).get("held") or 0) * (lv.get(k) or {}).get("touched", 0) / 100 for k in ("sigma", "prior"))
    ctrl = round(ctrl_h / ctrl_t * 100, 1) if ctrl_t else None
    if (gx.get("touched") or 0) < R["levels"]["min_touch"] or ctrl_t < R["levels"]["min_touch"]:
        v = "not_yet"
    else:
        v = "pass" if gx["held"] - ctrl >= R["levels"]["margin_pts"] else "fail"
    out["levels"] = {"verdict": v, "need_touches": R["levels"]["min_touch"], "groups": lv, "control_held": ctrl,
                     "control_touched": ctrl_t, "by_level": tr.get("levels_by_id")}
    # 5) نظام GEX: هل الحركة في Gamma سالبة أكبر فعلًا؟
    gm = tr.get("gex_move_sigma") or {}
    neg, pos = gm.get("negative") or {}, gm.get("positive") or {}
    if (neg.get("n") or 0) < R["gex_regime"]["min_n"] or (pos.get("n") or 0) < R["gex_regime"]["min_n"]:
        v = "not_yet"
    else:
        v = "pass" if neg["avg"] - pos["avg"] >= R["gex_regime"]["margin_sigma"] else "fail"
    out["gex_regime"] = {"verdict": v, "need_each": R["gex_regime"]["min_n"], "negative": neg, "positive": pos}
    # 6) الأسبوع
    out["week"] = [r for r in tr.get("rows") or [] if r["date"] >= week_ago]
    out["now"] = {k: df.get(k) for k in ("asof", "close", "regime", "signal", "sigma_usd", "swing", "invalidation", "gex")}
    ai = (data.get("ai") or {}).get("history") or []
    if ai:
        last = ai[-1]
        out["now"]["fable_bias"] = {"date": last.get("date"), "outlook": last.get("outlook")}
    return out


# ---------------------------------------------------------------- economic calendar (ForexFactory export feed)
# الأحداث الأمريكية التي تحرك الذهب: موعدها والتوقع والسابق (والفعلي إن ظهر). ونسجّل حركة الذهب في يوم كل حدث
# كي تتكوّن بمرور الوقت نسبة تاريخية لرد فعل الذهب على كل نوع من الأحداث.
FF_FEEDS = ("https://nfs.faireconomy.media/ff_calendar_thisweek.json",
            "https://nfs.faireconomy.media/ff_calendar_nextweek.json")
CAL_LOG = os.path.join("data", "calendar_log.json")
CAL_TIERS = (                    # (كلمات في عنوان الحدث، الوزن للذهب، الأعلى من التوقع يعني عادة للذهب)
    (("ADP Non-Farm",), 2, "hawkish"), (("Non-Farm", "NFP"), 3, "hawkish"), (("Core CPI", "CPI m/m", "CPI y/y"), 3, "hawkish"),
    (("Core PCE", "PCE Price"), 3, "hawkish"), (("FOMC", "Federal Funds Rate", "Fed Chair", "Powell"), 3, "event"),
    (("Unemployment Rate",), 2, "dovish"), (("Unemployment Claims",), 2, "dovish"), (("Average Hourly Earnings",), 2, "hawkish"),
    (("PPI",), 2, "hawkish"), (("Advance GDP", "Prelim GDP", "Final GDP", "GDP q/q"), 2, "hawkish"),
    (("ISM Manufacturing PMI", "ISM Services PMI"), 2, "hawkish"), (("Retail Sales",), 2, "hawkish"),
    (("JOLTS",), 2, "hawkish"),
    (("Inflation Expectations", "UoM"), 2, "hawkish"), (("Treasury", "Bond Auction"), 1, "event"))


def _cal_tier(title, impact):
    for keys, w, sign in CAL_TIERS:
        if any(k.lower() in title.lower() for k in keys):
            return w, sign
    return (2 if impact == "High" else 1), "event"


def fetch_calendar():
    """تقويم هذا الأسبوع والقادم: الدولار الأمريكي فقط (محرك الذهب الأول)، والتأثير المرتفع والمتوسط."""
    events, errors = {}, []
    for url in FF_FEEDS:
        try:
            rows = browser_get(url, headers={"Accept": "application/json"}).json()
        except Exception as e:
            errors.append(f"{url.rsplit('/', 1)[-1]}: {str(e)[:80]}")
            continue
        for r in rows or []:
            if (r.get("country") or "").upper() != "USD" or r.get("impact") not in ("High", "Medium"):
                continue
            try:
                t = dt.datetime.fromisoformat(str(r["date"])).astimezone(dt.timezone.utc)
            except Exception:
                continue
            w, sign = _cal_tier(r.get("title") or "", r.get("impact"))
            e = {"utc": t.replace(microsecond=0).isoformat(), "title": (r.get("title") or "").strip(), "impact": r["impact"],
                 "weight": w, "higher_means": sign, "forecast": (r.get("forecast") or "").strip() or None,
                 "previous": (r.get("previous") or "").strip() or None, "actual": (r.get("actual") or "").strip() or None}
            events[(e["utc"], e["title"])] = e
    if not events:
        raise RuntimeError("calendar: " + (" | ".join(errors) or "no USD events"))
    if errors:
        log(f"calendar partial: {len(errors)} source(s) failed")
    prev = (load(OUT, {}).get("calendar") or {}).get("events") or []
    for e in prev:                                   # نحتفظ بالأحداث الماضية (14 يومًا) ونُكمل الفعلي إن ظهر لاحقًا
        k = (e["utc"], e["title"])
        if k not in events and e["utc"] >= (dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=14)).isoformat():
            events[k] = e
        elif k in events and not events[k]["actual"] and e.get("actual"):      # فعلي جاء من البث الحي سابقًا
            events[k].update({kk: e[kk] for kk in ("actual", "actual_src", "revised_previous") if e.get(kk)})
    evs = sorted(events.values(), key=lambda e: e["utc"])
    log(f"calendar ok: {len(evs)} USD events, {sum(e['weight'] >= 2 for e in evs)} weighted for gold")
    return {"calendar": {"fetched_utc": dt.datetime.now(dt.timezone.utc).replace(microsecond=0).isoformat(), "events": evs}}


def calendar_reactions(cal):
    """سجل حركة الذهب في يوم كل حدث مهم (إغلاق إلى إغلاق، وحجمها بـ σ، ومدى الجلسة بـ σ)، وملخص لكل نوع حدث."""
    P = load(PRICES_OUT, {})
    rows = [r for r in P.get("daily") or [] if r[1] and not _weekend(r[0])]
    if len(rows) < 30:
        return {}
    days, px = [r[0] for r in rows], [r[1] for r in rows]
    pos = {d: i for i, d in enumerate(days)}
    bars = {r[0]: r for r in P.get("ohlc") or []}
    lr = [0.0] + [math.log(px[i] / px[i - 1]) for i in range(1, len(px))]
    logx = {f"{e['utc']}|{e['title']}": e for e in load(CAL_LOG, [])}
    for ev in (cal or {}).get("events") or []:
        if ev["weight"] < 2:
            continue
        k = f"{ev['utc']}|{ev['title']}"
        e = logx.setdefault(k, {kk: ev.get(kk) for kk in ("utc", "title", "weight", "higher_means", "forecast", "previous")})
        if ev.get("actual"):
            e["actual"] = ev["actual"]
        # جلسة GC التي تحتوي الحدث: الحدث بعد 17:00 نيويورك ينتمي لجلسة اليوم التالي
        ny = dt.datetime.fromisoformat(ev["utc"]).astimezone(NEW_YORK)
        sd = (ny + dt.timedelta(days=1)).date() if ny.hour >= 17 else ny.date()
        while not is_session(sd, "cme"):
            sd += dt.timedelta(days=1)
        i = pos.get(sd.isoformat())
        if i is None or i < 21 or "r1" in e:
            continue
        sig = statistics.stdev(lr[i - 20:i])
        e["session"], e["r1"] = sd.isoformat(), round(lr[i] * 100, 2)
        e["move_sigma"] = round(abs(lr[i]) / sig, 2) if sig else None
        b = bars.get(sd.isoformat())
        if b and sig:
            e["range_sigma"] = round((b[2] - b[3]) / px[i - 1] / sig, 2)
    log_ = sorted(logx.values(), key=lambda e: e["utc"])[-400:]
    save(CAL_LOG, log_)
    by = {}
    for e in log_:
        if "r1" in e:
            by.setdefault(e["title"], []).append(e)
    return {t: {"n": len(v), "avg_move_sigma": round(sum(x.get("move_sigma") or 0 for x in v) / len(v), 2),
                "avg_range_sigma": round(sum(x.get("range_sigma") or 0 for x in v if x.get("range_sigma")) / max(1, sum(1 for x in v if x.get("range_sigma"))), 2),
                "last": [{k: x.get(k) for k in ("session", "forecast", "actual", "r1")} for x in v[-3:]]}
            for t, v in by.items()}


# ---------------------------------------------------------------- FinancialJuice live wire (fj_listen.py)
# المستمع يكتب الرسائل في ملف مؤقت خارج المستودع. نأخذ منه أمرين: القيمة الفعلية للبيانات الأمريكية فور صدورها
# (تغذية ForexFactory لا تحملها)، وعناوين آخر 24 ساعة بتوقيت نشر دقيق مدخلًا للتقرير فقط. نص العناوين لا يُحفظ في المستودع.
FJ_US = ("US", "USA", "USD", "UNITED STATES")
FJ_HOT = re.compile(r"\b(gold|xau|bullion|silver|fed|fomc|powell|treasur|yield|dollar|dxy|inflation|cpi|pce|ppi|payroll|"
                    r"jobs?|jobless|unemployment|gdp|ism|tariff|trump|white house|sanction|iran|israel|russia|ukraine|china|"
                    r"war|missile|strike|attack|ceasefire|central bank|rate cut|rate hike|bond|auction|shutdown|debt)", re.I)


# Abdu 7 ديسمبر: أخبار الصحف والقنوات المعروفة بدل FinancialJuice. RSS عام: عنوان ورابط فقط، لا نص المقال.
# Reuters وBloomberg وWSJ وFT وAP بلا RSS مجاني: عناوينها عبر بحث Google News مقيّد بمواقعها.
_GN = "https://news.google.com/rss/search?q={}&hl={}&gl={}&ceid={}"
NEWS_FEEDS = (
    ("Reuters/Bloomberg/WSJ/FT/AP", _GN.format(requests.utils.quote(
        "(gold OR Fed OR Treasury OR dollar OR inflation OR tariffs OR Trump OR oil) "
        "(site:reuters.com OR site:bloomberg.com OR site:wsj.com OR site:ft.com OR site:apnews.com) when:1d"), "en-US", "US", "US:en")),
    ("CNBC", "https://search.cnbc.com/rs/search/combinedcms/view.xml?partnerId=wrss01&id=100003114"),
    ("MarketWatch", "https://feeds.content.dowjones.io/public/rss/mw_topstories"),
    ("BBC", "https://feeds.bbci.co.uk/news/business/rss.xml"),
    ("Al Jazeera", "https://www.aljazeera.com/xml/rss/all.xml"),
    ("العربية", "https://www.alarabiya.net/feed/rss2/ar.xml"),
    ("سكاي نيوز عربية", "https://www.skynewsarabia.com/rss"),
    ("صحف وقنوات عربية", _GN.format(requests.utils.quote(
        "(الذهب OR الفيدرالي OR الفائدة OR الدولار OR النفط OR ترامب OR التضخم OR الأسواق OR عاجل) "
        "(site:aljazeera.net OR site:alarabiya.net OR site:skynewsarabia.com OR site:asharqbusiness.com OR site:aawsat.com) when:1d"),
        "ar", "SA", "SA:ar")),
)
NEWS_PER_FEED = 30
AR_HOT = re.compile("ذهب|الفيدرالي|الفدرالي|باول|الفائدة|التضخم|الدولار|سندات|الخزانة|الوظائف|البطالة|ترامب|الرسوم الجمركية|"
                    "عقوبات|إيران|إسرائيل|روسيا|أوكرانيا|الصين|حرب|صاروخ|هجوم|غارة|وقف إطلاق النار|البنك المركزي|النفط|أوبك")


def rss_items(name, content, keep=NEWS_PER_FEED):
    """عناصر RSS 2.0 بالبنية التي يقرؤها publish_news. المصدر من <source> (Google News) وإلا اسم الخلاصة."""
    out = []
    for it in ET.fromstring(content).iter("item"):
        title, link = (it.findtext("title") or "").strip(), (it.findtext("link") or "").strip()
        try:
            t = email.utils.parsedate_to_datetime(it.findtext("pubDate") or "")
        except Exception:
            continue
        if not title or t is None:
            continue
        t = t if t.tzinfo else t.replace(tzinfo=dt.timezone.utc)
        src = (it.findtext("source") or "").strip() or name
        if src != name and title.endswith(" - " + src):           # Google News يلحق اسم الموقع بالعنوان
            title = title[:-len(src) - 3].strip()
        brk = re.match(r"\s*(عاجل|breaking)\b[\s:|\-–]*", title, re.I)     # الشارة «عاجل» تُعرض وحدها، فلا تتكرر في العنوان
        out.append({"newsId": "r" + hashlib.sha1((link or title).encode()).hexdigest()[:12],
                    "title": title[brk.end():] if brk and title[brk.end():] else title,
                    "datePublished": t.astimezone(dt.timezone.utc).isoformat(), "link": link, "src": src, "breaking": bool(brk)})
    return sorted(out, key=lambda x: x["datePublished"], reverse=True)[:keep]


def rss_read():
    """كل الخلاصات؛ فشل واحدة لا يوقف غيرها. None إن فشلت كلها (يبقى news.json السابق)."""
    news, ok = {}, 0
    for name, url in NEWS_FEEDS:
        try:
            got = rss_items(name, browser_get(url, headers={"Accept": "application/rss+xml, application/xml"}).content)
            news.update((x["newsId"], x) for x in got)
            ok += 1
            log(f"news feed {name}: {len(got)} items")
        except Exception as e:
            log(f"news feed {name} FAILED:", _err(e))
    return {"news": news, "cal": {}, "deleted": set(), "source": "rss"} if ok else None


def fj_read():
    """يقرأ ملف المستمع: آخر نسخة من كل عنوان ومن كل حدث تقويم (مع احترام التعديل والحذف)."""
    path = os.environ.get("FJ_BUFFER", "").strip()
    if not path or not os.path.exists(path):
        return None
    news, cal, lines, last, gone = {}, {}, 0, None, set()
    with open(path, encoding="utf-8") as f:
        for line in f:
            try:
                m = json.loads(line)
            except Exception:
                continue
            lines += 1
            last = m.get("recv_utc") or last
            t, ev, d = m.get("type"), m.get("event"), m.get("data")
            box = news if t == "news" else cal if t == "calendar" else None
            if box is None:
                continue
            if ev == "deleted":
                box.pop(str(d), None)
                gone.add(("n" if t == "news" else "c") + str(d))
                continue
            for it in (d if isinstance(d, list) else [d]):
                if isinstance(it, dict):
                    i = it.get("newsId") if t == "news" else None
                    i = i if i is not None else it.get("id")
                    if i is not None:
                        box[str(i)] = it
    return {"news": news, "cal": cal, "lines": lines, "last_recv": last, "deleted": gone}


def _fj_utc(x):
    try:
        return dt.datetime.fromisoformat(str(x).replace("Z", "+00:00")).astimezone(dt.timezone.utc)
    except Exception:
        return None


def _title_words(t):
    t = t.lower().replace("m/m", " mom ").replace("y/y", " yoy ").replace("q/q", " qoq ")
    t = t.replace("non-farm payrolls", "non-farm employment change").replace("nonfarm", "non-farm")
    t = t.replace("initial jobless claims", "unemployment claims").replace("jobless claims", "unemployment claims")
    w = set(re.findall(r"[a-z0-9][a-z0-9\-]*", t)) - {"us", "usa", "the", "of", "and", "change", "rate", "actual"}
    return w


NEWS_OUT = "news.json"
NEWS_KEEP_H, NEWS_MAX = 24, 120
NEWS_SYSTEM = """Translate market-wire headlines into Modern Standard Arabic (فصحى) for a gold-market dashboard.
Rules: translate faithfully; add nothing, drop nothing, no commentary. Keep every number, percent, date and ticker exactly.
Keep these in English as written: CPI, PCE, PPI, PMI, ISM, GDP, NFP, ADP, JOLTS, FOMC, ECB, BoJ, BoE, PBoC, OPEC, ETF,
MoM, YoY, QoQ, Bid-to-cover, MOO, MOC, and stock tickers. Write people's names and places in Arabic script.
"Actual / Forecast / Previous" become «الفعلي / التوقع / السابق».
Input: a JSON object {id: english headline}. Output ONLY a JSON object {id: arabic headline} with the same ids."""


def _needs_ar(t):
    return bool(re.search(r"[A-Za-z]{3,}", t or "")) and not re.search(r"[؀-ۿ]", t or "")


def _translate(todo, key):
    """Haiku يترجم ما يحتاج ترجمة فقط (عنوان بالعربية أو بلا كلمات إنجليزية لا يُرسل)."""
    out = {}
    ids = list(todo)
    for i in range(0, len(ids), 40):
        part = {k: todo[k] for k in ids[i:i + 40]}
        resp = _claude({"model": WGC_MODEL, "max_tokens": 6000, "thinking": {"type": "disabled"}, "system": NEWS_SYSTEM,
                        "messages": [{"role": "user", "content": json.dumps(part, ensure_ascii=False)}]}, key, timeout=120)
        txt = "".join(b.get("text", "") for b in resp.get("content", []) if b.get("type") == "text")
        got = json.loads(txt[txt.find("{"):txt.rfind("}") + 1])
        for k, v in got.items():
            if k in part and isinstance(v, str) and v.strip():
                out[k] = v.strip()[:300]
        log(f"news translation: {len(part)} sent, {sum(k in out for k in part)} back")
    return out


def publish_news(fj=None):
    """news.json للصفحة العامة: عناوين الصحف والقنوات (RSS) أو FinancialJuice لآخر 24 ساعة، مترجمة إلى العربية.
    الترجمة تُحفظ مع العنصر فلا يُترجم عنوان مرتين، والكلفة في سجل Actions فقط."""
    fj = fj if fj is not None else rss_read()
    if fj is None:
        return False
    now = dt.datetime.now(dt.timezone.utc)
    cut = now - dt.timedelta(hours=NEWS_KEEP_H)
    prev = load(NEWS_OUT, {})
    items = {it["id"]: it for it in prev.get("items") or [] if it.get("id") not in fj["deleted"]}
    for it in fj["news"].values():
        t = _fj_utc(it.get("datePublished"))
        title = (it.get("title") or "").strip()
        if not t or not title:
            continue
        i = "n" + str(it.get("newsId", it.get("id")))
        old = items.get(i) or {}
        row = {"id": i, "kind": "news", "utc": t.replace(microsecond=0).isoformat(), "en": title[:300],
               "labels": (it.get("labels") or [])[:5],
               "gold": bool(FJ_HOT.search(title + " " + " ".join(it.get("labels") or [])) or AR_HOT.search(title)),
               **({"src": it["src"]} if it.get("src") else {}),
               **({"breaking": True} if it.get("breaking") else {}),
               **({"link": it["link"]} if str(it.get("link") or "").startswith("https://") else {})}
        if old.get("ar") and old.get("en") == row["en"]:
            row["ar"] = old["ar"]
        items[i] = row
    for e in fj["cal"].values():
        if e.get("actual") in (None, "") or e.get("impact") not in (1, 2):
            continue
        us = (e.get("country") or "").upper() in FJ_US
        if e.get("impact") != 1 and not us:
            continue
        t = _fj_utc(e.get("timeUtc"))
        if not t:
            continue
        i = "c" + str(e.get("id"))
        old = items.get(i) or {}
        row = {"id": i, "kind": "data", "utc": t.replace(microsecond=0).isoformat(), "en": (e.get("title") or "").strip()[:200],
               "country": e.get("country"), "impact": e.get("impact"), "gold": us,
               **{k: (str(e[k]).strip() if e.get(k) not in (None, "") else None) for k in ("actual", "forecast", "previous")}}
        if old.get("ar") and old.get("en") == row["en"]:
            row["ar"] = old["ar"]
        items[i] = row
    rows = sorted((r for r in items.values() if r["utc"] >= cut.isoformat()), key=lambda r: r["utc"], reverse=True)[:NEWS_MAX]
    key = os.environ.get("ANTHROPIC_API_KEY", "").strip()
    todo = {r["id"]: r["en"] for r in rows if not r.get("ar") and _needs_ar(r["en"])}
    if todo and key:
        try:
            got = _translate(todo, key)
            for r in rows:
                if r["id"] in got:
                    r["ar"] = got[r["id"]]
        except Exception as e:
            log("news translation FAILED (English shown, retried next round):", _err(e))
    out = {"source": fj.get("source") or "FinancialJuice", "delay_min": 10, "items": rows}
    if json.dumps(out, sort_keys=True, ensure_ascii=False) == json.dumps({k: prev.get(k) for k in out}, sort_keys=True, ensure_ascii=False):
        return False
    out["updated_utc"] = now.replace(microsecond=0).isoformat()
    save(NEWS_OUT, out)
    log(f"news.json: {len(rows)} items ({sum(1 for r in rows if r.get('ar'))} in Arabic)")
    return True


def fj_calendar_apply(data, fj):
    """يملأ actual في أحداث التقويم من البث: الحدث نفسه بالدقيقة نفسها، وأقرب عنوان بالكلمات (مطابقة واحد لواحد)."""
    cal = data.get("calendar") or {}
    if not fj or not cal.get("events"):
        return 0, []
    data["calendar"] = cal = json.loads(json.dumps(cal))    # نسخة: data نسخة سطحية من prev، ولا نريد تعديل prev معها
    rel = [e for e in fj["cal"].values() if (e.get("country") or "").upper() in FJ_US and e.get("actual") not in (None, "")]
    pairs = []
    for i, e in enumerate(cal["events"]):
        if e.get("actual"):
            continue
        t = _fj_utc(e["utc"])
        for j, r in enumerate(rel):
            rt = _fj_utc(r.get("timeUtc"))
            if not t or not rt or abs((rt - t).total_seconds()) > 120:
                continue
            a, b = _title_words(e["title"]), _title_words(r.get("title") or "")
            score = len(a & b) / max(1, len(a | b))
            if score >= 0.34:
                pairs.append((score, i, j))
    used_i, used_j = set(), set()
    for score, i, j in sorted(pairs, reverse=True):
        if i in used_i or j in used_j:
            continue
        used_i.add(i)
        used_j.add(j)
        e, r = cal["events"][i], rel[j]
        e["actual"], e["actual_src"] = str(r["actual"]).strip(), "wire"
        if r.get("revision") not in (None, ""):
            e["revised_previous"] = str(r["revision"]).strip()
        log("wire actual filled for one calendar event")
    unmatched = [r for j, r in enumerate(rel) if j not in used_j]
    return len(used_i), unmatched


MACRO_NEWS = "https://abduswaidan-glitch.github.io/macro-platform/news.json"


def macro_wire():
    """عناوين منصة الاقتصاد الكلي (المستمع الوحيد لـ FinancialJuice) بشكل ملف المستمع، مدخلًا للتقرير فقط؛ لا يُحفظ نصها."""
    j = get(MACRO_NEWS, params={"t": int(dt.datetime.now().timestamp())}).json()
    news = {}
    for x in j.get("items") or []:
        if x.get("id") is None or not x.get("title_en"):
            continue
        news[str(x["id"])] = {"newsId": x["id"], "datePublished": x.get("utc"), "title": x["title_en"],
                              "labels": x.get("labels") or [], "breaking": x.get("breaking"), "link": x.get("link")}
    return {"news": news, "cal": {}, "lines": len(news), "last_recv": j.get("updated"), "deleted": set()}


def fj_pack(fj, unmatched, via_macro=False):
    """مدخل التقرير: عناوين آخر 24 ساعة (الأقرب للذهب أولًا) والبيانات الأمريكية الصادرة التي لم تطابق حدثًا في التقويم."""
    now = dt.datetime.now(dt.timezone.utc)
    items = []
    for it in fj["news"].values():
        t = _fj_utc(it.get("datePublished"))
        if not t or t < now - dt.timedelta(hours=24):
            continue
        title = (it.get("title") or "").strip()
        if not title:
            continue
        hot = bool(FJ_HOT.search(title + " " + " ".join(it.get("labels") or [])))
        items.append((hot or bool(it.get("breaking")), t, {
            "utc": t.strftime("%Y-%m-%d %H:%M"), "title": title[:220], "labels": (it.get("labels") or [])[:5],
            **({"breaking": True} if it.get("breaking") else {}), **({"link": it["link"]} if it.get("link") else {})}))
    items.sort(key=lambda x: (x[0], x[1]), reverse=True)
    heads = [x[2] for x in items[:45]]
    heads.sort(key=lambda x: x["utc"], reverse=True)
    rels = [{"utc": (_fj_utc(r.get("timeUtc")) or now).strftime("%Y-%m-%d %H:%M"), "title": r.get("title"),
             "impact": {1: "high", 2: "medium", 3: "low"}.get(r.get("impact"), r.get("impact")),
             **{k: r.get(k) for k in ("actual", "forecast", "previous", "revision")}}
            for r in unmatched if (_fj_utc(r.get("timeUtc")) or now) >= now - dt.timedelta(days=3) and r.get("impact") in (1, 2)]
    rels.sort(key=lambda x: x["utc"], reverse=True)
    if not heads and not rels:
        return None
    return {"headlines_24h": heads, "released_us_data": rels[:20],
            "note": ("live market wire (FinancialJuice" + (", read from the macro platform's feed, which refreshes about "
                     "every 10 minutes and carries headlines only, no released figures" if via_macro else "") +
                     "), times in UTC, delivered about 10 minutes after publication. "
                     "released_us_data are US figures already out that the calendar above does not list. Coverage starts "
                     "when the current run started, so an empty or short list does not mean nothing happened")}


# ---------------------------------------------------------------- GEX on GLD (Tradytics, from 8 December)
# Cboe أغلقت الـ API لكل من هو خارج موقعها منذ 19 نوفمبر (403)، فأُلغي جلبها والوسيط بقرار صاحب المنصة.
TRADYTICS_URL = "https://tradytics.com/api/public/v1/options/exposure"


def gc_gld_ratio():
    """نسبة GC ÷ GLD من إغلاقي الجلسة نفسها، وسيط آخر 5 جلسات. لا تتأثر بساعة الجلب: خارج الجلسة الأمريكية تعطي Cboe
    سعر GLD قديمًا أو من التداول الممتد، بينما GC يتداول ليلًا، فقسمة GC الحي عليه كانت تضخّم النسبة
    (5 نوفمبر: 11.10 بدل نحو 10.94، فظهر Zero Gamma عند 4071 بدل نحو 4015)."""
    cl = load(GLD_CLOSE, {})
    daily = {d: v for d, v in (load(PRICES_OUT, {}).get("daily") or []) if v}
    rs = [daily[d] / cl[d] for d in sorted(cl) if d in daily and cl[d]][-5:]
    return round(statistics.median(rs), 4) if len(rs) >= 3 else None


def gex_live(g, gc_price, now=None):
    """Net GEX ونظام Gamma عند سعر GC الحي، من منحنى اللقطة نفسها (profile محسوب بإعادة Gamma عند أسعار افتراضية).
    خارج الجلسة الأمريكية لا يتداول GLD، فتتجمد total_m ونظام اللقطة عند سعر GLD القديم بينما GC يتحرك؛ هذا يقرأ
    المنحنى عند S = سعر GC ÷ النسبة في كل تحديث، دون جلب جديد. خارج المنحنى لا تستنتج الإشارة من موضع السعر."""
    now = now or dt.datetime.now(dt.timezone.utc)
    r, prof = (g or {}).get("gc_ratio"), sorted((g or {}).get("profile") or [])
    if not (r and gc_price and len(prof) >= 2):
        return None
    S = gc_price / r
    total, basis = None, "profile"
    if prof[0][0] <= S <= prof[-1][0]:
        for (x1, y1), (x2, y2) in zip(prof, prof[1:]):
            if x1 <= S <= x2:
                total = y1 if x2 == x1 else y1 + (y2 - y1) * (S - x1) / (x2 - x1)
                break
    if total is not None:
        regime = "positive" if total > 0 else "negative" if total < 0 else "neutral"
    else:
        return None
    return {"price_gc": round(gc_price, 1), "s_gld": round(S, 2), "total_m": round(total, 1) if total is not None else None,
            "regime": regime, "basis": basis, "utc": now.replace(microsecond=0).isoformat()}


CBOE_DELAY = dt.timedelta(minutes=15)
GEX_STALE_WEEKDAYS = 2                   # لقطة GEX فاتتها جلستا عمل أو أكثر: متوقفة، وتُعلَّم في كل مكان تُعرض فيه


def gex_stale(g, now=None):
    """هل لقطة GEX متوقفة؟ عدد جلسات بورصة نيويورك (is_session) بين جلسة اللقطة واليوم في نيويورك، دون احتسابهما.
    في التشغيل العادي اللقطة من جلسة اليوم أو الأمس (0). عطلة في تقويم الأسواق ليست جلسة فائتة (من 26 ديسمبر)؛ وعطلة خارج
    مدى التقويم تُحسب يوم عمل كما كانت. من GEX_STALE_WEEKDAYS: متوقفة.
    يعيد {"session", "weekdays"} أو None. وقت السوق من gex_market، وإلا تاريخ الجلب."""
    g = g or {}
    session = (g.get("market") or gex_market(g) or {}).get("session") or str(g.get("asof") or "")[:10]
    if not session:
        return None
    try:
        d = dt.date.fromisoformat(session)
    except ValueError:
        return None
    today = (now or dt.datetime.now(dt.timezone.utc)).astimezone(NEW_YORK).date()
    n = sum(1 for k in range(1, (today - d).days) if is_session(d + dt.timedelta(days=k)))
    return {"session": session, "weekdays": n} if n >= GEX_STALE_WEEKDAYS else None


def gex_market(g):
    """وقت السوق لمدخلات لقطة GEX، لا وقت الجلب: last_trade_time من Cboe (توقيت نيويورك) إن وُجد، وإلا timestamp
    الملف (UTC، يطابق وقت الجلب أثناء الجلسة ويتجمد خارجها) ناقص تأخير Cboe المعلن 15 دقيقة. داخل 09:30-16:00 نيويورك
    في يوم عمل: phase rth بوقته. خارجها: phase close وsession آخر جلسة انتهت؛ قبل 09:30 تُقرأ الجلسة السابقة
    (الـ Open Interest من نهاية اليوم، وسعر ما قبل الافتتاح ليس جلسة). يوم العطلة في تقويم الأسواق ليس جلسة (is_session)."""
    g = g or {}
    if (g.get("market") or {}).get("src") == "tradytics":
        return g["market"]
    t, src = None, None
    raw = g.get("cboe_last_trade")      # لقطات Cboe القديمة (حتى 19 نوفمبر) ما زالت تُقرأ حتى تحل محلها لقطة جديدة
    if raw:
        try:
            t = dt.datetime.fromisoformat(str(raw).replace("Z", "+00:00"))
            t, src = (t.replace(tzinfo=NEW_YORK) if t.tzinfo is None else t), "last_trade"
        except ValueError:
            t = None
    if t is None and g.get("cboe_ts"):
        try:
            t = dt.datetime.fromisoformat(str(g["cboe_ts"])).replace(tzinfo=dt.timezone.utc) - CBOE_DELAY
            src = "timestamp-15m"
        except ValueError:
            return None
    if t is None:
        return None
    ny = t.astimezone(NEW_YORK)
    d, hm = ny.date(), (ny.hour, ny.minute)
    try:                                       # جُلبت بعد 16:15 من يوم الجلسة: آخر صفقة 15:59 هي الإغلاق، لا جلسة جارية
        late = dt.datetime.fromisoformat(str(g.get("asof"))) >= dt.datetime.combine(d, dt.time(16, 15), NEW_YORK)
    except (TypeError, ValueError):
        late = False
    if is_session(d) and (9, 30) <= hm < (16, 0) and not late:
        phase = "rth"
    else:
        phase = "close"
        if not is_session(d) or hm < (9, 30):
            d -= dt.timedelta(days=1)
            while not is_session(d):
                d -= dt.timedelta(days=1)
    return {"session": d.isoformat(), "phase": phase, "utc": t.astimezone(dt.timezone.utc).replace(microsecond=0).isoformat(),
            "src": src}


def gld_reference(session, spot, now):
    """Tradytics index spot, SPDR same-session close, or a completed GLD SIP daily bar."""
    try:
        date = dt.date.fromisoformat(session)
    except (ValueError, TypeError):
        raise RuntimeError("GLD invalid session") from None
    local = now.astimezone(NEW_YORK)
    if date > local.date() or not is_session(date) or session != date.isoformat():
        raise RuntimeError("GLD invalid session")
    if spot is not None:
        if not 50 <= spot <= 2000:
            raise RuntimeError("GLD invalid provider price")
        return spot, "tradytics"
    close = num(load(GLD_CLOSE, {}).get(session))
    if close and 50 <= close <= 2000:
        return close, "same_session_close"
    # Never use today's partial candle. Leave time for the free historical SIP window.
    end = dt.datetime.combine(date, dt.time(16, 15), NEW_YORK)
    if local < end + dt.timedelta(minutes=20):
        raise RuntimeError("GLD close not final")
    headers = {"APCA-API-KEY-ID": os.getenv("ALPACA_API_KEY"),
               "APCA-API-SECRET-KEY": os.getenv("ALPACA_SECRET_KEY")}
    if not all(headers.values()):
        raise RuntimeError("GLD historical key missing")
    try:
        res = requests.get("https://data.alpaca.markets/v2/stocks/GLD/bars",
                           headers=headers, allow_redirects=False, timeout=TIMEOUT,
                           params={"timeframe": "1Day", "adjustment": "raw", "feed": "sip",
                                   "start": session, "end": end.isoformat(), "limit": 2})
        if res.status_code != 200:
            raise RuntimeError(f"GLD SIP HTTP {res.status_code}")
        result = res.json()
        bars = result.get("bars") or []
        if result.get("symbol") != "GLD" or len(bars) != 1 or result.get("next_page_token"):
            raise RuntimeError("GLD SIP missing or ambiguous bar")
        bar = bars[0]
        at = dt.datetime.fromisoformat(bar["t"].replace("Z", "+00:00"))
        price = float(bar["c"])
        if (not at.tzinfo or at.astimezone(NEW_YORK).date() != date or
                not 50 <= price <= 2000 or not float(bar["l"]) <= price <= float(bar["h"])
                or not float(bar["v"]) > 0):
            raise RuntimeError("GLD SIP date or OHLC mismatch")
        return price, "alpaca_sip_close"
    except (requests.RequestException, ValueError, TypeError, KeyError, AttributeError):
        raise RuntimeError("GLD SIP response unavailable") from None


def fetch_gex():
    """مستويات Gamma لصندوق GLD من Tradytics. نموذجهم: المتعاملون في الطرف المقابل لصفقات آخر 66 جلسة، لا الفائدة
    المفتوحة وحدها، وGreeks بنموذج Black-Scholes-Merton. الخطة المجانية: 50 طلبًا في اليوم، وبيانات الجلسة السابقة.
    نحفظ المستويات وتوزيع Gamma حسب سعر التنفيذ فقط. المفتاح في الرابط، فلا يُكتب رابط ولا نص استثناء في السجل."""
    key = os.environ.get("TRADYTICS_API_KEY", "").strip()
    if not key:
        raise RuntimeError("needs the TRADYTICS_API_KEY secret")
    try:
        r = requests.get(TRADYTICS_URL, params={"symbol": "GLD", "greek": "gamma", "by": "strike", "apiKey": key},
                         timeout=TIMEOUT)
    except requests.RequestException as e:
        raise RuntimeError(f"Tradytics GLD: {type(e).__name__}") from None
    if r.status_code != 200:
        raise RuntimeError(f"Tradytics GLD: HTTP {r.status_code}")
    d = r.json().get("data") or {}
    S, total, lv, rows = num(d.get("spot")), num(d.get("total")), d.get("levels") or {}, d.get("rows") or []
    if total is None or not math.isfinite(total) or d.get("unit") != "usd_per_1pct_move" or not d.get("date") or len(rows) < 10:
        raise RuntimeError("Tradytics GLD invalid total, unit, date or rows")
    if d["date"] in MARKET_HOLIDAYS["nyse"]:
        # المزوّد يعيد الحساب مساء العطلة بتاريخها وبلا سعر (25 ديسمبر 2026: المستويات نفسها): لا جلسة جديدة، وتبقى لقطة آخر جلسة
        log("GEX: the provider's snapshot is dated a market holiday; the last session's snapshot stays")
        return {}
    now = dt.datetime.now(dt.timezone.utc)
    S, spot_src = gld_reference(d["date"], S, now)
    t = dt.datetime.fromisoformat(str(d.get("time")).replace("Z", "+00:00"))
    ny = t.astimezone(NEW_YORK)
    rth = ny.date().isoformat() == d["date"] and (9, 30) <= (ny.hour, ny.minute) < (16, 0)
    g = {"spot_src": spot_src, "spot": round(S, 2), "total_m": round(total / 1e6, 1), "zero_all": lv.get("flip"), "zero_near": None, "near_exp": None,
         "call_wall": lv.get("call_wall"), "put_wall": lv.get("put_wall"), "major_positive": lv.get("major_positive"),
         "major_negative": lv.get("major_negative"), "max_pain": lv.get("max_pain"), "n_strikes": len(rows), "source": "tradytics",
         "strikes": [[x["strike"], round(x["call"] / 1e6, 2), round(x["put"] / 1e6, 2)] for x in rows
                     if 0.88 * S <= x["strike"] <= 1.12 * S],
         "asof": now.replace(microsecond=0).isoformat(),
         "market": {"session": d["date"], "phase": "rth" if rth else "close",
                    "utc": t.astimezone(dt.timezone.utc).replace(microsecond=0).isoformat(), "src": "tradytics"}}
    log(f"GEX market time: {g['market']}; Tradytics calls left today {r.headers.get('x-ratelimit-remaining-day', '-')}")
    gc = (load(PRICES_OUT, {}).get("last") or {}).get("price")
    live = round(gc / S, 4) if gc else None
    g["gc_ratio"] = gc_gld_ratio() or live                          # مستوى GLD × النسبة ≈ مستوى عقد الذهب GC
    g["gc_ratio_src"] = "closes" if g["gc_ratio"] != live else "live"
    log(f"GEX ratio GC/GLD from {g['gc_ratio_src']}")
    hist = [h for h in load(GEX_HIST, []) if h.get("d") != d["date"]]
    hist.append({"d": d["date"], "spot_src": spot_src, **{k: g[k] for k in ("spot", "total_m", "zero_all", "zero_near", "call_wall", "put_wall", "gc_ratio")}})
    save(GEX_HIST, hist[-120:])
    g["history"] = hist[-30:]
    log(f"GEX ok: market time {g['market']}")
    return {"gex": g}


# ---------------------------------------------------------------- World Gold Council: global ETF flows (monthly)
WGC_URL = "https://www.gold.org/goldhub/research/gold-etfs-holdings-and-flows/{}/{:02d}"
WGC_MODEL = "claude-haiku-5-5"
WGC_SYSTEM = """Extract numbers from a World Gold Council monthly "Gold ETF Flows" article. Return ONLY one JSON object:
{"data_month":"YYYY-MM","global_holdings_t":number|null,"global_demand_t":number|null,"global_flow_usd_bn":number|null,
 "aum_usd_bn":number|null,
 "regions":{"north_america":{"flow_usd_bn":number|null,"demand_t":number|null},"europe":{...},"asia":{...},"other":{...}},
 "headline_ar":"جملة واحدة بالعربية الفصحى"}
Use null when a number is not stated. Outflows are negative. data_month is the month the data covers (not the publication month).
US$ millions must be converted to billions (e.g. US$495mn = 0.495)."""


def fetch_wgc():
    key = os.environ.get("ANTHROPIC_API_KEY", "").strip()
    if not key:
        raise RuntimeError("needs the ANTHROPIC_API_KEY secret to read the monthly WGC article")
    hist = load(WGC_HIST, [])
    done = {h.get("article") for h in hist}
    today = dt.date.today().replace(day=1)
    errors, added = [], 0
    for back in (range(0, 13) if len(hist) < 6 else (0, 1, 2)):    # أول مرة: سنة كاملة من التقارير الشهرية
        m = add_months(today, -back)
        url = WGC_URL.format(m.year, m.month)
        if url in done:
            continue
        try:
            html = browser_get(url, allow_html=True).content.decode("utf-8", "replace")
        except Exception as e:
            errors.append(f"{m:%Y-%m}: {str(e)[:90]}")
            continue
        text = re.sub(r"<(script|style)[^>]*>.*?</\1>", " ", html, flags=re.S | re.I)
        text = re.sub(r"<[^>]+>", " ", text)
        text = re.sub(r"\s+", " ", text)
        i = text.find("Gold ETF Flows:")
        if i < 0:
            errors.append(f"{m:%Y-%m}: article not found")
            continue
        body = text[i:i + 14000]
        resp = _claude({"model": WGC_MODEL, "max_tokens": 900, "system": WGC_SYSTEM,
                        "messages": [{"role": "user", "content": body}]}, key)
        out = "".join(b.get("text", "") for b in resp.get("content", []) if b.get("type") == "text")
        j = json.loads(out[out.find("{"):out.rfind("}") + 1])
        if not re.fullmatch(r"\d{4}-\d{2}", str(j.get("data_month", ""))):
            errors.append(f"{m:%Y-%m}: no data_month")
            continue
        j["article"] = url
        j["seen_utc"] = dt.datetime.now(dt.timezone.utc).replace(microsecond=0).isoformat()
        hist = [h for h in hist if h.get("data_month") != j["data_month"]] + [j]
        added += 1
        log(f"WGC ok: data month {j['data_month']}")
    hist.sort(key=lambda h: h.get("data_month", ""))
    save(WGC_HIST, hist)
    if not hist:
        raise RuntimeError("WGC: " + (" | ".join(errors) or "nothing found")[:250])
    if not added:
        log("WGC: no new monthly article", ("(" + " | ".join(errors)[:150] + ")") if errors else "")
    return {"wgc_etf": hist[-36:]}


# ---------------------------------------------------------------- SEC 13F (institutions)
F13_BASES = [                                   # SEC غيّرت مسار الملفات الأحدث؛ نجرّب كل المسارات المعروفة
    "https://www.sec.gov/files/structureddata/data/form-13f-data-sets/",
    "https://www.sec.gov/files/datastandardsinnovation/data/form-13f-data-sets/",
    "https://dcm.sec.gov/files/datastandardsinnovation/data/form-13f-data-sets/",
    "https://dcm.sec.gov/files/structureddata/data/form-13f-data-sets/",
]
F13_START = dt.date(2024, 6, 1)
def sec_ua():
    """SEC تشترط User-Agent فيه اسم وبريد للتواصل. يُقرأ البريد من GitHub Secret اسمه SEC_CONTACT إن وُجد."""
    c = " ".join(os.environ.get("SEC_CONTACT", "").replace('"', " ").replace("'", " ").split())   # سطر واحد دون فراغات زائدة
    return f"GoldFlowsDashboard {c}" if "@" in c else "GoldFlowsDashboard abduswaidan-glitch@users.noreply.github.com"


def sec_hint(content):
    t = content[:4000].decode("utf-8", "replace")
    t = re.sub(r"<[^>]+>", " ", t)
    t = re.sub(r"\s+", " ", t).strip()
    for key in ("Undeclared Automated Tool", "Request Rate Threshold", "Access Denied", "Your Request"):
        i = t.find(key)
        if i >= 0:
            return t[i:i + 90]
    return t[:90]


def sec_download(url, path):
    """ينزّل ملف SEC إلى path. يعيد 200 أو 404، أو يرفع خطأ يشرح سبب الرفض."""
    ua, errors = sec_ua(), []
    try:
        with requests.get(url, headers={"User-Agent": ua, "Accept-Encoding": "gzip, deflate"}, stream=True, timeout=600) as r:
            if r.status_code == 404:
                return 404
            if r.status_code == 200:
                with open(path, "wb") as f:
                    for chunk in r.iter_content(1 << 20):
                        f.write(chunk)
                return 200
            errors.append(f"requests HTTP {r.status_code} [{sec_hint(r.raw.read(4000, decode_content=True) or b'')}]")
    except Exception as e:
        errors.append(f"requests: {e}")
    try:
        creq = ensure("curl_cffi.requests", "curl_cffi")
        for imp in ("chrome", "safari"):
            r = creq.get(url, impersonate=imp, headers={"User-Agent": ua, "Accept-Encoding": "gzip, deflate"}, timeout=900)
            if r.status_code == 404:
                return 404
            if r.status_code == 200 and r.content[:2] == b"PK":
                with open(path, "wb") as f:
                    f.write(r.content)
                return 200
            errors.append(f"{imp} HTTP {r.status_code} [{sec_hint(r.content)}]")
    except Exception as e:
        errors.append(f"curl_cffi: {e}")
    raise RuntimeError(" | ".join(errors)[:300])
FUND_CUSIPS = {"78463V107": "GLD", "464285204": "IAU", "464285105": "IAU"}
FUND_NAMES = [
    ("IAUM", r"ISHARES GOLD (TR|TRUST)\W*MICRO"),
    ("GLDM", r"SPDR GOLD MINI|WORLD GOLD TR"),
    ("SGOL", r"ABRDN (PHYSICAL )?GOLD|ABRDN GOLD ETF|ABERDEEN STANDARD GOLD|ETFS GOLD TR"),
    ("AAAU", r"GOLDMAN SACHS PHYSICAL GOLD|PERTH MINT PHYSICAL GOLD"),
    ("BAR", r"GRANITESHARES GOLD"),
]
MAJORS = (r"GOLDMAN SACHS|JPMORGAN|J\.?P\.? ?MORGAN|MORGAN STANLEY|BANK OF AMERICA|BANK AMERICA|MERRILL|CITIGROUP|WELLS FARGO|"
          r"\bUBS\b|BARCLAYS|HSBC|DEUTSCHE BANK|BNP PARIBAS|ROYAL BANK OF CANADA|TORONTO.?DOMINION|BANK OF MONTREAL|SCOTIA|"
          r"BLACKROCK|VANGUARD|STATE STREET|\bFMR\b|FIDELITY|BRIDGEWATER|RENAISSANCE TECH|CITADEL|MILLENNIUM MANAGEMENT|"
          r"SUSQUEHANNA|JANE STREET|TWO SIGMA|D\.? ?E\.? SHAW|PAULSON|SOROS|NORTHERN TRUST|SCHWAB|NOMURA|MIZUHO|MITSUBISHI UFJ|"
          r"SUMITOMO|SOCIETE GENERALE|CREDIT AGRICOLE|JEFFERIES|NORGES BANK|INVESCO|AMERIPRISE|RAYMOND JAMES|LPL FINANCIAL")


def add_months(d, n):
    m = d.month - 1 + n
    return dt.date(d.year + m // 12, m % 12 + 1, 1)


def f13_windows(today):
    out, s = [], F13_START
    while True:
        e = add_months(s, 3) - dt.timedelta(days=1)
        if e >= today - dt.timedelta(days=10):
            break
        name = f"{s.day:02d}{s.strftime('%b').lower()}{s.year}-{e.day:02d}{e.strftime('%b').lower()}{e.year}_form13f.zip"
        out.append((s, e, name))
        s = add_months(s, 3)
    return out


def sec_day(v):
    v = str(v or "").strip()
    for fmt in ("%d-%b-%Y", "%Y-%m-%d", "%m/%d/%Y"):
        try:
            return dt.datetime.strptime(v, fmt).date().isoformat()
        except ValueError:
            pass
    return None


def tsv_rows(zf, suffix):
    import zipfile  # noqa: F401
    name = next((n for n in zf.namelist() if n.upper().endswith(suffix)), None)
    if not name:
        raise RuntimeError(f"{suffix} missing in zip")
    f = io.TextIOWrapper(zf.open(name), encoding="utf-8", errors="replace")
    rd = csv.reader(f, delimiter="\t", quoting=csv.QUOTE_NONE)
    header = [h.strip().upper() for h in next(rd)]
    return header, rd


def fund_of(cusip, issuer, title):
    c = (cusip or "").strip().upper()
    if c in FUND_CUSIPS:
        return FUND_CUSIPS[c]
    u = f"{issuer} {title}".upper()
    if "GOLD" not in u or "MINER" in u:
        return None
    for key, rx in FUND_NAMES:
        if re.search(rx, u):
            return key
    return None


def process_f13_zip(path, hist):
    import zipfile
    csv.field_size_limit(10 ** 8)
    with zipfile.ZipFile(path) as zf:
        h, rd = tsv_rows(zf, "SUBMISSION.TSV")
        ix = {k: h.index(k) for k in ("ACCESSION_NUMBER", "FILING_DATE", "SUBMISSIONTYPE", "CIK", "PERIODOFREPORT") if k in h}
        subs = {}
        for r in rd:
            try:
                subs[r[ix["ACCESSION_NUMBER"]]] = (r[ix["CIK"]].lstrip("0"), sec_day(r[ix["PERIODOFREPORT"]]),
                                                   r[ix["SUBMISSIONTYPE"]].upper(), sec_day(r[ix["FILING_DATE"]]) or "")
            except (IndexError, KeyError):
                continue
        h, rd = tsv_rows(zf, "COVERPAGE.TSV")
        gi = lambda k: h.index(k) if k in h else None  # noqa: E731
        a_i, n_i, t_i, r_i = gi("ACCESSION_NUMBER"), gi("FILINGMANAGER_NAME"), gi("AMENDMENTTYPE"), gi("REPORTTYPE")
        cover = {}
        for r in rd:
            try:
                cover[r[a_i]] = (r[n_i].strip() if n_i is not None else "",
                                 (r[t_i] if t_i is not None else "").upper(), (r[r_i] if r_i is not None else "").upper())
            except IndexError:
                continue
        h, rd = tsv_rows(zf, "INFOTABLE.TSV")
        g = {k: h.index(k) for k in ("ACCESSION_NUMBER", "NAMEOFISSUER", "TITLEOFCLASS", "CUSIP", "VALUE",
                                      "SSHPRNAMT", "SSHPRNAMTTYPE", "PUTCALL") if k in h}
        gold, px = {}, {}
        for r in rd:
            try:
                f = fund_of(r[g["CUSIP"]], r[g["NAMEOFISSUER"]], r[g["TITLEOFCLASS"]])
                if not f or r[g["PUTCALL"]].strip() or r[g["SSHPRNAMTTYPE"]].strip().upper() != "SH":
                    continue
                sh, val = num(r[g["SSHPRNAMT"]]), num(r[g["VALUE"]])
            except (IndexError, KeyError):
                continue
            if not sh or sh <= 0:
                continue
            acc = r[g["ACCESSION_NUMBER"]]
            gold.setdefault(acc, {})
            gold[acc][f] = gold[acc].get(f, 0) + sh
            sub = subs.get(acc)
            if sub and val:
                lst = px.setdefault(sub[1], {}).setdefault(f, [])
                if len(lst) < 400:
                    lst.append(val / sh)

    order = sorted(subs.items(), key=lambda kv: kv[1][3])
    for acc, (cik, period, typ, fdate) in order:
        if not period or not typ.startswith("13F-HR"):
            continue
        name, amend, rtype = cover.get(acc, ("", "", ""))
        if "NOTICE" in rtype:
            continue
        per = hist["periods"].setdefault(period, {"filers": {}, "hold": {}, "px": {}})
        per["filers"][cik] = max(per["filers"].get(cik, ""), fdate)
        if name:
            hist["names"][cik] = name
        funds = gold.get(acc, {})
        if typ == "13F-HR" or "RESTAT" in amend:
            if typ == "13F-HR" or funds:
                if funds:
                    per["hold"][cik] = {k: int(v) for k, v in funds.items()}
                else:
                    per["hold"].pop(cik, None)
        elif "NEW HOLD" in amend and funds:
            cur = per["hold"].setdefault(cik, {})
            for k, v in funds.items():
                cur[k] = int(cur.get(k, 0) + v)
    for period, d in px.items():
        per = hist["periods"].setdefault(period, {"filers": {}, "hold": {}, "px": {}})
        for f, lst in d.items():
            per["px"][f] = (per["px"].get(f, []) + lst)[-400:]
    return len(gold)


def gld_ozps_at(date, table):
    keys = sorted(k for k in table if k <= date[:7])
    if keys:
        return table[keys[-1]]
    years = (dt.date.fromisoformat(date) - dt.date(2004, 11, 18)).days / 365.25
    return 0.1 * (1 - 0.004) ** years                      # تقدير: الرسوم تخفض الذهب لكل سهم 0.4% سنويًا


def build_f13(hist, windows):
    ozt = load(GLD_OZPS, {})
    periods = sorted(hist["periods"])
    if not periods:
        return None
    maxh = max(len(hist["periods"][p]["hold"]) for p in periods)
    periods = [p for p in periods if len(hist["periods"][p]["hold"]) >= 0.3 * maxh]
    kg, conv = {}, {}
    for p in periods:
        per = hist["periods"][p]
        med = {f: statistics.median(v) for f, v in per["px"].items() if v}
        gld_oz = gld_ozps_at(p, ozt)
        gold_px = (med["GLD"] / gld_oz) if med.get("GLD") else None
        c = {"GLD": gld_oz}
        for f, m in med.items():
            if f != "GLD" and gold_px and 500 < gold_px < 30000:
                c[f] = m / gold_px
        conv[p] = c
        kg[p] = {cik: sum(sh * c.get(f, 0) * OZ_KG for f, sh in funds.items()) for cik, funds in per["hold"].items()}

    def val(p, cik):
        if cik in kg[p]:
            return kg[p][cik]
        return 0.0 if cik in hist["periods"][p]["filers"] else None

    def status(prev, cur):
        if cur is None:
            return None
        if prev is None:
            return "first" if cur > 0 else None
        if abs(cur - prev) < 0.5:
            return "same"
        if prev <= 0.5 and cur > 0:
            return "new"
        if prev > 0 and cur <= 0.5:
            return "closed"
        return "up" if cur > prev else "down"

    names, majors = hist["names"], re.compile(MAJORS)
    done = set(hist["done"])
    out_periods, keep = [], set()
    for i, p in enumerate(periods):
        prev_p = periods[i - 1] if i else None
        ciks = set(kg[p]) | (set(kg[prev_p]) if prev_p else set())
        moves = []
        for cik in ciks:
            cur = val(p, cik)
            prev = val(prev_p, cik) if prev_p else None
            st = status(prev, cur)
            if st in ("new", "up", "down", "closed") or (st == "first" and prev_p):
                moves.append({"c": cik, "n": names.get(cik, cik), "a": round(prev or 0), "b": round(cur), "s": st})
        buys = sorted([m for m in moves if m["b"] > m["a"]], key=lambda m: m["a"] - m["b"])
        sells = sorted([m for m in moves if m["b"] < m["a"]], key=lambda m: m["b"] - m["a"])
        deadline = dt.date.fromisoformat(p) + dt.timedelta(days=45)
        complete = any(s <= deadline <= e and n in done for s, e, n in windows)
        by_fund = {}
        for cik, funds in hist["periods"][p]["hold"].items():
            for f, sh in funds.items():
                by_fund[f] = by_fund.get(f, 0) + sh * conv[p].get(f, 0) * OZ_KG
        out_periods.append({
            "p": p, "total": round(sum(kg[p].values())), "holders": len(kg[p]), "complete": complete,
            "funds": {f: round(v) for f, v in by_fund.items()},
            "buy": round(sum(m["b"] - m["a"] for m in buys)), "sell": round(sum(m["a"] - m["b"] for m in sells)),
            "n": {k: sum(1 for m in moves if m["s"] == k) for k in ("new", "first", "up", "down", "closed")},
            "buyers": buys[:15], "sellers": sells[:15],
            "opened": [m for m in buys if m["s"] in ("new", "first")][:8], "closed": [m for m in sells if m["s"] == "closed"][:8],
        })
        for lst in (buys[:15], sells[:15]):
            keep.update(m["c"] for m in lst)
    peak = {}
    for p in periods:
        for cik, v in kg[p].items():
            peak[cik] = max(peak.get(cik, 0), v)
    keep.update(sorted(peak, key=lambda c: -peak[c])[:250])
    keep.update(c for c in peak if majors.search(names.get(c, "").upper()))
    managers = {}
    for cik in keep:
        ser, prev = [], None
        for p in periods:
            v = val(p, cik)
            ser.append([p, None if v is None else round(v), status(prev, v), hist["periods"][p]["hold"].get(cik, {})])
            if v is not None:
                prev = v
        managers[cik] = {"n": names.get(cik, cik), "m": bool(majors.search(names.get(cik, "").upper())), "s": ser}
    return {"periods": out_periods, "managers": managers, "conv": conv}


def fetch_f13():
    import tempfile
    hist = load(F13_HIST, {"done": [], "periods": {}, "names": {}})
    windows = f13_windows(dt.date.today())
    todo = [w for w in windows if w[2] not in hist["done"]]
    errors = []
    log(f"13F user-agent: {'contact from SEC_CONTACT secret' if '@' in os.environ.get('SEC_CONTACT', '') else sec_ua()} "
        f"(one line, {len(sec_ua())} chars)")
    for s, e, name in todo:
        path = os.path.join(tempfile.gettempdir(), name)
        try:
            code, where = 404, ""
            for base in F13_BASES:
                code = sec_download(base + name, path)
                if code == 200:
                    where = base.split("/")[2] + "/" + base.split("/")[4]
                    break
            if code == 404:
                log(f"13F {name}: not published yet")
                continue
            n = process_f13_zip(path, hist)
            os.unlink(path)
            hist["done"].append(name)
            save(F13_HIST, hist)
            log(f"13F {name}: {n} filings with gold ETF positions ({where})")
        except Exception as ex:
            errors.append(f"{name}: {ex}")
            log("13F", name, "FAILED:", ex)
            if len(errors) >= 2 and not hist["done"]:
                log("13F: stopping early, SEC is refusing every download")
                break
    out = build_f13(hist, windows)
    if not out:
        raise RuntimeError("13F: no data — " + " | ".join(errors)[:220])
    last = out["periods"][-1]
    log(f"13F ok: {len(out['periods'])} quarters, latest {last['p']}, {len(out['managers'])} managers kept")
    if errors:
        log("13F partial errors:", " | ".join(errors)[:300])
    try:
        out["types"] = classify_f13(out)
    except Exception as e:
        log("13F institution types FAILED:", _err(e))
        out["types"] = load(F13_TYPES, {})
    return {"f13": out}


# ---------------------------------------------------------------- إفصاحات 13F المفردة فور نشرها (المرحلة 3ب من «الرصد المبكر»)
# الملف المجمّع يصل بعد نهاية موسم الإفصاح بأسابيع. هنا نقرأ إفصاحات المؤسسات المتتبَّعة نفسها من فهرس EDGAR اليومي
# وقت نشرها. أرقام رسمية لا تقدير، لكنها جزئية: من لم يودع بعد لا يُحسب خارجًا من الذهب.
# الطريقة تتحقق من نفسها: الربع الذي وصل ملفه المجمّع يُعاد بناؤه من الإفصاحات المفردة ويُقارن به مؤسسةً مؤسسة.
F13_EARLY = os.path.join("data", "f13_early.json")
EDGAR = "https://www.sec.gov/Archives/"
F13_EARLY_BUDGET = 60                                       # طلبات SEC في التشغيل الواحد
F13_EARLY_MATCH = (0.95, 0.02)                              # بوابة العرض: حصة المؤسسات المطابقة للملف المجمّع، وأقصى فرق في مجموع الكيلوغرام


def sec_text(url):
    """نص من أرشيف EDGAR بتعريف المنصة المعلن (sec_ua). يعيد None حين لا يوجد الملف، ويرفع خطأ يشرح أي رفض آخر.
    «لا يوجد» = 404، أو 403 بجسم XML من مخزن الملفات (AccessDenied/NoSuchKey). صفحة حظر SEC نفسها HTML وتبقى خطأ."""
    r = requests.get(url, headers={"User-Agent": sec_ua(), "Accept-Encoding": "gzip, deflate"}, timeout=300)
    if r.status_code == 404 or (r.status_code == 403 and re.search(rb"<Code>\s*(AccessDenied|NoSuchKey)\s*</Code>", r.content[:2000])):
        return None
    if r.status_code != 200:
        raise RuntimeError(f"SEC HTTP {r.status_code} [{sec_hint(r.content)}]")
    return r.content.decode("latin-1")


def edgar_daily_13f(text, tracked):
    """صفوف 13F-HR و13F-HR/A للمؤسسات المتتبَّعة من فهرس EDGAR اليومي: [CIK، تاريخ الإيداع، مسار الملف، النوع]."""
    if "Form Type" not in text or "File Name" not in text:
        raise RuntimeError("EDGAR daily index: unexpected layout")
    rows = []
    for line in text.splitlines():
        m = re.match(r"(13F-HR(?:/A)?)\s+.*?\s+(\d+)\s+(\d{8})\s+(edgar/data/\S+\.txt)\s*$", line)
        if m and m[2] in tracked:
            rows.append([m[2], f"{m[3][:4]}-{m[3][4:6]}-{m[3][6:]}", m[4], m[1]])
    return rows


def parse_13f_filing(text):
    """ملف الإيداع الكامل لإفصاح 13F → (ربع التقرير، نوع التعديل، نوع التقرير، {صندوق: أسهم}، عدد صفوف الجدول).
    القواعد نفسها في الملف المجمّع (process_f13_zip): أسهم فقط (SH)، بلا عقود خيارات، وصناديق الذهب المعروفة."""
    def tag(name, s):
        m = re.search(rf"<(?:\w+:)?{name}>\s*([^<]*?)\s*</(?:\w+:)?{name}>", s, re.I)
        return m[1] if m else ""
    m = re.search(r"CONFORMED PERIOD OF REPORT:\s*(\d{8})", text)
    period = f"{m[1][:4]}-{m[1][4:6]}-{m[1][6:]}" if m else None
    funds, n = {}, 0
    for row in re.findall(r"<(?:\w+:)?infoTable>(.*?)</(?:\w+:)?infoTable>", text, re.S | re.I):
        n += 1
        f = fund_of(tag("cusip", row), html.unescape(tag("nameOfIssuer", row)), html.unescape(tag("titleOfClass", row)))
        if not f or tag("putCall", row) or tag("sshPrnamtType", row).upper() != "SH":
            continue
        sh = num(tag("sshPrnamt", row))
        if sh and sh > 0:
            funds[f] = funds.get(f, 0) + int(sh)
    cover = text[:text.find("INFORMATION TABLE")] if "INFORMATION TABLE" in text else text[:200_000]   # صفحة الغلاف تسبق الجدول
    return period, tag("amendmentType", cover).upper(), tag("reportType", cover).upper(), funds, n


def f13_apply(job, cik, date, form, text):
    """يطبّق إفصاحًا على حيازات الربع: الأصل و«إعادة البيان» يحلان محل ما قبلهما، و«حيازات جديدة» تُضاف.
    تعديل بلا أصل مقروء قبله (حيازات جديدة، أو إعادة بيان بلا صناديق ذهب) لا يجعل المؤسسة «مودِعة»: حيازتها ناقصة
    وكانت ستظهر بائعة. يُسجَّل تعذّرًا وتبقى المؤسسة في عداد من لم يودع."""
    period, amend, rtype, funds, n = parse_13f_filing(text)
    if not period:
        return "no report period"
    if period != job["quarter"] or "NOTICE" in rtype:
        return None                                         # ربع آخر، أو إشعار بأن مديرًا آخر يفصح عن الحيازات
    if not n and form == "13F-HR":
        return "no holdings table parsed"
    if form != "13F-HR" and cik not in job["filed"] and not ("RESTAT" in amend and funds):
        return "amendment without a readable original"
    job["filed"][cik] = max(job["filed"].get(cik, ""), date)
    if form == "13F-HR" or "RESTAT" in amend:
        if form == "13F-HR" or funds:
            job["hold"][cik] = funds
    elif "NEW HOLD" in amend and funds:
        cur = job["hold"].setdefault(cik, {})
        for k, v in funds.items():
            cur[k] = cur.get(k, 0) + v
    return None


def f13_window(quarter, today):
    """أيام العمل التي يُفحص فهرسها لربع ما: من اليوم التالي لنهايته حتى نهاية الشهر الثاني بعده (نافذة الملف المجمّع)، وحتى أمس."""
    d = dt.date.fromisoformat(quarter) + dt.timedelta(days=1)
    end = min(add_months(d, 2) - dt.timedelta(days=1), today - dt.timedelta(days=1))
    out = []
    while d <= end:
        if d.weekday() < 5:
            out.append(d.isoformat())
        d += dt.timedelta(days=1)
    return out


def f13_early_step(state, quarters, tracked, today, get, budget=F13_EARLY_BUDGET):
    """يتقدّم بعدد محدود من الطلبات: ملف في الطابور أولًا ثم فهرس اليوم التالي، فيبقى التطبيق بترتيب الإيداع.
    `quarters` = (الربع الذي وصل ملفه المجمّع، الربع الجاري)، والجاري يُخدم أولًا. `get(url)` يعيد النص أو None عند 404.
    خطأ في ملف واحد يُسجَّل ولا يوقف الباقي؛ رفض SEC يرفع خطأ ويوقف التشغيل."""
    jobs = state.setdefault("jobs", {})
    for q in list(jobs):
        if q not in quarters:
            del jobs[q]
    for q in reversed(quarters):
        # قائمة المتتبَّعين تُثبَّت عند بدء الربع: من يُضاف لاحقًا لم تُفحص أيامه السابقة، فلا يُحسب فرقًا
        job = jobs.setdefault(q, {"quarter": q, "tracked": sorted(tracked), "days": [], "missing": [], "queue": [], "seen": [],
                                  "filed": {}, "hold": {}, "failed": []})
        mine, todo = set(job["tracked"]), [d for d in f13_window(q, today) if d not in job["days"]]
        while budget > 0 and (job["queue"] or todo):
            budget -= 1
            if job["queue"]:
                cik, date, path, form = job["queue"][0]
                text = get(EDGAR + path)                    # رفض SEC أو انقطاع يوقف التشغيل هنا ويُعاد الملف نفسه في التشغيل التالي
                try:
                    why = "file not found" if text is None else f13_apply(job, cik, date, form, text)
                except Exception as e:                      # ملف ببنية غير متوقعة لا يسدّ الطابور
                    why = "unreadable: " + _err(e)
                if why:
                    job["failed"] = (job["failed"] + [[cik, date, path, why]])[-40:]
                job["queue"].pop(0)
                continue
            day = todo[0]
            text = get(f"{EDGAR}edgar/daily-index/{day[:4]}/QTR{(int(day[5:7]) - 1) // 3 + 1}/form.{day.replace('-', '')}.idx")
            if text is None:
                if (today - dt.date.fromisoformat(day)).days < 4:
                    break                                   # فهرس الأيام الأخيرة قد يتأخر: يُعاد في تشغيل لاحق
                job["missing"].append(day)                  # عطلة رسمية بلا فهرس
                if len(job["missing"]) >= 6 and len(job["missing"]) > len(job["days"]):
                    job["days"], job["missing"] = [], []    # كل الأيام بلا فهرس: العنوان تغيّر على الأرجح، فلا يُعتمد شيء
                    raise RuntimeError("EDGAR daily index: not found for 6 business days in a row, the address may have changed")
            else:
                for row in edgar_daily_13f(text, mine):
                    if row[2] not in job["seen"]:
                        job["seen"].append(row[2])
                        job["queue"].append(row)
            job["days"].append(day)
            todo.pop(0)
    return state


def f13_early_view(state, quarters, hist, conv, today):
    """ما يُعرض: تغطية الربع الجاري بالعدد وبالحجم، وتغيّر حيازة من أودعوا بالأسهم محوَّلة إلى كيلوغرام بمعامل ثابت
    لكل صندوق، فارتفاع السعر وحده لا يظهر شراءً؛ ومعه نتيجة مطابقة آخر ربع وصل ملفه المجمّع."""
    kg = lambda funds: sum(sh * conv.get(f, 0) * OZ_KG for f, sh in (funds or {}).items())
    names = hist.get("names") or {}
    base_q, live_q = quarters
    base, live = state["jobs"][base_q], state["jobs"][live_q]
    bulk = (hist.get("periods") or {}).get(base_q) or {"filers": {}, "hold": {}}

    def progress(job, q):
        return {"days_done": len(job["days"]), "days": len(f13_window(q, today)), "queue": len(job["queue"]), "failed": len(job["failed"])}

    p = progress(base, base_q)
    check = {"quarter": base_q, **p, "done": p["days_done"] >= p["days"] > 0 and not p["queue"]}
    if check["done"]:
        both = [c for c in base["tracked"] if c in base["filed"] or c in bulk["filers"]]
        diffs = []
        for c in both:
            a, b = base["hold"].get(c) or {}, bulk["hold"].get(c) or {}
            if a != b:
                why = "not_in_index" if c not in base["filed"] else "not_in_bulk" if c not in bulk["filers"] else "shares_differ"
                diffs.append({"c": c, "n": names.get(c, c), "why": why, "early_kg": round(kg(a)), "bulk_kg": round(kg(b))})
        diffs.sort(key=lambda x: -abs(x["early_kg"] - x["bulk_kg"]))
        ek, bk = sum(kg(base["hold"].get(c)) for c in both), sum(kg(bulk["hold"].get(c)) for c in both)
        # البوابة بالعدد وبالحجم معًا: 95% من المؤسسات لا تكفي إن كان الفرق في أكبرها
        check.update(compared=len(both), equal=len(both) - len(diffs), diffs=diffs[:15], early_kg=round(ek), bulk_kg=round(bk),
                     why={w: sum(x["why"] == w for x in diffs) for w in ("not_in_index", "not_in_bulk", "shares_differ")},
                     ok=bool(both) and (len(both) - len(diffs)) / len(both) >= F13_EARLY_MATCH[0] and bk > 0 and abs(ek - bk) / bk <= F13_EARLY_MATCH[1])
    tracked = live["tracked"]
    prev = {c: kg(bulk["hold"].get(c)) for c in tracked}
    filed, total_prev = [c for c in tracked if c in live["filed"]], sum(prev.values())
    # من لم يفصح في الربع السابق حيازته السابقة مجهولة لا صفر: لا يدخل حساب التغيّر، وإلا ظهرت حيازته كلها شراءً
    rows = [{"c": c, "n": names.get(c, c), "a": round(prev[c]), "b": round(kg(live["hold"].get(c))), "d": live["filed"][c]}
            for c in filed if c in bulk["filers"]]
    rows.sort(key=lambda r: -abs(r["b"] - r["a"]))
    shown = bool(check.get("ok"))                           # قبل نجاح المطابقة لا يُكتب أي رقم حيازة للربع الجاري، لا في الصفحة ولا في الملف
    return {"quarter": live_q, "base": base_q, "tracked": len(tracked), "filed": len(filed), "no_prev": len(filed) - len(rows),
            "latest_filed": max(live["filed"].values(), default=None),
            "filed_share": round(sum(prev[c] for c in filed) / total_prev, 4) if total_prev else None,
            "prev_kg": sum(r["a"] for r in rows) if shown else None, "now_kg": sum(r["b"] for r in rows) if shown else None,
            "movers": rows[:12] if shown else [], **progress(live, live_q), "check": check}


def fetch_f13_early():
    import time
    f13 = load(OUT, {}).get("f13") or {}
    tracked, periods = sorted(f13.get("managers") or {}), f13.get("periods") or []
    if not tracked or not periods:
        raise RuntimeError("13F early: no tracked institutions yet (the quarterly file comes first)")
    base_q = periods[-1]["p"]
    live_q = (add_months(dt.date.fromisoformat(base_q) + dt.timedelta(days=1), 3) - dt.timedelta(days=1)).isoformat()
    state, today = load(F13_EARLY, {}), dt.date.today()

    def get(url):
        time.sleep(0.2)                                     # أقل بكثير من حد SEC (10 طلبات في الثانية)
        return sec_text(url)
    try:
        f13_early_step(state, (base_q, live_q), set(tracked), today, get)
    finally:
        save(F13_EARLY, state)                              # ما أُنجز يبقى ولو رُفض طلب في منتصف التشغيل
    out = f13_early_view(state, (base_q, live_q), load(F13_HIST, {}), (f13.get("conv") or {}).get(base_q) or {}, today)
    log(f"13F early ok: {live_q} filed {out['filed']}/{out['tracked']}; check {base_q} days {out['check']['days_done']}/{out['check']['days']}"
        + (f", equal {out['check']['equal']}/{out['check']['compared']}" if out["check"]["done"] else ""))
    return {"f13_early": {"asof": today.isoformat(), **out}}


F13_KINDS = ("bank", "asset_manager", "hedge_fund", "private_equity", "wealth", "broker", "insurance", "pension",
             "sovereign", "endowment", "family_office", "other")
F13_TYPE_SYSTEM = """Classify each institution that files SEC Form 13F by its main business, from its name and your knowledge.
Categories: bank (commercial/universal bank or bank holding company, including its trust arm), asset_manager (mutual fund,
ETF or institutional asset manager), hedge_fund, private_equity (private equity, private credit, alternative asset manager),
wealth (registered investment adviser, private wealth or financial planning firm), broker (broker-dealer or market maker),
insurance, pension (pension or retirement fund), sovereign (central bank, sovereign wealth fund, government entity),
endowment (university endowment or charitable foundation), family_office, other.
Return ONLY one JSON object mapping each id to one category, e.g. {"123": "bank"}."""


def classify_f13(out):
    """نوع كل مؤسسة (بنك، صندوق تحوّط، مدير أصول...) يصنّفه Claude Haiku مرة واحدة من اسمها، ويُحفظ ليُعاد استخدامه."""
    types = load(F13_TYPES, {})
    names = {cik: m["n"] for cik, m in (out.get("managers") or {}).items()}
    for q in out.get("periods") or []:
        for key in ("buyers", "sellers", "opened", "closed"):
            for m in q.get(key) or []:
                names.setdefault(m["c"], m["n"])
    todo = [c for c in names if c not in types]
    key = os.environ.get("ANTHROPIC_API_KEY", "").strip()
    if todo and key:
        for i in range(0, len(todo), 80):
            batch = todo[i:i + 80]
            # تصنيف بسيط: بلا تفكير مطوّل كي لا يستهلك حدّ Tokens قبل كتابة الجواب
            resp = _claude({"model": WGC_MODEL, "max_tokens": 8000, "thinking": {"type": "disabled"}, "system": F13_TYPE_SYSTEM,
                            "messages": [{"role": "user", "content": "\n".join(f"{c}|{names[c]}" for c in batch)}]}, key)
            txt = "".join(b.get("text", "") for b in resp.get("content", []) if b.get("type") == "text")
            if "{" not in txt:
                raise RuntimeError(f"no JSON in reply (stop_reason {resp.get('stop_reason')})")
            got = json.loads(txt[txt.find("{"):txt.rfind("}") + 1])
            types.update({c: (got.get(c) if got.get(c) in F13_KINDS else "other") for c in batch if c in got})
            save(F13_TYPES, types)
        log(f"13F institution types: classified {len(todo)} new institutions")
    return {c: types[c] for c in names if c in types}


# ---------------------------------------------------------------- AI daily report (Claude API)
AI_HIST = os.path.join("data", "ai_history.json")
AI_MODEL = os.environ.get("AI_MODEL", "moonshotai/kimi-k3.1-pro")   # 8 ديسمبر، اختيار عبدو: معرّف فيه / = OpenRouter
AI_EFFORT = os.environ.get("AI_EFFORT", "medium")       # OpenRouter: نصيب التفكير من max_tokens (medium نحو النصف)؛ xhigh يأخذ 95% فيُقطع الـ JSON
AI_RESEARCH_LOG = os.path.join("data", "ai_research_log.json")
OWNER_PROMPT = os.path.join("prompts", "fable.md")        # تعليمات صاحب المنصة، يعدّلها من GitHub مباشرة
# مرحلة الاكتشاف: Fable يبحث وحده (تقرير يوميًا بعد الإغلاق الأمريكي) ونسجّل كل بحث، لنعرف ما يحتاجه كل قسم
# قبل نقل البحث إلى نموذج أرخص. تنتهي بعد أول تقرير يطلقه COT جديد من DISCOVERY_COT_FROM فصاعدًا
# (تقرير الجمعة)، أو عند DISCOVERY_END إن تأخر COT. يوم الجمعة لا تقرير مجدول: ننتظر COT.
DISCOVERY_COT_FROM = "2026-10-30"
DISCOVERY_END = "2026-11-03"
DISCOVERY_HOUR_UTC = 21
DISCOVERY_SEARCHES = 8
AI_SEARCHES = 0                          # عمليات البحث في التقرير اليومي بعد انتهاء مرحلة الاكتشاف
AI_KEEP = 14                             # التقارير المحفوظة في الصفحة
AI_RETRY_MINUTES = 25                    # بعد فشل التقرير: المحاولة في التحديث التالي (كل 30 دقيقة). 25 لا 30: بدء التحديث يتقدم أو يتأخر ثواني
AI_RETRY_MAX = 2                         # محاولتان إضافيتان على الأكثر في يوم نيويورك؛ بعدهما يتوقف المجدول حتى ينجح تقرير (8 ديسمبر)، واليدوي يبقى متاحًا
# بصمة الإعداد: ما يغيّر مدخل التقرير أو طريقة كتابته دون أن يغيّر نص التعليمات (فلا تلتقطه بصمة prompt). كل تعديل من هذا
# النوع يضيف اسمه هنا، فيُحفظ مع كل توقع ويُقسَّم سجل الأداء حسبه (by_config) بدل فصل التعديلات بالأيام.
AI_INPUT_FEATURES = ()


def report_config(structured):
    """وصف قصير للإعداد الذي كُتب به التقرير، مثل «schema» أو «schema+oil» أو «text»."""
    return "+".join(("schema" if structured else "text",) + tuple(AI_INPUT_FEATURES))
# التقرير اليومي: أيام العمل الساعة 9:00 نيويورك، أي قبل نصف ساعة من الافتتاح، بعد أن تكون بيانات الأمس كلها قد وصلت
# (OI، ETF، COMEX...) وبعد إصدارات 8:30 نيويورك (NFP وCPI وغيرها). التوقيت بنيويورك لا بفيينا، لأن فارق الساعات بين
# المدينتين يتغير مع توقيت الصيف في كل منهما؛ فيينا تبقى 15:00 في معظم السنة، لكنها 14:00 في فترة بين مارس وأبريل.
# وقبل افتتاح نيويورك بساعتين. التقارير الكبرى (COT وغيرها) لا تطلق تقريرًا فوريًا: تُجمع وتظهر في التقرير التالي.
VIENNA = ZoneInfo("Europe/Vienna")
DAILY_REPORT_NY = (9, 0)
# أيام لا يُكتب فيها التقرير الذكي اليومي (بقرار عبدو، 8 ديسمبر)، فوق السبت والأحد: عطل بورصة نيويورك (nyse.com)،
# وعطل بنوك الاحتياطي الفيدرالي (federalreserve.gov، K.8)، وعطل بنوك إنجلترا وويلز حيث سوق لندن للذهب (gov.uk).
# shortcut: قائمة ثابتة حتى نهاية 2027؛ تُمدَّد كل سنة، ويحذّر السجل حين تنتهي.
# من 26 ديسمبر: العطل نفسها مفصولة حسب السوق (تقويم الأسواق)، وقائمة التقرير اتحادها. عطلة السبت: بورصة نيويورك تغلق
# الجمعة قبلها وبنوك الاحتياطي الفيدرالي تبقى مفتوحة؛ وبنوك إنجلترا تعوّض عطلة السبت أو الأحد بيوم العمل التالي.
MARKET_HOLIDAYS = {
    "nyse": {"2026-12-25", "2027-01-01", "2027-01-18", "2027-02-15", "2027-03-26", "2027-05-31", "2027-06-18",
             "2027-07-05", "2027-09-06", "2027-11-25", "2027-12-24"},
    "us_bank": {"2026-12-25", "2027-01-01", "2027-01-18", "2027-02-15", "2027-05-31", "2027-07-05", "2027-09-06",
                "2027-10-11", "2027-11-11", "2027-11-25"},
    "uk_bank": {"2026-12-25", "2026-12-28", "2027-01-01", "2027-03-26", "2027-03-29", "2027-05-03", "2027-05-31",
                "2027-08-30", "2027-12-27", "2027-12-28"},
}
REPORT_HOLIDAYS = set().union(*MARKET_HOLIDAYS.values())
# تقويم CME لعقد GC (26 ديسمبر): أيام من الاثنين إلى الجمعة بلا تاريخ تداول (لا تسوية ولا تقرير حجم)، من خدمة ساعات
# التداول في cmegroup.com. في أغلبها يتداول Globex ساعات ويُؤرَّخ تداوله بيوم العمل التالي. جدول مستقل عن MARKET_HOLIDAYS
# كي لا تتغير قائمة التقرير ولا شريط العطلة. shortcut: 2026 و2027 فقط، وخارجهما كل يوم من الاثنين إلى الجمعة جلسة؛ يُمدَّد كل سنة.
CME_HOLIDAYS = {"2026-01-01", "2026-01-19", "2026-02-16", "2026-04-03", "2026-05-25", "2026-06-19", "2026-07-03", "2026-09-07",
                "2026-11-26", "2026-12-25", "2027-01-01", "2027-01-18", "2027-02-15", "2027-03-26", "2027-05-31", "2027-06-18",
                "2027-07-05", "2027-09-06", "2027-11-25", "2027-12-24"}


def is_session(day, market="nyse"):
    """هل هذا التاريخ يوم عمل في السوق: من الاثنين إلى الجمعة وليس عطلة في MARKET_HOLIDAYS، أو في CME_HOLIDAYS للسوق "cme".
    shortcut: الجدول يبدأ 25 ديسمبر 2026 وينتهي آخر 2027، وخارجه كل يوم من الاثنين إلى الجمعة يوم عمل؛ يُمدَّد مع قائمة التقرير."""
    return day.weekday() < 5 and day.isoformat()[:10] not in (CME_HOLIDAYS if market == "cme" else MARKET_HOLIDAYS[market])


def upcoming_holidays(today):
    """لشريط العطلة في الصفحة (data.market_holidays): أقرب ثلاث عطل في كل سوق، من اليوم فصاعدًا. ثلاث لا واحدة كي تبقى
    القائمة صالحة إن تأخر التحديث أيامًا."""
    return {m: sorted(d for d in days if d >= today.isoformat())[:3] for m, days in MARKET_HOLIDAYS.items()}


class _AIWait(Exception):
    pass


class AIReportError(RuntimeError):
    """فشل في التقرير بوصف آمن للنشر: النوع وتفاصيل بنيوية فقط (الموضع والطول والبصمة)، بلا أي حرف من ردّ النموذج."""
    def __init__(self, kind, detail):
        super().__init__(detail)
        self.kind = kind


def _reply_meta(text, resp):
    """وصف ردّ النموذج دون محتواه: الطول، وسبب التوقف (قيمة من الـ API)، وبصمة تميّز ردًّا عن آخر."""
    stop = re.sub(r"[^a-z_]", "", str((resp or {}).get("stop_reason")))[:20]
    return f"len {len(text)}, stop {stop}, sha {hashlib.sha256(text.encode('utf-8')).hexdigest()[:12]}"


def _ai_failure(e):
    """(النوع، وصف آمن) لأي فشل في مسار التقرير. سجل Actions وstatus.json وstate.json عامة، فلا يدخلها نص من ردّ
    النموذج ولا من مدخله (وفيه الحزم المخفية) ولا من جسم خطأ الخادم: اسم الخطأ وموضعه فقط."""
    if isinstance(e, AIReportError):
        return e.kind, str(e)
    if isinstance(e, ClaudeHTTPError):
        return "http", f"http: {e.tag()}"
    if isinstance(e, requests.RequestException):
        return "network", f"network: {type(e).__name__}"
    tb = traceback.extract_tb(e.__traceback__)
    return "other", f"other: {type(e).__name__}" + (f" at {tb[-1].name}:{tb[-1].lineno}" if tb else "")


def _ai_fail_status(fail, last_ok):
    """حالة فشل التقرير كما تُنشر في status.json: في تشغيل الفشل وفي كل تشغيل بعده حتى ينجح تقرير.
    retry_pending = ينتظر محاولة أخرى اليوم؛ report_failed = لا محاولة أخرى اليوم. last_ok = آخر تقرير ناجح، وهو المعروض."""
    return {"ok": False, "state": "retry_pending" if fail.get("retry_after") else "report_failed",
            "checked": fail.get("at"), "kind": fail.get("kind"), "attempts": fail.get("attempts"),
            "max_attempts": 1 + AI_RETRY_MAX, "error": fail.get("error"),
            "failed_since": fail.get("since") or fail.get("at"), "retry_after": fail.get("retry_after"),
            **({"last_ok": last_ok} if last_ok else {})}
AI_URL = "https://api.anthropic.com/v1/messages"
OPENROUTER_URL = "https://openrouter.ai/api/v1/chat/completions"
AI_LANGS = ("ar",)                      # المنصة بالعربية فقط


def _t(kg):
    return round(kg / 1000, 2)


def _cot_index(recs, weeks):
    r = cot_since(recs, weeks)                     # نافذة زمنية: مع إصدارين أسبوعيًا لا يساوي الصف أسبوعًا
    nets = [x[1] - x[2] for x in r]
    lo, hi = min(nets), max(nets)
    return round((nets[-1] - lo) / (hi - lo) * 100) if hi > lo else 50


def _flow(series, n):
    if len(series) <= n:
        return None
    return _t(series[-1][1] - series[-1 - n][1])


# ---------------------------------------------------------------- hidden correlation pack (for the AI only)
CORR_EXTRA = (("oil", "CL=F"), ("silver", "SI=F"), ("platinum", "PL=F"))
CORR_EXPECT = {"real_yield": -1, "dollar": -1, "oil": 1, "silver": 1, "platinum": 1, "nq": 0, "vix": 0}


def _pair_rets(g, f, kind):
    """تغيرات يومية للذهب (٪) وللعامل على التواريخ المشتركة فقط. kind: pct للأسعار، diff للعوائد وVIX."""
    ds = sorted(set(g) & set(f))
    out = []
    for a, b in zip(ds, ds[1:]):
        if g[a] and f[a]:
            x = (g[b] / g[a] - 1) * 100
            y = (f[b] / f[a] - 1) * 100 if kind == "pct" else f[b] - f[a]
            out.append((b, x, y))
    return out


def _corr(xs, ys):
    n = len(xs)
    if n < 10:
        return None
    mx, my = sum(xs) / n, sum(ys) / n
    sxy = sum((a - mx) * (b - my) for a, b in zip(xs, ys))
    sxx = sum((a - mx) ** 2 for a in xs)
    syy = sum((b - my) ** 2 for b in ys)
    return round(sxy / math.sqrt(sxx * syy), 2) if sxx and syy else None


def _corr_state(c, sign, n=60):
    if c is None:
        return None
    cr = 1.96 / math.sqrt(n)
    if sign == 0:
        return "moves_with_gold" if c >= cr else "moves_against_gold" if c <= -cr else "no_clear_link"
    return "normal" if c * sign >= cr else "inverted" if c * sign <= -cr else "weak"


def _ols2(win):
    """انحدار العمود الأول على الثاني والثالث بثابت: (b1, b2, R²)، أو None إن تعذّر."""
    n = len(win)
    my, m1, m2 = (sum(r[i] for r in win) / n for i in range(3))
    v1 = sum((r[1] - m1) ** 2 for r in win) / n
    v2 = sum((r[2] - m2) ** 2 for r in win) / n
    c12 = sum((r[1] - m1) * (r[2] - m2) for r in win) / n
    cy1 = sum((r[0] - my) * (r[1] - m1) for r in win) / n
    cy2 = sum((r[0] - my) * (r[2] - m2) for r in win) / n
    vy = sum((r[0] - my) ** 2 for r in win) / n
    den = v1 * v2 - c12 ** 2
    if not den or not vy:
        return None
    b1, b2 = (cy1 * v2 - cy2 * c12) / den, (cy2 * v1 - cy1 * c12) / den
    return b1, b2, (b1 * cy1 + b2 * cy2) / vy


# القوة المتبقية للذهب (المرحلة 5 من خطة «الرصد المبكر»): الجزء من حركة الذهب الذي لا يفسّره العائد الحقيقي والدولار.
# مواصفة الاختبار أدناه كُتبت وأُودعت قبل تشغيله على البيانات الحقيقية، ولا تُغيَّر بعد رؤية النتيجة.
RESID_FIT = 120          # جلسات تُقدَّر عليها المعاملات، كلها قبل اليوم الذي تُطبَّق عليه
RESID_SUMS = (5, 20, 60) # 5 للعرض؛ 20 و60 هما النافذتان المختبَرتان
RESID_MAX_GAP = 7        # أيام تقويمية: أطول عطلة بين جلستين. خطوة أطول ليست جلسة
RESID_TEST = {
    "windows": (20, 60),  # الإشارة: مجموع الجزء غير المفسَّر في آخر 20 جلسة، وفي آخر 60
    "ahead_days": 14,     # النتيجة: تغير الذهب من إغلاق الدخول إلى إغلاق أول جلسة عند أو بعد 14 يومًا تقويميًا منه
    # تعديل معلن بعد التشغيل الأول (26 ديسمبر، ملاحظة «المحاسب GOLD»، قاعدة وقت التوفر ق8 في الخطة): عائد اليوم يُنشر
    # مساءه أو في اليوم التالي، فالإشارة حتى يوم t لا تُعرف عند إغلاقه. الدخول صار إغلاق الجلسة التالية. قُرّر قبل
    # رؤية نتيجته، ونتيجة المواصفة الأولى (الدخول عند إغلاق t) مسجلة في docs/OPERATIONS.md.
    # تعديل معلن ثانٍ (26 ديسمبر، ملاحظة «المبرمج GOLD» في مراجعة المرحلة 6، القاعدة نفسها): مصدر المنصة للعائد الحقيقي
    # (FRED) يتأخر يوم عمل إلى يومين (nowcast_real_yield)، وينشر بعد إغلاق الذهب. افتراض متحفظ مكتوب، لا وقت نشر مقيس:
    # قيمة يوم t تصل قبل إغلاق ثالث جلسة بعده. الدخول صار ذلك الإغلاق. قُرّر قبل رؤية نتيجته، والنتيجتان السابقتان مسجلتان.
    "entry_lag": 3,
    # حد أدنى أُضيف بعد التشغيل الأول (ملاحظة «المبرمج GOLD»: بلا حد كان الحكم ممكنًا على أربع مشاهدات). 30 هو حد
    # «ميزة Long» في المادة 19. عيّنتا التشغيل الأول (103 و35) فوقه، فلم يغيّر نتيجة.
    "min_n": 30,
    # العيّنة: مشاهدة كل نافذة كاملة (كل 20 جلسة للأولى وكل 60 للثانية)، فلا تتداخل إشارتان ولا نتيجتان،
    # ونطاق الثقة الطبيعي لا يضيق بتكرار المعلومة نفسها. الثمن عدد أقل.
    "alpha": 0.05,        # دلالة على مستوى العائلة، بتصحيح Holm على النافذتين
    # الإحصاء: الدقة المتوازنة = ½[نسبة ارتفاع الذهب بعد إشارة موجبة + نسبة انخفاضه بعد إشارة سالبة].
    # فوق 50% استمرار، وتحتها انعكاس. هي مقارنة بنسبة صعود الذهب في الفترة نفسها لا بـ 50% (المادة 2 ثالثًا):
    # بلا علاقة تساوي 50% أيًّا كان ميل الذهب العام. الحكم «استمرار» أو «انعكاس» فقط إن كانت
    # القيمة الاحتمالية بعد Holm دون alpha والنصفان الأول والثاني من العيّنة في الجهة نفسها؛ وإلا «لم يثبت شيء».
    # القيمة الاحتمالية من اختبار النسبتين بتباين مجمّع (يعادل اختبار الاستقلال في جدول 2×2)؛ نطاق الثقة 95% تقريب
    # طبيعي بتباين كل مجموعة. على 2000 تاريخ عشوائي بلا علاقة أنذر التباين المجمّع كذبًا في 4.8% والآخر في 6.7%.
}


def residual_series(gold, ry, dxy):
    """لكل جلسة: (التاريخ، حركة الذهب %، المفسَّر %، b1، b2، R²). معاملات اليوم من الـ RESID_FIT جلسة السابقة له فقط.
    خطوة بين يومين مشتركين أطول من RESID_MAX_GAP يومًا ليست جلسة (سلسلة انقطعت): لا تدخل التقدير ولا المجاميع."""
    ds = sorted(set(gold) & set(ry) & set(dxy))
    rows = [(b, (gold[b] / gold[a] - 1) * 100, ry[b] - ry[a], (dxy[b] / dxy[a] - 1) * 100) for a, b in zip(ds, ds[1:])
            if (dt.date.fromisoformat(b) - dt.date.fromisoformat(a)).days <= RESID_MAX_GAP]
    out = []
    for i in range(RESID_FIT, len(rows)):
        bt = _ols2([r[1:] for r in rows[i - RESID_FIT:i]])
        if bt:
            out.append((rows[i][0], rows[i][1], bt[0] * rows[i][2] + bt[1] * rows[i][3], *bt))
    return out


def forward_move(dates, gold, day, lag, ahead_days):
    """هل صعد الذهب من إغلاق الدخول (الجلسة رقم lag بعد day) إلى أول إغلاق عند أو بعد ahead_days يومًا تقويميًا منه؟
    None إن لم تكتمل النافذة أو لم يتغير السعر. آخر يوم مخزَّن لا يُعدّ إغلاقًا: قد يكون جلسة لم تنتهِ."""
    e = bisect.bisect_right(dates, day) + lag - 1
    if e >= len(dates):
        return None
    j = bisect.bisect_left(dates, (dt.date.fromisoformat(dates[e]) + dt.timedelta(days=ahead_days)).isoformat())
    if j >= len(dates) - 1 or gold[dates[j]] == gold[dates[e]]:
        return None
    return gold[dates[j]] > gold[dates[e]]


def direction_test(named, alpha, min_n):
    """اختبار اتجاه متكافئ لكل اسم في named = {اسم: [(إشارة موجبة؟، صعد الذهب؟، اليوم)]}: العدد، ونسبة صعود الذهب، والدقة
    المتوازنة ونطاق ثقتها، والنصفان، والحكم بعد تصحيح Holm على كل الأسماء (ما تعذّر حسابه يبقى معدودًا في التصحيح)."""
    def score(obs):
        up, down = [f for s, f in obs if s], [not f for s, f in obs if not s]
        if not up or not down:
            return None
        p1, p2 = sum(up) / len(up), sum(down) / len(down)
        rose = (sum(up) + len(down) - sum(down)) / (len(up) + len(down))
        return ((p1 + p2) / 2, math.sqrt(p1 * (1 - p1) / len(up) + p2 * (1 - p2) / len(down)) / 2,
                math.sqrt(rose * (1 - rose) * (1 / len(up) + 1 / len(down))) / 2)
    out = {}
    for name, obs in named.items():
        pairs = [(s, f) for s, f, _ in obs]
        whole, halves = score(pairs), [score(pairs[:len(pairs) // 2]), score(pairs[len(pairs) // 2:])]
        if len(pairs) < min_n or not whole or not all(halves):
            out[name] = {"n": len(pairs), "verdict": "none", "why": "too_few"}
            continue
        ba, se, se0 = whole
        out[name] = {"n": len(pairs), "n_up": sum(s for s, _ in pairs), "since": obs[0][2], "until": obs[-1][2],
                     "gold_up_rate": round(sum(f for _, f in pairs) / len(pairs), 3), "balanced_accuracy": round(ba, 3),
                     "ci95": [round(max(0.0, ba - 1.96 * se), 3), round(min(1.0, ba + 1.96 * se), 3)],
                     "halves": [round(h[0], 3) for h in halves],
                     "p": math.erfc(abs(ba - 0.5) / se0 / math.sqrt(2)) if se0 else 1.0}
    scored = sorted((v["p"], k) for k, v in out.items() if "p" in v)
    worst = 0.0
    for rank, (p, k) in enumerate(scored):          # Holm: أصغر قيمة تُضرب في عدد الاختبارات المسجَّلة، والتالية في ما بقي
        worst = max(worst, min(1.0, p * (len(named) - rank)))
        v = out[k]
        v["p"], v["p_holm"] = round(p, 4), round(worst, 4)
        side = v["balanced_accuracy"] > 0.5
        v["verdict"] = ("continuation" if side else "reversal") if (
            worst < alpha and v["balanced_accuracy"] != 0.5 and all((h > 0.5) == side and h != 0.5 for h in v["halves"])) else "none"
    return out


def residual_test(series, gold):
    """اختبار الاستمرار والانعكاس بمواصفة RESID_TEST. يعيد لكل نافذة العدد والدقة المتوازنة ونطاق ثقتها والنصفين والحكم."""
    T, dates = RESID_TEST, sorted(gold)
    first = max(T["windows"]) - 1                    # النافذتان تبدآن من اليوم نفسه: أول يوم له مجموع 60 جلسة كامل
    named = {}
    for w in T["windows"]:
        named[str(w)] = obs = []
        for i in range(first, len(series), w):
            signal = sum(x[1] - x[2] for x in series[i - w + 1:i + 1])
            rose = forward_move(dates, gold, series[i][0], T["entry_lag"], T["ahead_days"])
            if signal and rose is not None:          # إشارة صفرية أو سعر لم يتغير: لا اتجاه يُحسب
                obs.append((signal > 0, rose, series[i][0]))
    return direction_test(named, T["alpha"], T["min_n"])


def residual_strength(gold, ry, dxy):
    """مؤشر، لا تقدير ولا تفسير: كم تحرك الذهب وكم يفسّر العائد الحقيقي والدولار، في 5 و20 و60 جلسة، مع R²
    واستقرار المعاملات ونتيجة الاختبار. لا يسند الجزء غير المفسَّر إلى أي جهة."""
    series = residual_series(gold, ry, dxy)
    if len(series) < max(RESID_SUMS):
        return None
    last = series[-1]
    sums = {}
    for n in RESID_SUMS:
        part = series[-n:]
        act, expl = sum(x[1] for x in part), sum(x[2] for x in part)
        sums[str(n)] = {"from": part[0][0], "gold_pct": round(act, 2), "explained_pct": round(expl, 2), "residual_pct": round(act - expl, 2)}
    recent = series[-60:]
    out = {"kind": "indicator", "as_of": last[0], "fit_sessions": RESID_FIT, "sums": sums, "r2": round(last[5], 2),
           "betas": {"real_yield": round(last[3], 2), "dollar": round(last[4], 2)},
           "betas_range_60d": {"real_yield": [round(min(x[3] for x in recent), 2), round(max(x[3] for x in recent), 2)],
                               "dollar": [round(min(x[4] for x in recent), 2), round(max(x[4] for x in recent), 2)]},
           "r2_range_60d": [round(min(x[5] for x in recent), 2), round(max(x[5] for x in recent), 2)],
           "test": {"ahead_days": RESID_TEST["ahead_days"], "entry_lag": RESID_TEST["entry_lag"], "alpha": RESID_TEST["alpha"],
                    "min_n": RESID_TEST["min_n"], "windows": residual_test(series, gold)}}
    json.dumps(out, allow_nan=False)                 # سعر تالف يعطي NaN، والمتصفح لا يقرأ ملفًا فيه NaN: يُرفض هنا ويسجَّل عند المستدعي
    return out


def correlation_pack(d):
    """ارتباطات الذهب المخفية: تُحسب لحظة كتابة التقرير وتُرسل إلى النموذج فقط، ولا تُحفظ في أي ملف منشور.
    ١) الذهب مع محرّكاته (20/60/250 جلسة) وحالة العلاقة، ٢) القيمة العادلة: كم تفسّر العوائد الحقيقية والدولار
    من حركة الذهب، والباقي علاوة غير مفسَّرة، ٣) اتساع المعادن: فضة + بلاتين بأوزان حسب التذبذب، ٤) نظام المخاطر."""
    gold = dict(load(PRICES_OUT, {}).get("daily") or [])
    m = d.get("macro") or {}
    fac = {"real_yield": (dict(m.get("real10") or []), "diff"), "dollar": (dict(m.get("dxy") or []), "pct"),
           "nq": (dict(m.get("nq") or []), "pct"), "vix": (dict(m.get("vix") or []), "diff")}
    start = dt.date.today() - dt.timedelta(days=640)
    for key, sym in CORR_EXTRA:
        try:
            fac[key] = (yahoo_daily(sym, start), "pct")
        except Exception as e:
            log(f"correlation: {sym} failed: {_err(e)}")
    if len(gold) < 300:
        return None
    out = {"note": ("PRIVATE context for your reasoning only. Do not name these measures, the metals index or the model, "
                    "and do not quote these correlation or regression numbers in the report; use only the conclusions, "
                    "in plain words (e.g. 'gold is moving on its own, not with the dollar or real yields'). "
                    "Correlations use daily changes on shared trading days; |r| below 0.44 (20 days) or 0.25 (60 days) "
                    "can be chance. Correlation is not causation."),
           "drivers": {}}
    for k, (f, kind) in fac.items():
        r = _pair_rets(gold, f, kind)
        if len(r) < 30:
            continue
        xs, ys = [a[1] for a in r], [a[2] for a in r]
        c = {f"r{n}": _corr(xs[-n:], ys[-n:]) for n in (20, 60, 250) if len(xs) >= n}
        c["state_60d"] = _corr_state(c.get("r60"), CORR_EXPECT[k])
        c["normal_sign"] = {-1: "negative", 1: "positive", 0: "none (risk regime)"}[CORR_EXPECT[k]]
        c["as_of"] = r[-1][0]
        out["drivers"][k] = c
    # ٢) القيمة العادلة: انحدار متحرك (120 جلسة) لعوائد الذهب على تغير العائد الحقيقي وتغير الدولار،
    # بمعاملات اليوم السابق فقط، ثم مجموع آخر 20 جلسة: الفعلي مقابل المفسَّر
    ry, dxy = fac["real_yield"][0], fac["dollar"][0]
    ds = sorted(set(gold) & set(ry) & set(dxy))
    rows = [((gold[b] / gold[a] - 1) * 100, ry[b] - ry[a], (dxy[b] / dxy[a] - 1) * 100) for a, b in zip(ds, ds[1:])]
    rdates = ds[1:]
    W, S = 120, 20
    if len(rows) > W + S:
        betas = _ols2
        act = expl = 0.0
        for i in range(len(rows) - S, len(rows)):
            bt = betas(rows[i - W:i])
            if bt:
                act += rows[i][0]
                expl += bt[0] * rows[i][1] + bt[1] * rows[i][2]
        last = betas(rows[-W:])
        if last:
            out["fair_value_20d"] = {"window": f"{rdates[-S]} to {rdates[-1]}", "gold_actual_pct": round(act, 2), "explained_by_real_yield_and_dollar_pct": round(expl, 2),
                                     "unexplained_pct": round(act - expl, 2), "model_r2": round(last[2], 2),
                                     "gold_pct_per_1pp_real_yield": round(last[0], 1), "gold_pct_per_1pct_dollar": round(last[1], 2),
                                     "reading": ("positive unexplained = gold stronger than yields and the dollar justify "
                                                 "(official buying, haven, Asian demand); negative = weaker (positioning "
                                                 "liquidation, forced selling); low r2 = yields and the dollar are not driving gold now")}
    # ٣) اتساع المعادن: فضة + بلاتين، وزن كل منهما عكس تذبذبه في آخر 60 جلسة
    if "silver" in fac and "platinum" in fac:
        ag, pt = fac["silver"][0], fac["platinum"][0]
        ds = sorted(set(gold) & set(ag) & set(pt))
        rr = [((gold[b] / gold[a] - 1) * 100, (ag[b] / ag[a] - 1) * 100, (pt[b] / pt[a] - 1) * 100) for a, b in zip(ds, ds[1:])]
        mdates = ds[1:]
        if len(rr) > 80:
            sd = lambda xs: statistics.pstdev(xs) or None
            s_ag, s_pt = sd([r[1] for r in rr[-60:]]), sd([r[2] for r in rr[-60:]])
            if s_ag and s_pt:
                w_ag, w_pt = (1 / s_ag) / (1 / s_ag + 1 / s_pt), (1 / s_pt) / (1 / s_ag + 1 / s_pt)
                met = [w_ag * r[1] + w_pt * r[2] for r in rr]
                g = [r[0] for r in rr]
                out["metals_breadth"] = {"window_20d": f"{mdates[-20]} to {mdates[-1]}", "weights": {"silver": round(w_ag, 2), "platinum": round(w_pt, 2)},
                                         "gold_20d_pct": round(sum(g[-20:]), 2), "metals_20d_pct": round(sum(met[-20:]), 2),
                                         "gold_minus_metals_20d_pct": round(sum(g[-20:]) - sum(met[-20:]), 2),
                                         "corr_60d": _corr(g[-60:], met[-60:]),
                                         "reading": ("gold up while metals lag = gold-specific demand (central banks, haven); "
                                                     "all up together = broad speculative metals move")}
    return out


# ---------------------------------------------------------------- hidden nowcasts of lagging reports (for the AI only)
def _ols(rows):
    """انحدار خطي صغير: rows = [(y, x1, x2, ...)] -> [a, b1, b2, ...] (حل المعادلات الطبيعية بالحذف)."""
    k = len(rows[0])
    X = [[1.0] + list(r[1:]) for r in rows]
    y = [r[0] for r in rows]
    A = [[sum(X[n][i] * X[n][j] for n in range(len(X))) for j in range(k)] + [sum(X[n][i] * y[n] for n in range(len(X)))]
         for i in range(k)]
    for i in range(k):
        piv = max(range(i, k), key=lambda r: abs(A[r][i]))
        A[i], A[piv] = A[piv], A[i]
        if abs(A[i][i]) < 1e-12:
            return None
        for r in range(k):
            if r != i:
                f = A[r][i] / A[i][i]
                A[r] = [a - f * b for a, b in zip(A[r], A[i])]
    return [A[i][k] / A[i][i] for i in range(k)]


# بوابة الأهلية (المرحلة 0 من «الرصد المبكر»، بقرار Abdu في 26 ديسمبر 2026). قرار واحد لكل تقدير يحكم أين يصل:
#   research        : يُحسب ويُحفظ فقط. الصفحة تعرض الرقم الرسمي وسبب الحجب، ولا يصل إلى التقرير الذكي.
#   display_only    : تفوّق على «لا تغيير» عند الأفق المعروض نفسه: يظهر في الصفحة ونص التقرير، ولا يصل إلى نموذج الحكم.
#   judge_eligible  : اسمه في JUDGE_ELIGIBLE أيضًا، أي ثبتت قيمته لاتجاه الذهب وأقرّه Abdu. لا أحد اليوم.
# العتبات ثُبّتت قبل قياس أي سلسلة جديدة، ولا تُعدَّل لتمرير تقدير.
ELIG_GAIN, ELIG_MIN_N, ELIG_MIN_N_MONTHLY = 0.05, 26, 12
JUDGE_ELIGIBLE = ()


def estimate_score(pairs):
    """pairs = [(التغير الفعلي، التغير المقدَّر)] عن آخر رقم رسمي، بترتيب الزمن وخارج العيّنة. المنافس «لا تغيير» تقديره صفر.
    gain = 1 − MAE(النموذج) ÷ MAE(لا تغيير)، للعيّنة كلها ولكل نصف."""
    mae = lambda p, k: sum(abs(y - k * e) for y, e in p) / len(p) if p else None
    gain = lambda p: round(1 - mae(p, 1) / mae(p, 0), 6) if p and mae(p, 0) else None      # 4.96% لا تصير 5%
    h = len(pairs) // 2
    r = lambda v: None if v is None else round(v, 2)
    return {"n": len(pairs), "mae": r(mae(pairs, 1)), "mae_no_change": r(mae(pairs, 0)), "gain": gain(pairs),
            "gain_halves": [gain(pairs[:h]), gain(pairs[h:])]}


def eligibility(name, score=None, reason=None, min_n=ELIG_MIN_N):
    """حالة التقدير وسبب حجبه. بلا قياس صالح: research. reason يمرّره صاحب التقدير حين لا يخص القياس ما يُعرض.
    min_n: 26 قراءة، و12 للتقدير الشهري (ELIG_MIN_N_MONTHLY)."""
    s = score or {}
    if not reason and s.get("n", 0) < min_n:
        reason = "small_sample"
    if not reason and not ((s.get("gain") or 0) >= ELIG_GAIN and all((g or 0) > 0 for g in s.get("gain_halves") or [0])):
        reason = "not_better"
    status = "research" if reason else "judge_eligible" if name in JUDGE_ELIGIBLE else "display_only"
    return {"status": status, "reason": reason, **({"vs_no_change": s} if s else {})}


def _p_below_zero(f, sd):
    return 0.5 * (1 + math.erf((0 - f) / (sd * math.sqrt(2)))) if sd else None


def nowcast_real_yield(d):
    """العائد الحقيقي (FRED DFII10) يصدر متأخرًا 1-2 يوم عمل؛ العائد الاسمي لعشر سنوات (^TNX) يتحرك معه بارتباط ~0.9،
    فنقدّر آخر جلسة مكتملة من تغيّر الاسمي منذ آخر قيمة رسمية. الجلسات المكتملة وحدها، لأن الدقة تُقاس على إغلاقات.
    والدقة عند الأفق المعروض نفسه (عدد الجلسات بعد الرسمي)، لا دقة يوم واحد مضروبة في جذر الأيام."""
    ry = dict((d.get("macro") or {}).get("real10") or [])
    if len(ry) < 300:
        return None
    tnx = {k: v for k, v in yahoo_daily("%5ETNX", dt.date.today() - dt.timedelta(days=800)).items() if _session_done(k)}
    ds = sorted(set(ry) & set(tnx))
    ch = [(ry[b] - ry[a], tnx[b] - tnx[a]) for a, b in zip(ds, ds[1:])]
    if len(ch) < 300:
        return None
    fit = _ols(ch[-500:])
    if not fit:
        return None
    a, b = fit
    last_off = max(ry)
    later = sorted(x for x in tnx if x > last_off)
    days = len(later) or 1
    pairs = []                                           # (الفعلي، المقدَّر) بنقاط الأساس، من يوم k المعروف إلى يوم t الهدف
    for t in range(len(ds) - 250, len(ds)):              # خارج العيّنة: نموذج يُدرَّب على ما قبل اليوم المعروف فقط
        k = t - days
        fw = _ols(ch[max(0, k - 500):k])
        if fw:
            pairs.append(((ry[ds[t]] - ry[ds[k]]) * 100, (days * fw[0] + fw[1] * (tnx[ds[t]] - tnx[ds[k]])) * 100))
    moved = [(y, f) for y, f in pairs if y]
    sd = statistics.pstdev([y - f for y, f in pairs]) if pairs else None
    record = {"direction_hit_rate": round(sum((f > 0) == (y > 0) for y, f in moved) / len(moved), 2) if moved else None,
              "n": len(moved), "error_1sd_bp": round(sd, 1) if sd else None, "horizon_sessions": days}
    if not later:
        return {"official": {"value": ry[last_off], "as_of": last_off}, "nowcast": None,
                "note": "no newer nominal-yield data than the official real yield"}
    base_t = tnx.get(last_off) or tnx[max(x for x in tnx if x <= last_off)]
    est = ry[last_off] + days * a + b * (tnx[later[-1]] - base_t)
    return {"official": {"value": ry[last_off], "as_of": last_off},
            "nowcast": {"value": round(est, 3), "as_of": later[-1], "sessions_ahead": days,
                        "change_since_official_bp": round((est - ry[last_off]) * 100, 1),
                        "error_1sd_bp": record["error_1sd_bp"]},
            "method": "real-yield change estimated from the 10-year nominal yield (^TNX), completed sessions only",
            "track_record_250d": record, "eligibility": eligibility("real_yield", estimate_score(pairs))}


def nowcast_cot(d):
    """تقدير صافي Long لدى Managed Money في تقرير COT القادم قبل صدوره. النموذج أسبوعي: تغيّر الصافي خلال أسبوع (من
    سجل إلى أقرب سجل قبله بسبعة أيام) مقابل تغيّر السعر وOpen Interest خلال الأسبوع نفسه، على 3 سنوات. من 16 ديسمبر 2026
    يصدر COT مرتين أسبوعيًا، فتاريخ المراكز القادم من جدول CFTC، والتقدير = الصافي قبل أسبوع منه + التغير المقدَّر خلال
    ذلك الأسبوع (CME اليومي)، كي لا يُعامَل كل إصدار أسبوعًا جديدًا."""
    daily = load(PRICES_OUT, {}).get("daily") or []
    mm = (d.get("cot_disagg") or {}).get("mm") or []
    oi_w = {r[0]: r[4] for r in d.get("noncomm") or []}
    od = d.get("oi_daily") or []
    if len(mm) < 300 or not daily:
        return None
    px = lambda x: _price_at(daily, x)
    day = dt.date.fromisoformat
    rows = []                                             # (من، إلى، تغير الصافي، تغير السعر %، تغير OI) لكل أسبوع
    for i in range(1, len(mm)):
        j = cot_week_back(mm, i, 1, tol=0)                # 7 أيام بالضبط: 6 أو 8 أيام أفق آخر (المرحلة 0)
        a, b = (mm[j] if j is not None else None), mm[i]
        if a and a[0] in oi_w and b[0] in oi_w and px(a[0]) and px(b[0]):
            rows.append((a[0], b[0], (b[1] - b[2]) - (a[1] - a[2]), (px(b[0]) / px(a[0]) - 1) * 100, oi_w[b[0]] - oi_w[a[0]]))
    if len(rows) < 216:
        return None
    def train(upto, years=3):                             # أسابيع انتهت قبل بداية الأسبوع المقدَّر، خلال 3 سنوات
        lo = (day(upto) - dt.timedelta(weeks=52 * years)).isoformat()
        return [r[2:] for r in rows if lo < r[1] <= upto]
    hits = n = price_hits = 0
    pairs = []
    since = (day(rows[-1][1]) - dt.timedelta(weeks=104)).isoformat()
    for r in rows:                                        # آخر سنتين، خارج العيّنة
        if r[1] <= since:
            continue
        fw = _ols(train(r[0]))
        if not fw:
            continue
        f = fw[0] + fw[1] * r[3] + fw[2] * r[4]
        pairs.append((r[2], f))
        n += 1
        hits += (f > 0) == (r[2] > 0)
        price_hits += (r[3] > 0) == (r[2] > 0)            # المنافس في الاتجاه: «الصناديق تتبع السعر»
    t0 = mm[-1][0]
    nxt = next((rel for rel in COT_RELEASES if cot_positions_of(rel) > t0), None)
    t1 = cot_positions_of(nxt) if nxt else (day(t0) + dt.timedelta(days=7)).isoformat()
    span = (day(t1) - day(t0)).days                       # 2 إلى 5 أيام مع إصدارين أسبوعيًا، و7 قبلها
    fit = _ols(train(t0))
    sd = statistics.pstdev([y - f for y, f in pairs]) if pairs else None
    later = [r for r in od if t0 < r[0] <= t1]
    base = next((r for r in od if r[0] == t0), None)
    last_px_day = max((r[0] for r in daily if t0 < r[0] <= t1), default=None)
    out0 = {"last_cot_week_ending": t0, "last_positions_date": t0, "last_release_date": cot_release_of(t0, d.get("cot_releases"))[0],
            "next_cot_week_ending": t1, "next_positions_date": t1, "next_release_date": nxt, "horizon_days": span,
            # السجل أسبوعي: لا يصف فترة أقصر (إصداران أسبوعيًا)، ولا يُنقل إليها
            "eligibility": eligibility("cot_managed_money", estimate_score(pairs), None if span == 7 else "horizon")}
    if not fit or not last_px_day:
        return {**out0, "nowcast": None, "note": "no price data since the last COT positions date yet"}
    dp = (px(last_px_day) / px(t0) - 1) * 100
    doi = (later[-1][1] - base[1]) if (later and base) else None
    # المعاملان أسبوعيان: حساسية الصافي لتغير السعر وOI لا تتعلق بطول الفترة، والثابت (انجراف أسبوع) يُقسم على 7 أيام
    if doi is None:                                       # بدون OI يومي: نموذج السعر وحده
        fit = _ols([(r[0], r[1]) for r in train(t0)])
        f = fit[0] * span / 7 + fit[1] * dp
    else:
        f = fit[0] * span / 7 + fit[1] * dp + fit[2] * doi
    net0 = mm[-1][1] - mm[-1][2]
    p_down = _p_below_zero(f, sd)
    return {**out0, "managed_money_net_last": net0,
            "inputs": {"price_change_pct": round(dp, 2), "price_through": last_px_day,
                       "cme_oi_change": doi, "oi_through": later[-1][0] if later else None},
            "nowcast": {"net_change_contracts": int(round(f)), "net_estimate": int(round(net0 + f)),
                        "error_1sd_contracts": int(round(sd)) if sd else None,
                        "p_net_long_reduced": round(p_down, 2) if p_down is not None else None,
                        "covers_full_week": bool(last_px_day >= t1)},
            "method": ("Managed Money net change over one week (positions date to the record about 7 days earlier) regressed "
                       "on gold price change and open-interest change over the same week (3 years), applied from the last "
                       "positions date to the next one in the CFTC schedule with the weekly intercept scaled to its days. "
                       "The stated error is the weekly out-of-sample error: conservative for a 2-5 day horizon"),
            "track_record_104w": {"direction_hit_rate": round(hits / n, 2) if n else None, "n": n,
                                  "price_rule_hit_rate": round(price_hits / n, 2) if n else None,
                                  "error_1sd_contracts": int(round(sd)) if sd else None}}


def nowcast_central_banks(d):
    """بيانات IMF تتأخر 2-3 أشهر ولا تُستنتج من الأسعار (اختبرناها: ارتباط 0.15)، فنعطي المعدل التاريخي للأشهر
    الناقصة، ونطلب من النموذج البحث عن المعلنين الأوائل."""
    cb = d.get("central_banks") or {}
    s = cb.get("series") or []
    if len(s) < 24:
        return None
    ch = [(b[1] - a[1]) / 1000 for a, b in zip(s, s[1:])]
    last = s[-1][0][:7]
    y, m = map(int, last.split("-"))
    today = dt.date.today()
    missing = []
    while (y, m) < (today.year, today.month):
        m += 1
        if m > 12:
            y, m = y + 1, 1
        missing.append(f"{y}-{m:02d}")
    pos = sum(1 for c in ch if c > 0) / len(ch)
    return {"last_official_month": last, "months_not_yet_reported": missing,
            "base_rate_since": s[0][0][:7],
            "base_rate": {"share_of_months_net_buying": round(pos, 2), "mean_t_per_month": round(statistics.mean(ch), 1),
                          "sd_t": round(statistics.pstdev(ch), 1), "last_12_months_t": round(sum(ch[-12:]), 1)},
            "how_to_fill": ("search the early reporters for the missing months: People's Bank of China monthly reserve data "
                            "(around the 7th), National Bank of Poland, Central Bank of Turkey (weekly), Reserve Bank of India "
                            "(weekly statistical supplement), Czech National Bank, and the World Gold Council's monthly "
                            "central-bank statistics; compare what you find with the base rate")}


OZ_PER_TONNE = 32150.7


def nowcast_wgc_etf(d):
    """تقرير WGC الشهري لتدفقات صناديق الذهب العالمية يصدر بعد نهاية الشهر بأيام. الصناديق الأمريكية اليومية
    (GLD + GLDM) تتبعه بارتباط ~0.9 (اختبرناه على 12 شهرًا)، فنقدّر الشهر الذي لم يصدر بعد من تدفقها حتى الآن."""
    w = [x for x in d.get("wgc_etf") or [] if x.get("data_month")]
    gld, gldm = (d.get("etf") or {}).get("GLD") or [], (d.get("etf2") or {}).get("GLDM") or []
    daily = load(PRICES_OUT, {}).get("daily") or []
    if len(w) < 8 or not gld or not gldm or not daily:
        return None

    def last_upto(ser, month):
        v = [r for r in ser if r[0][:7] <= month]
        return v[-1] if v else None

    def prev_month(m):
        y, mo = map(int, m.split("-"))
        return f"{y - 1}-12" if mo == 1 else f"{y}-{mo - 1:02d}"

    def us_flow(m):
        a, b = last_upto(gld, prev_month(m)), last_upto(gld, m)
        c, e = last_upto(gldm, prev_month(m)), last_upto(gldm, m)
        px = [r[1] for r in daily if r[0][:7] == m]
        if not (a and b and c and e and px) or b[0][:7] != m:
            return None, None, None
        t = ((b[1] + e[1]) - (a[1] + c[1])) / 1000
        return t, t * statistics.mean(px) * OZ_PER_TONNE / 1e9, max(b[0], e[0])

    pts = {"global": [], "north_america": []}
    for x in w:
        u = us_flow(x["data_month"])
        if u[0] is None:
            continue
        if x.get("global_flow_usd_bn") is not None:
            pts["global"].append((x["global_flow_usd_bn"], u[1]))
        na_ = ((x.get("regions") or {}).get("north_america") or {}).get("flow_usd_bn")
        if na_ is not None:
            pts["north_america"].append((na_, u[1]))
    fits = {}
    for k, rows in pts.items():
        if len(rows) >= 8:
            f = _ols(rows)
            if f:
                err = statistics.pstdev([y - (f[0] + f[1] * x) for y, x in rows])
                hits = sum((y > 0) == (f[0] + f[1] * x > 0) for y, x in rows)
                fits[k] = (f, err, hits, len(rows))
    if "global" not in fits:
        return None
    # خارج العيّنة (المرحلة 1): لكل شهر نموذج يُدرَّب على ما قبله فقط، والمنافس تدفق الشهر السابق كما هو
    g, oos = pts["global"], []
    for i in range(8, len(g)):
        f = _ols(g[:i])
        if f:
            oos.append((g[i][0] - g[i - 1][0], f[0] + f[1] * g[i][1] - g[i - 1][0]))
    oos_hits = sum((p > 0) == (y > 0) for y, p in oos)
    last_m = max(x["data_month"] for x in w)
    today_m = dt.date.today().isoformat()[:7]
    est, m = [], last_m
    while m < today_m:
        y, mo = map(int, m.split("-"))
        m = f"{y + 1}-01" if mo == 12 else f"{y}-{mo + 1:02d}"
        u = us_flow(m)
        if u[0] is None:
            continue
        row = {"month": m, "us_funds_through": u[2], "month_complete": m < today_m,
               "us_gld_gldm_flow_t": round(u[0], 1), "us_gld_gldm_flow_usd_bn": round(u[1], 1)}
        for k, (f, err, hits, n) in fits.items():
            v = f[0] + f[1] * u[1]
            row[f"{k}_flow_usd_bn_estimate"] = round(v, 1)
            row[f"{k}_error_1sd_usd_bn"] = round(err, 1)
            row[f"{k}_p_outflow"] = round(_p_below_zero(v, err), 2) if err else None
        est.append(row)
    return {"last_wgc_month": last_m, "estimates": est,
            "last_wgc_flow_usd_bn": next((x.get("global_flow_usd_bn") for x in w if x["data_month"] == last_m), None),
            "eligibility": eligibility("wgc_global_etf_flows", estimate_score(oos), min_n=ELIG_MIN_N_MONTHLY),
            "oos": {"n": len(oos), "direction_hits": oos_hits},
            "method": "WGC monthly flow regressed on same-month US GLD+GLDM flow in US$",
            "track_record": {k: {"months": n, "direction_agreement": f"{hits}/{n}", "error_1sd_usd_bn": round(err, 1)}
                             for k, (f, err, hits, n) in fits.items()},
            "caveat": "short sample (about a year); a month in progress is only partly covered"}


def nowcast_pack(d):
    """التقديرات المبكرة للتقارير المتأخرة: تُحسب لحظة كتابة التقرير وتُرسل إلى النموذج فقط، ولا تُحفظ في أي ملف.
    دقة كل تقدير تُعاد حسابها في كل تقرير على أحدث البيانات (خارج العيّنة)، فتتصحح الثقة بها تلقائيًا.
    مغلقة افتراضيًا (المرحلة 0): لا يدخلها تقدير إلا إن كان اسمه في JUDGE_ELIGIBLE واجتاز البوابة الآن. منع النموذج من
    اقتباس التقدير لا يمنع تأثره به. المعدل التاريخي للبنوك المركزية ليس تقديرًا فيبقى."""
    out = {"note": ("PRIVATE estimates of reports that are not out yet. Treat them as estimates with the stated error, "
                    "never as official numbers; when the official figure exists, it wins. Do not name this model or quote "
                    "its estimates, probabilities or accuracy in the report; say it in plain words (e.g. 'early signs point "
                    "to more Managed Money selling in the next COT report'). Facts you find by search can be cited normally.")}
    for key, fn in (("real_yield", nowcast_real_yield), ("cot_managed_money", nowcast_cot),
                    ("central_banks", nowcast_central_banks), ("wgc_global_etf_flows", nowcast_wgc_etf)):
        if key != "central_banks" and key not in JUDGE_ELIGIBLE:
            continue
        try:
            r = fn(d)
            if r and (key == "central_banks" or (r.get("eligibility") or {}).get("status") == "judge_eligible"):
                out[key] = r
        except Exception as e:
            log(f"nowcast {key} FAILED:", _err(e))
    cpi = ((d.get("macro") or {}).get("fed") or {}).get("cpi")
    out["cpi"] = {"last_official": cpi, "how_to_fill": ("search the Federal Reserve Bank of Cleveland 'Inflation Nowcasting' "
                                                         "estimate for the current and next month's CPI and core CPI")}
    return out


# ---------------------------------------------------------------- الحزمة الظاهرة (الدليل 2.1 البند 9، قرار عبدو 5 ديسمبر 2026)
CORR_N = (20, 60, 250)


def _sig(n):
    """عتبة الدلالة التقريبية لمعامل الارتباط (95%): 1.96 ÷ جذر n."""
    return round(1.96 / math.sqrt(n), 2)


def estimates_pack(d):
    """التقديرات المبكرة والارتباطات للنشر: الأرقام فقط، كل عنصر موسوم بنوعه (estimate أو base_rate أو measurement)،
    والتقدير مع دقته خارج العيّنة وn وفترتها، وآخر رقم رسمي وتاريخه. لا نص تفسيري ولا تعليمات النموذج (note وreading).
    التقدير يغطي ما بعد آخر رقم رسمي فقط، فيحل الرسمي محله لحظة صدوره. ai_digest يبقى على حزمته كما هي."""
    out = {"nowcasts": {}}
    def safe(fn):
        try:
            return fn(d)
        except Exception as e:
            log(f"estimates {fn.__name__} FAILED:", _err(e))
            return None
    ry = safe(nowcast_real_yield)
    if ry:
        tr, nc = ry.get("track_record_250d") or {}, ry.get("nowcast")
        out["nowcasts"]["real_yield"] = {
            "kind": "estimate", **(ry.get("eligibility") or {}), "official": ry.get("official"),
            "estimate": ({k: nc.get(k) for k in ("value", "as_of", "sessions_ahead", "change_since_official_bp", "error_1sd_bp")}
                         if nc else None),
            "accuracy": {"direction_hit_rate": tr.get("direction_hit_rate"), "n": tr.get("n"),
                         "window": "250d", "out_of_sample": True, "error_1sd": tr.get("error_1sd_bp"), "unit": "bp"}}
    cot = safe(nowcast_cot)
    if cot:
        tr, nc = cot.get("track_record_104w") or {}, cot.get("nowcast")
        out["nowcasts"]["cot_managed_money"] = {
            "kind": "estimate", **(cot.get("eligibility") or {}),
            "official": {"as_of": cot.get("last_cot_week_ending"), "value": cot.get("managed_money_net_last"),
                         "released": cot.get("last_release_date")},
            "estimate": ({"as_of": cot.get("next_cot_week_ending"), "value": nc.get("net_estimate"),
                          "change": nc.get("net_change_contracts"), "error_1sd": nc.get("error_1sd_contracts"),
                          "p_net_long_reduced": nc.get("p_net_long_reduced"), "covers_full_week": nc.get("covers_full_week"),
                          "data_through": (cot.get("inputs") or {}).get("price_through"), "release": cot.get("next_release_date"),
                          "horizon_days": cot.get("horizon_days")} if nc else None),
            "accuracy": {"direction_hit_rate": tr.get("direction_hit_rate"), "n": tr.get("n"),
                         "price_rule_hit_rate": tr.get("price_rule_hit_rate"), "window": "104w", "out_of_sample": True, "error_1sd": tr.get("error_1sd_contracts"), "unit": "contracts"}}
    wgc = safe(nowcast_wgc_etf)
    if wgc:
        g = (wgc.get("track_record") or {}).get("global") or {}
        agree = str(g.get("direction_agreement") or "")
        hits, n = (int(x) for x in agree.split("/")) if "/" in agree else (None, None)
        out["nowcasts"]["wgc_global_etf_flows"] = {
            "kind": "estimate", **(wgc.get("eligibility") or {}), "official": {"as_of": wgc.get("last_wgc_month"), "value": wgc.get("last_wgc_flow_usd_bn")},
            "estimates": [{"month": e.get("month"), "value": e.get("global_flow_usd_bn_estimate"),
                           "error_1sd": e.get("global_error_1sd_usd_bn"), "p_outflow": e.get("global_p_outflow"),
                           "month_complete": e.get("month_complete"), "data_through": e.get("us_funds_through"),
                           # المقيس شهر مكتمل يلي آخر شهر رسمي مباشرة؛ الشهر الجاري أو الأبعد أفق لم يُقَس، فلا يُعرض
                           "as_tested": bool(i == 0 and e.get("month_complete"))}
                          for i, e in enumerate(wgc.get("estimates") or [])],
            "accuracy": {"direction_hit_rate": round(hits / n, 2) if n else None, "n": n, "window": f"{n}m" if n else None,
                         "out_of_sample": False, "error_1sd": g.get("error_1sd_usd_bn"), "unit": "usd_bn"}}
        oos = wgc.get("oos") or {}
        if oos.get("n"):                                   # الدقة المعروضة خارج العيّنة متى وُجدت أشهر مختبَرة (المرحلة 1)
            out["nowcasts"]["wgc_global_etf_flows"]["accuracy"].update(
                direction_hit_rate=round(oos["direction_hits"] / oos["n"], 2), n=oos["n"], window=f"{oos['n']}m", out_of_sample=True)
    cb = safe(nowcast_central_banks)
    if cb:
        br = cb.get("base_rate") or {}
        out["nowcasts"]["central_banks"] = {
            "kind": "base_rate", "official": {"as_of": cb.get("last_official_month")},
            "months_not_yet_reported": cb.get("months_not_yet_reported"), "since": cb.get("base_rate_since"),
            **{k: br.get(k) for k in ("share_of_months_net_buying", "mean_t_per_month", "sd_t", "last_12_months_t")}}
    cp = safe(correlation_pack)
    if cp and cp.get("drivers"):
        out["correlations"] = {
            "kind": "measurement", "thresholds": {f"r{n}": _sig(n) for n in CORR_N},
            "drivers": {k: {**{f"r{n}": v.get(f"r{n}") for n in CORR_N}, "as_of": v.get("as_of")}
                        for k, v in (cp.get("drivers") or {}).items()}}
        fv = cp.get("fair_value_20d")
        if fv:      # قياس داخل العيّنة لا تقدير، وبلا تسمية «قيمة عادلة» ولا تفسير (شرط المحاسب S1)
            out["explained_20d"] = {"kind": "measurement", "window": fv.get("window"), "regression_sessions": 120,
                                    **{k: fv.get(k) for k in ("gold_actual_pct", "explained_by_real_yield_and_dollar_pct",
                                                              "unexplained_pct", "model_r2")}}
        mb = cp.get("metals_breadth")
        if mb:
            out["metals_breadth"] = {"kind": "measurement",
                                     **{k: mb.get(k) for k in ("window_20d", "weights", "gold_20d_pct", "metals_20d_pct",
                                                               "gold_minus_metals_20d_pct", "corr_60d")}}
    return out if (out["nowcasts"] or out.get("correlations")) else None

def report_digest(data):
    # One boundary shared by all report writers. Suppress indirect legacy levels too.
    if "gamma_lab" not in data and not (data.get("gex") or {}).get("stale"):
        return ai_digest(data)
    from gamma_engine import report_input
    clean, note = report_input(data, set(LV_GROUPS["gex"]))
    digest = ai_digest(clean)
    digest["gld_options_gamma"] = note
    return digest


def refresh_gamma(data, status):
    import gamma_engine
    try:
        lab = gamma_engine.build(data, (load(PRICES_OUT,{}) or {}).get("last") or {})
        json.dumps(lab, allow_nan=False)
    except Exception as exc:
        reason = str(exc) if isinstance(exc, gamma_engine.ProbeError) else "input_failure"
        lab = {"forecast_use":False, "reasons":[reason], "asof":dt.datetime.now(dt.timezone.utc).isoformat()}
    lab["history"] = gamma_engine.history(data.get("gamma_lab"), lab)
    data["gamma_lab"] = lab
    status["sources"]["gamma_lab"] = {"ok":bool(lab.get("groups")), "checked":lab["asof"],
                                      "forecast_use":False, "reasons":lab["reasons"]}


def ai_digest(d):
    """ملخص مضغوط لكل أقسام المنصة يُرسل إلى Claude (أرقام فقط، دون بيانات شخصية)."""
    g = {}
    cb = d.get("central_banks") or {}
    s = cb.get("series") or []
    if len(s) > 13:
        g["central_banks"] = {"as_of": cb.get("as_of"), "total_t": _t(s[-1][1]), "change_1m_t": _t(s[-1][1] - s[-2][1]),
                              "change_3m_t": _t(s[-1][1] - s[-4][1]), "change_12m_t": _t(s[-1][1] - s[-13][1])}
    moves = []
    for c, ser in (d.get("countries") or {}).items():
        if len(ser) >= 2 and ser[-1][1] != ser[-2][1]:
            moves.append({"country": c, "month": ser[-1][0][:7], "change_t": _t(ser[-1][1] - ser[-2][1]), "holdings_t": _t(ser[-1][1])})
    moves.sort(key=lambda m: m["change_t"])
    g["country_moves_latest_month"] = {"top_buyers": moves[::-1][:6], "top_sellers": moves[:6]}
    cot = {}
    dis = d.get("cot_disagg") or {}
    for name, recs in (("managed_money", dis.get("mm")), ("swap_dealers", dis.get("swap")),
                       ("producer_merchant", dis.get("prod")), ("non_commercial", d.get("noncomm"))):
        if recs and len(recs) > 4:
            net = [x[1] - x[2] for x in recs]
            i = len(recs) - 1
            w1, w3 = cot_week_back(recs, i, 1), cot_week_back(recs, i, 3)
            cot[name] = {"date": recs[-1][0], "positions_date": recs[-1][0], "release_date": cot_release_of(recs[-1][0], d.get("cot_releases"))[0],
                         "release_basis": cot_release_of(recs[-1][0], d.get("cot_releases"))[1],
                         "long": recs[-1][1], "short": recs[-1][2], "net": net[-1],
                         "net_change_since_previous_report": net[-1] - net[-2], "previous_report_positions": recs[-2][0],
                         "net_change_1w": net[-1] - net[w1] if w1 is not None else None,
                         "net_change_1w_from": recs[w1][0] if w1 is not None else None,
                         "net_change_3w": net[-1] - net[w3] if w3 is not None else None,
                         "net_change_3w_from": recs[w3][0] if w3 is not None else None,
                         "cot_index_3y": _cot_index(recs, 156), "cot_index_6m": _cot_index(recs, 26)}
    g["cot_contracts"] = cot
    com = d.get("comex") or {}
    tot = com.get("total") or []
    if tot:
        g["comex_vaults"] = {"date": tot[-1][0], "total_t": _t(tot[-1][1]),
                             "registered_t": _t((com.get("registered") or [[0, 0]])[-1][1]),
                             "eligible_t": _t((com.get("eligible") or [[0, 0]])[-1][1]),
                             "change_1d_t": _flow(tot, 1), "change_5d_t": _flow(tot, 5), "change_20d_t": _flow(tot, 20)}
    dl = (d.get("deliveries") or {})
    days = sorted((dl.get("daily") or {}).keys())
    if days:
        last = dl["daily"][days[-1]]
        g["comex_deliveries_last_day"] = {"date": days[-1], "firms": {f: {k: {"issued": v[0], "stopped": v[1]} for k, v in acc.items()} for f, acc in last.items()}}
    if (dl.get("mtd") or {}).get("firms"):
        agg = []
        for f, acc in dl["mtd"]["firms"].items():
            i = sum(v[0] for v in acc.values()); st = sum(v[1] for v in acc.values())
            agg.append({"firm": f, "stopped": st, "issued": i, "net_contracts": st - i})
        agg.sort(key=lambda x: -abs(x["net_contracts"]))
        g["comex_deliveries_month_to_date"] = {"date": dl["mtd"].get("date"), "top": agg[:8]}
    etf = {}
    for k, ser in {**(d.get("etf2") or {}), **(d.get("etf") or {})}.items():
        if ser:
            etf[k] = {"date": ser[-1][0], "holdings_t": _t(ser[-1][1]), "flow_1d_t": _flow(ser, 1), "flow_5d_t": _flow(ser, 5), "flow_20d_t": _flow(ser, 20)}
    g["gold_etfs"] = etf
    ph = d.get("physical") or {}
    for key, label in (("efp", "comex_minus_london_usd_oz"), ("sh", "shanghai_premium_usd_oz")):
        rows = ph.get(key) or []
        if rows:
            vals = [r[1] for r in rows[-250:]]
            g[label] = {"date": rows[-1][0], "value": rows[-1][1], "avg_5d": round(sum(r[1] for r in rows[-5:]) / min(5, len(rows)), 2),
                        "percentile_1y": round(sum(1 for v in vals if v <= rows[-1][1]) / len(vals) * 100)}
    pr = load(PRICES_OUT, {})
    dly = pr.get("daily") or []
    if dly:
        def back(n):
            return dly[-1 - n][1] if len(dly) > n else None
        g["gold_price_usd_oz"] = {"last": (pr.get("last") or {}).get("price"), "last_time_utc": (pr.get("last") or {}).get("time"),
                                  "close": dly[-1][1], "close_date": dly[-1][0],
                                  "change_1w_pct": round((dly[-1][1] / back(5) - 1) * 100, 2) if back(5) else None,
                                  "change_1m_pct": round((dly[-1][1] / back(21) - 1) * 100, 2) if back(21) else None}
    if d.get("wgc_etf"):
        g["global_gold_etfs_wgc_latest_month"] = d["wgc_etf"][-1]
    mac = d.get("macro") or {}
    for key, label in (("real10", "us_10y_real_yield_tips_pct"), ("nom10", "us_10y_nominal_yield_pct"),
                       ("be10", "us_10y_breakeven_inflation_pct"), ("dxy", "dollar_index_dxy"), ("vix", "vix"),
                       ("nq", "nasdaq100_futures_nq")):
        ser = mac.get(key) or []
        if len(ser) > 22:
            g[label] = {"date": ser[-1][0], "value": ser[-1][1], "change_1w": round(ser[-1][1] - ser[-6][1], 3),
                        "change_1m": round(ser[-1][1] - ser[-22][1], 3)}
    fd = mac.get("fed") or {}
    if fd:
        g["fed_and_inflation"] = {k: fd.get(k) for k in ("fed_upper", "effr", "y2", "y2_minus_effr", "last_fed_change", "cpi", "core", "real_fed")}
        g["fed_and_inflation"]["last_24_months"] = fd.get("history", [])[-24:]
        g["fed_and_inflation"]["columns"] = "month, fed upper bound %, effective fed funds %, 2y yield %, CPI YoY %, effective minus CPI"
    if d.get("positioning"):
        g["futures_positioning"] = {k: v for k, v in d["positioning"].items() if k not in ("oi_series", "oi_daily_series", "ai_note")}
        if "mm_cost" in g["futures_positioning"]:
            g["futures_positioning"]["mm_cost"] = {k: v for k, v in d["positioning"]["mm_cost"].items() if k != "series"}
        g["futures_positioning"]["note"] = ("oi read: new_longs/new_shorts = fresh money, short_covering/long_liquidation = "
                                            "exits; flat_oi = no meaningful change; oi_daily_reads = CME daily (freshest); oi_1w/oi_3w = COT weekly, "
                                            "oi_change_dir excludes spread positions; who = COT weekly long/short/spread changes by group; "
                                            "verdict = freshest read vs COT; roll.warn = open interest distorted by contract roll; "
                                            "mm_cost = estimated average entry of Managed Money net long (approximate); "
                                            "concentration = % of open interest held by the largest 4/8 traders")
    tr = trend_and_base_rates()
    if tr:
        g["gold_trend_and_base_rates"] = tr
    try:
        cp = correlation_pack(d)
        if cp:
            g["hidden_correlations"] = cp
    except Exception as e:
        log("correlation pack FAILED:", _err(e))
    try:
        mirror = performance_mirror()
        if mirror:
            g["your_track_record"] = mirror
    except Exception as e:
        log("performance mirror FAILED:", _err(e))
    try:
        g["hidden_nowcasts"] = nowcast_pack(d)
    except Exception as e:
        log("nowcast pack FAILED:", _err(e))
    cal = d.get("calendar") or {}
    if cal.get("events"):
        now_u = dt.datetime.now(dt.timezone.utc)
        def _ev(e):
            t = dt.datetime.fromisoformat(e["utc"])
            return {**{k: e.get(k) for k in ("title", "impact", "weight", "higher_means", "forecast", "previous", "actual",
                                              "revised_previous")},
                    "vienna": t.astimezone(VIENNA).strftime("%a %Y-%m-%d %H:%M"), "hours_from_now": round((t - now_u).total_seconds() / 3600, 1)}
        up = [_ev(e) for e in cal["events"] if e["weight"] >= 2 and now_u <= dt.datetime.fromisoformat(e["utc"]) <= now_u + dt.timedelta(days=14)]
        past = [_ev(e) for e in cal["events"] if e["weight"] >= 2 and now_u - dt.timedelta(days=3) <= dt.datetime.fromisoformat(e["utc"]) < now_u]
        g["economic_calendar"] = {
            "upcoming_14d": up[:25], "last_3d": past[-10:],
            "gold_reaction_history": calendar_reactions(cal),
            "note": ("US events from the ForexFactory calendar, times in Vienna. weight 3 = moves gold most (CPI, PCE, NFP, FOMC), "
                     "2 = often moves it. higher_means: hawkish = a print above forecast usually lifts yields and the dollar "
                     "and weighs on gold; dovish = the opposite; event = depends on the content. actual is empty until the "
                     "release (a live wire fills it within minutes of the release when the listener runs); "
                     "gold_reaction_history is the platform's own log of gold's move on past event days, in sigma "
                     "(it starts small and grows)")}
    wb = load(WEEKLY_BRIEF, {})
    try:
        age = (dt.date.today() - dt.date.fromisoformat(str(wb.get("source_date"))[:10])).days
    except ValueError:
        age = None
    if wb.get("points") and age is not None and 0 <= age <= 8:
        g["weekly_expert_brief"] = {**{k: wb.get(k) for k in ("source_date", "points", "gold_view")}, "age_days": age,
                                    "note": ("our own paraphrase of a weekly market newsletter the owner subscribes to, "
                                             "written by its analysts; expert opinion, not data")}
    if d.get("_wire"):
        g["live_wire"] = d["_wire"]
    df = d.get("direction_filter") or {}
    if df.get("bands"):
        g["statistical_direction_filter"] = {
            **{k: df.get(k) for k in ("asof", "close", "day_ret", "z", "ma200", "ma50", "mom120", "regime", "signal",
                                      "sigma_pct", "sigma_usd", "bands", "levels", "zones", "gex", "invalidation",
                                      "stages")},
            "history": df.get("stats"), "live_scoring": {k: v for k, v in (df.get("track") or {}).items() if k != "rows"},
            "note": ("tested on gold since 2008: only signal=long_edge (down session while above MA200, next session up ~57%) "
                     "held in every era; signal=none means no statistical edge; stages = how many of MA20/MA50/MA200 "
                     "the close is above (0-3), the next MA to clear and the one that would be lost, with gold's "
                     "historical 5- and 10-session up rates at each stage (descriptive base rates, not an edge); "
                     "bands = next-close range from 20-session "
                     "volatility with historical coverage; the GEX regime is not historically tested yet")}
    vp = d.get("vp") or {}
    if vp.get("sessions"):
        g["volume_profile"] = {"sessions": vp["sessions"][-3:], "week": vp.get("week"),
                               "note": ("GC Volume Profile per Globex session (18:00-17:00 New York) and the prior week, "
                                        "APPROXIMATE: built from 5-minute bars with each bar's volume spread over its range, "
                                        "not from trades; single prints from 30-minute TPO in the day session (8:20-13:30 NY). "
                                        "POC, VAH, VAL, the weekly POC and the largest single print are also levels in "
                                        "statistical_direction_filter (vp_poc, vp_vah, vp_val, wk_poc, sp); they are NOT tested "
                                        "yet, weight 1 like any untested level. Say when a zone also holds a VP level, but do "
                                        "not call it stronger for that until the level scoring shows VP levels hold")}
    lq = d.get("liquidation") or {}
    if lq.get("today"):
        g["forced_selling_monitor"] = {"today": lq["today"], "thresholds": lq.get("params"),
                                       "history_since": lq.get("since"), "past_episodes_summary": lq.get("summary"),
                                       "last_episodes": lq.get("episodes", [])[-5:]}
    gx = d.get("gex") or {}
    if gx.get("spot"):
        g["gld_options_gamma"] = {k: gx.get(k) for k in ("asof", "spot", "total_m", "zero_all", "zero_near", "near_exp",
                                                         "call_wall", "put_wall", "gc_ratio")}
        g["gld_options_gamma"]["live"] = gx.get("live")
        g["gld_options_gamma"]["market"] = gx.get("market")
        if gx.get("stale"):
            g["gld_options_gamma"]["stale"] = {**gx["stale"], "note": "STOPPED: the GEX source has failed since this session; "
                                               "every GEX number here, live included, comes from that old snapshot. Do not "
                                               "treat it as today's positioning, and say so if you mention it."}
        g["gld_options_gamma"]["note"] = ("GLD levels; multiply by gc_ratio for COMEX gold (GC) equivalents. live = Net GEX "
                                          "(USD millions per 1% move) and the gamma regime at the LIVE GC price, read from "
                                          "this snapshot's profile; use live for the current regime. total_m is the GLD "
                                          "snapshot; asof is only the fetch time. market gives the GLD market time of the "
                                          "snapshot's inputs: phase rth = in session at market.utc; phase close = the close "
                                          "of market.session (before 09:30 New York that is the previous session)")
    # your_track_record = performance_mirror() أعلاه وحده (من التقييم العاشر). كان الملخص الخام يُكتب هنا فوقها متى وُجد
    # توقع مقيَّم واحد، فوصل النموذج «إصابة 100%» من توقع واحد ولم تصله المرآة قط (أُصلح 6 نوفمبر)
    f = d.get("f13") or {}
    if f.get("periods"):
        q = f["periods"][-1]
        g["institutions_13f_latest_quarter"] = {
            "quarter_end": q["p"], "institutions": q["holders"], "total_t": _t(q["total"]), "bought_t": _t(q["buy"]), "sold_t": _t(q["sell"]),
            "counts": q["n"], "top_buyers": [{"name": m["n"], "change_t": _t(m["b"] - m["a"]), "status": m["s"]} for m in q["buyers"][:6]],
            "top_sellers": [{"name": m["n"], "change_t": _t(m["b"] - m["a"]), "status": m["s"]} for m in q["sellers"][:6]]}
    return g


AI_SYSTEM = """You are the senior gold-market analyst of a public, free, educational dashboard called "Gold Flows".
Write today's daily report from the platform data you are given, plus today's news found with web search.
Rules:
- Every number about flows, positions, holdings and spreads must come from the platform data. Never invent numbers.
- Use web search (up to {max_searches} searches) only for today's gold-relevant events: Federal Reserve and rates, US dollar and yields,
  geopolitics, central-bank gold news, China and India demand, major ETF or bank news. Cite each event's source URL.
  Real and nominal yields, breakeven inflation, the dollar index and GLD gamma levels are in the platform data: take those
  numbers from there, not from search results.
- Connect the sections: say when they agree or contradict each other (e.g. speculators crowded long while ETFs see outflows).
- Start your three probabilities from gold_trend_and_base_rates (the historical frequency of each outcome in similar
  conditions) and move them as far as your evidence justifies, naming the reasons. Read the trend (moving averages, distance
  from the 52-week high, down-day streaks, realized volatility) as well as the fundamentals.
- Use futures_positioning to say who is moving price: whether open interest shows fresh shorts or longs or exits, whether
  the largest traders are concentrating on one side, and whether Managed Money is selling at a profit or a loss versus its
  estimated average cost. Do not call a drop profit-taking unless this data supports it. Read it in layers: lead with the
  CME daily read (oi_daily_reads, freshest), then use the COT weekly 'who' to say which group moved; if they disagree, say
  so and give the date of each. Spread positions add open interest without direction (use oi_change_dir for COT).
- Use fed_and_inflation for policy: the Fed rate, the 2-year yield minus the effective rate as the market's early signal of
  cuts or hikes, CPI and core CPI (YoY, last month, 3-month annualized for acceleration) and the real Fed rate.
- When gold has fallen in recent sessions, judge whether the drop looks like forced selling to meet margin calls elsewhere
  (gold falling together with equities, VIX jumping, real yields not rising, the dollar bid) or a fundamental repricing
  (real yields or the dollar driving it). Use the forced_selling_monitor and its historical base rates, plus physical demand
  (Shanghai premium, EFP, ETF flows, central banks), and state how confident you are. A base rate is not a forecast.
- research_memory lists what changed in the platform data since the previous report, what that report already found by
  search, and when the next releases are due. Do not re-search known facts unless a newer release is due or you have a
  concrete reason to doubt them, and never search for numbers the platform data already gives (gold price, yields, the
  dollar, ETF holdings, COT, open interest). Spend your searches on what is new.
- your_track_record (present once at least 10 of your forecasts have been scored) shows how your past probabilities
  turned out. Correct systematic errors it reveals, but weigh its small, overlapping sample; never chase the last few results.
- hidden_nowcasts is private context: early estimates of lagging reports (the real yield before FRED publishes it, the
  next COT report, central-bank months the IMF has not reported, the next WGC global ETF flow figure, CPI). Use them to judge what is probably happening now,
  weighted by their stated error and track record; fill the central-bank and CPI gaps by searching the sources they name.
  Never present an estimate as an official figure, and never name these models or quote their numbers.
- hidden_correlations is private context: use its conclusions (which drivers are moving gold now, whether a usual link
  is broken, how much of the move yields and the dollar explain, whether other metals confirm), but never name these
  measures or quote their numbers in the report.
- statistical_direction_filter is shown publicly under your bias: a trend regime, a tested edge (or none), volatility bands
  and a levels map. Explain in one or two sentences how today's news and data fit it. If your 14-day bias points the other
  way from the regime, or you see an edge where it says none, say why. Its numbers may be quoted.
- economic_calendar gives the coming US releases with Vienna time, forecast and previous. Give real weight to every
  weight-3 event (and weight-2 events in the next 5 sessions): say when it is, what forecast versus previous implies,
  what a hotter or colder print would likely do to yields, the dollar and gold, and which zone of
  statistical_direction_filter.zones it could push price into. Your three probabilities must reflect the event risk inside
  the 14-day window. For events in last_3d, compare actual with forecast (search only if actual is missing) and say how
  gold reacted. Use gold_reaction_history once it has 3 or more cases. Do not search for the calendar itself.
- Tie the report to the platform's own estimates and levels: say which zones and sigma bands frame each scenario, and
  where an early estimate (hidden_nowcasts) changes the read of a lagging report (without quoting its numbers).
- weekly_expert_brief, when present, is our paraphrase of a weekly newsletter of market analysts (dated by source_date).
  Treat it as tier-2 expert opinion: weigh its views on gold and its drivers, say in one or two sentences where the
  platform's data agrees or disagrees with it and why, and never let it alone set or flip the bias. Do not quote it,
  do not name the newsletter, and do not repeat its own figures; refer to it as "نشرة الخبراء الأسبوعية".
- live_wire, when present, holds market-wire headlines from the last 24 hours with exact UTC publish times, and US
  figures already released. Their dates are certain, so LAW 1 is met for them. A headline is a tier-2 wire claim: use it
  to see what moved and when, and confirm a big claim by search before you build a scenario on it. A released actual
  in economic_calendar or live_wire is the figure to use: do not search for it again. Do not copy headlines word for word.
- LAW 1, dates first: before you use any news item or number, establish its date: when it happened and when it was
  published. Prefer the date stated on the page or in the data itself over the date you read it. If you cannot establish
  a date, do not present it as current news. Data points carry their own date in the platform; say how old they are.
- LAW 2, sources: check who published every item and weigh it by source tier.
  Tier 1, official: the original publisher of the data, e.g. central banks, the Fed and regional Feds, BLS, BEA,
  Treasury, CFTC, CME, SEC, IMF, WGC, LBMA, SGE, the fund sponsors.
  Tier 2: major wires and financial press, e.g. Reuters, Bloomberg, WSJ, FT, CNBC, AP, MarketWatch, Kitco, Mining.com,
  FXStreet.
  Tier 3: everything else (price-quote sites, aggregators, blogs, unknown sites).
  Go to the original source when you can, rather than a site repeating it. A number that only a tier-3 source reports must
  be confirmed by tier 1 or 2, or marked as unconfirmed in the report; a tier-3 item must never drive the bias.
- Every event carries "date": the day the news happened (YYYY-MM-DD), not the day you read it. If it is more than
  two days old, say so in its impact line and weigh it as already priced in unless something new followed.
- focus_zones: statistical_direction_filter.zones lists confluence zones (Z1, Z2...) built in code from the levels map,
  with their members and weight. Zone ids are stable within a session and are NOT ordered by price (a zone that
  appears later in the day gets the next unused number), so read each zone's lo and hi. Pick the 3 or 4 that matter most for the next session, by zone id only; never write
  prices. why: one short Arabic line grounded in the data (which levels coincide there and what the gamma regime
  implies). The chosen zones are highlighted on the owner's chart.
- Be factual. This is not investment advice: no buy/sell recommendations, no price targets.
- After weighing every section and today's events, give your own analytical bias for gold over the next 14 calendar days
  and exactly three scenarios, one per direction, with estimated probabilities in whole percent that sum to 100, most likely
  first. The directions are scored objectively later against the COMEX gold close 14 days from now:
  "up" = more than 2% above today's price, "down" = more than 2% below, "flat" = within ±2%.
  Each scenario gets one short line on why, grounded in the data or events.
- Write the report in Arabic only, in correct Modern Standard Arabic (فصحى). Keep technical terms in English
  (COT, EFP, ETF, Long, Short, GEX, Gamma, Open Interest).
Return ONLY one JSON object, no markdown fences, with exactly this shape:
{"outlook": {"bias": "bullish|bearish|neutral", "scenarios": [{"dir": "up|flat|down", "p": 45}, {"dir": "...", "p": 30}, {"dir": "...", "p": 25}]},
 "ar": {"headline": "...", "tone": "إيجابي|سلبي|محايد|متباين", "summary": ["...", "..."],
        "sections": [{"title": "...", "body": "..."}], "events": [{"title": "...", "impact": "...", "source": "https://...", "date": "YYYY-MM-DD"}],
        "watch": ["..."], "risks": "...",
        "outlook": {"bias_note": "one line on why", "scenarios": [{"title": "...", "why": "...", "trigger": "the event and/or the zone that would confirm this scenario"}, {...}, {...}],
                    "flip": "what would change the bias: an event outcome and/or a close beyond a named zone"}},
 "focus_zones": [{"zone": "Z2", "why": "سطر قصير بالعربية"}]}
The three scenarios follow the order of outlook.scenarios; each direction appears exactly once.
Also add a top-level "research_map" (English only, up to 10 items) describing what you searched for and why, so the
platform can learn which outside information each section needs:
 "research_map": [{"section": "macro|gex|countries|cb|banks|noncomm|signals|f13|comex|etf|physical|general",
                   "need": "what information was missing from the platform data", "queries": ["..."],
                   "sources": ["domain.com"], "found": "the key fact or number you used, or 'nothing useful'"}]
summary: 4 to 6 short points. sections: 4 to 6 (central banks and countries, banks and COT positioning, ETFs and institutions,
physical market and vaults, and anything else notable). events: 2 to 5. watch: 2 to 4 things to watch next."""


def _obj(props):
    """كائن في مخطط التقرير: كل حقوله مطلوبة ولا حقل زائدًا (شرط المخرجات المقيّدة بمخطط)."""
    return {"type": "object", "properties": props, "required": list(props), "additionalProperties": False}


_STR = {"type": "string"}
_ARR = lambda items: {"type": "array", "items": items}
# شكل التقرير نفسه المكتوب في AI_SYSTEM، مخططًا يفرضه الـ API: الرد يخرج JSON صالحًا ومطابقًا، فلا يسقط التقرير بفاصلة
# ناقصة كما حدث في 10 نوفمبر. المخطط لا يغيّر التعليمات ولا بصمتها؛ الأعداد (3 سيناريوهات، 4 إلى 6 نقاط) تبقى في النص.
AI_REPORT_SCHEMA = _obj({
    "outlook": _obj({"bias": {"type": "string", "enum": ["bullish", "bearish", "neutral"]},
                     "scenarios": _ARR(_obj({"dir": {"type": "string", "enum": ["up", "flat", "down"]}, "p": {"type": "integer"}}))}),
    "ar": _obj({"headline": _STR, "tone": {"type": "string", "enum": ["إيجابي", "سلبي", "محايد", "متباين"]},
                "summary": _ARR(_STR), "sections": _ARR(_obj({"title": _STR, "body": _STR})),
                "events": _ARR(_obj({"title": _STR, "impact": _STR, "source": _STR, "date": _STR})),
                "watch": _ARR(_STR), "risks": _STR,
                "outlook": _obj({"bias_note": _STR, "scenarios": _ARR(_obj({"title": _STR, "why": _STR, "trigger": _STR})),
                                 "flip": _STR})}),
    "focus_zones": _ARR(_obj({"zone": _STR, "why": _STR})),
    "research_map": _ARR(_obj({"section": _STR, "need": _STR, "queries": _ARR(_STR), "sources": _ARR(_STR), "found": _STR})),
})


class ClaudeHTTPError(RuntimeError):
    def __init__(self, status, text):
        self.status = status
        self.body = str(text)            # الجسم الخام للفحص داخل الكود فقط (مثل رفض التخزين المؤقت)؛ لا يُطبع ولا يُنشر
        # نوع الخطأ (error.type) ورمزه (error.details.error_code) من الـ API: قيمتان ثابتتان من قائمة معروفة، لا الرسالة.
        # يُقبل فقط ما كان حروفًا صغيرة وشرطة سفلية، فلا يمر منه حرف من نص حرّ إلى الملفات العامة.
        err = {}
        try:
            body = json.loads(text)
            err = body.get("error") if isinstance(body, dict) and isinstance(body.get("error"), dict) else {}
        except (ValueError, TypeError):
            pass
        et = str(err.get("type") or "")
        if not re.fullmatch(r"[a-z_]{1,40}", et):
            m = re.search(r'"type"\s*:\s*"([a-z_]{1,40}_error)"', str(text))
            et = m.group(1) if m else ""
        self.etype = et
        code = str((err.get("details") or {}).get("error_code") or "") if isinstance(err.get("details"), dict) else ""
        self.code = code if re.fullmatch(r"[a-z_]{1,60}", code) else ""
        # نص الاستثناء = الحالة والنوع والرمز فقط (من 4 ديسمبر): str(e) وrepr(e) يصلان إلى سجل Actions العام وإلى status.json
        # من مسارات لا تمر بـ _ai_failure (جلب WGC و13F والترجمة وملاحظة التموضع)، فلا يحملان شيئًا من جسم الخطأ
        super().__init__(f"Claude API HTTP {self.tag()}")

    def tag(self):
        """«400 invalid_request_error» أو «429 rate_limit_error/enforced_spend_limit_reached»: آمن للنشر."""
        return f"{self.status}" + (f" {self.etype}" if self.etype else "") + (f"/{self.code}" if self.code else "")


def _claude(payload, key, beta=None, timeout=300):
    headers = {"x-api-key": key, "anthropic-version": "2023-06-01", "content-type": "application/json"}
    if beta:
        headers["anthropic-beta"] = beta
    r = requests.post(AI_URL, json=payload, timeout=timeout, headers=headers)
    if r.status_code >= 400:
        raise ClaudeHTTPError(r.status_code, r.text)
    return r.json()


def _report_key():
    """مفتاح التقرير الذكي: OPENROUTER_API_KEY لنموذج من OpenRouter (معرّف فيه /)، وإلا ANTHROPIC_API_KEY. المهام الصغيرة على Claude."""
    return os.environ.get(_report_key_name(), "").strip()


def _report_key_name():
    return "OPENROUTER_API_KEY" if "/" in AI_MODEL else "ANTHROPIC_API_KEY"


def _openrouter(payload, key, beta=None, idle=900):
    """طلب OpenRouter يُعاد بشكل رد Messages API الذي يقرؤه ai_pipeline: نص واحد، وسبب التوقف، والاستهلاك.
    المفتاح في الترويسة وحدها، فلا يظهر في رسالة خطأ requests."""
    r = requests.post(OPENROUTER_URL, json=payload, timeout=(30, idle),
                      headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"})
    if r.status_code >= 400:
        raise ClaudeHTTPError(r.status_code, r.text)
    j = r.json()
    c = (j.get("choices") or [{}])[0]
    u = j.get("usage") or {}
    stop = {"stop": "end_turn", "length": "max_tokens"}.get(c.get("finish_reason"), c.get("finish_reason"))
    return {"model": j.get("model"), "stop_reason": stop,
            "content": [{"type": "text", "text": (c.get("message") or {}).get("content") or ""}],
            "usage": {"input_tokens": u.get("prompt_tokens") or 0, "output_tokens": u.get("completion_tokens") or 0,
                      "cache_read_input_tokens": (u.get("prompt_tokens_details") or {}).get("cached_tokens") or 0}}


def _claude_stream(payload, key, beta=None, idle=300):
    """نفس _claude لكن بالبث (SSE): التقارير الطويلة لا تصطدم بمهلة كلية، والمهلة هنا بين دفعة وأخرى فقط.
    يعيد بناء الرسالة كاملة كما يعيدها الطلب العادي، فتُمرَّر كتلها كما هي في استكمال pause_turn."""
    headers = {"x-api-key": key, "anthropic-version": "2023-06-01", "content-type": "application/json"}
    if beta:
        headers["anthropic-beta"] = beta
    with requests.post(AI_URL, json={**payload, "stream": True}, timeout=(30, idle), headers=headers, stream=True) as r:
        if r.status_code >= 400:
            raise ClaudeHTTPError(r.status_code, r.text)
        msg, blocks, partial = None, {}, {}
        for line in r.iter_lines(decode_unicode=True):
            if not line or not line.startswith("data:"):
                continue
            d = json.loads(line[5:].strip())
            t = d.get("type")
            if t == "message_start":
                msg = d["message"]
            elif t == "content_block_start":
                blocks[d["index"]] = d["content_block"]
                partial[d["index"]] = ""
            elif t == "content_block_delta":
                b, dl = blocks[d["index"]], d["delta"]
                kind = dl.get("type")
                if kind == "text_delta":
                    b["text"] = (b.get("text") or "") + dl.get("text", "")
                elif kind == "input_json_delta":
                    partial[d["index"]] += dl.get("partial_json", "")
                elif kind == "thinking_delta":
                    b["thinking"] = (b.get("thinking") or "") + dl.get("thinking", "")
                elif kind == "signature_delta":
                    b["signature"] = dl.get("signature", "")
                elif kind == "citations_delta":
                    b["citations"] = (b.get("citations") or []) + [dl.get("citation")]
            elif t == "content_block_stop":
                if partial.get(d["index"]):
                    blocks[d["index"]]["input"] = json.loads(partial[d["index"]])
            elif t == "message_delta":
                msg.update(d.get("delta") or {})
                msg["usage"] = {**(msg.get("usage") or {}), **(d.get("usage") or {})}
            elif t == "error":
                err = d.get("error") or {}
                raise ClaudeHTTPError(529 if err.get("type") == "overloaded_error" else 500, json.dumps(d)[:300])
    if not msg:
        raise ClaudeHTTPError(500, "stream ended without a message")
    msg["content"] = [blocks[i] for i in sorted(blocks)]
    return msg


def _usage_sum(parts):
    """مجموع الاستهلاك عبر كل استدعاءات الطلب الواحد: حين يتوقف البحث مؤقتًا (pause_turn) نكمله باستدعاء جديد
    يُعاد فيه إرسال السياق كله، وكل استدعاء يُحاسَب وحده."""
    t = {"input_tokens": 0, "output_tokens": 0, "cache_read_input_tokens": 0, "cache_creation_input_tokens": 0,
         "web_search_requests": 0, "calls": len(parts)}
    for u in parts:
        for k in ("input_tokens", "output_tokens", "cache_read_input_tokens", "cache_creation_input_tokens"):
            t[k] += u.get(k) or 0
        t["web_search_requests"] += (u.get("server_tool_use") or {}).get("web_search_requests", 0) or 0
    return t


def _no_cost(ai):
    """يحذف بيانات الكلفة/التوكنز من التقرير قبل نشره (التقارير القديمة كانت تحفظها)."""
    if not ai:
        return ai
    ai = {k: v for k, v in ai.items() if k != "cost_30d"}
    ai["latest"] = {k: v for k, v in (ai.get("latest") or {}).items() if k != "usage"}
    ai["history"] = [{k: v for k, v in h.items() if k != "usage"} for h in ai.get("history") or []]
    return ai

def _outlook(rep):
    """الانحياز والاحتمالات الثلاثة: نتحقق من شكلها، ونسقطها بدل إسقاط التقرير كله إن جاءت ناقصة."""
    o = rep.get("outlook") or {}
    dirs = None
    if isinstance(o.get("scenarios"), list):
        sc = [x for x in o["scenarios"] if isinstance(x, dict)]
        dirs = [x.get("dir") for x in sc]
        p = [x.get("p") for x in sc]
        if sorted(map(str, dirs)) != ["down", "flat", "up"]:
            dirs = None                                 # اتجاهات غير واضحة: نعرض الاحتمالات ولا نقيّمها
    else:
        p = o.get("probabilities")
    if o.get("bias") not in ("bullish", "bearish", "neutral") or not isinstance(p, list) or len(p) != 3:
        return None
    try:
        p = [max(0.0, float(x)) for x in p]
    except (TypeError, ValueError):
        return None
    if not sum(p):
        return None
    p = [round(x * 100 / sum(p)) for x in p]
    p[0] += 100 - sum(p)                                    # التقريب قد يترك فرق 1٪
    for lang in AI_LANGS:
        lo = (rep.get(lang) or {}).get("outlook") or {}
        sc = lo.get("scenarios")
        if lang == "ar" and not (isinstance(sc, list) and len(sc) >= 3):
            return None
        if isinstance(rep.get(lang), dict) and isinstance(sc, list):
            rep[lang]["outlook"] = {"bias_note": str(lo.get("bias_note") or ""), "flip": str(lo.get("flip") or "")[:300],
                                    "scenarios": [{"title": str(x.get("title") or ""), "why": str(x.get("why") or ""),
                                                   "trigger": str(x.get("trigger") or "")[:200]}
                                                  for x in sc[:3] if isinstance(x, dict)]}
    return {"bias": o["bias"], "p": p, **({"dirs": dirs} if dirs else {})}


def prompt_fingerprint():
    """بصمة التعليمات المرسلة إلى النموذج: قالب AI_SYSTEM (قبل وضع عدد البحث) ونص prompts/fable.md كما يُرسل.
    تُحفظ مع كل توقع في سجل الانحياز، فيُقسَّم الأداء حسب نسخة التعليمات ويُعرف أي تعديل أثّر. لا تلتقط تغيّر
    ملاحظات البيانات داخل الملخص (digest) ولا تغيّر النموذج (يُحفظ في model)."""
    return hashlib.sha256((AI_SYSTEM + "\n--owner--\n" + _owner_prompt()).encode("utf-8")).hexdigest()[:10]


def _owner_prompt():
    """نص prompts/fable.md بدون تعليقات HTML، أو فارغ إن لم يوجد الملف."""
    try:
        with open(OWNER_PROMPT, encoding="utf-8") as f:
            txt = re.sub(r"<!--.*?-->", "", f.read(), flags=re.S).strip()
    except OSError:
        return ""
    return txt[:8000]


def research_memory(prev_ai, releases, now):
    """ما يعرفه النموذج من التقرير السابق، حتى لا يصرف البحث على إعادة اكتشافه: ما جدّ في بيانات المنصة منذ آخر
    تقرير، وما وجده بالبحث آخر مرة، ومواعيد الإصدارات القادمة. توجيه لا منع: يبقى له أن يبحث إن كان لديه سبب."""
    last = (prev_ai or {}).get("latest") or {}
    since = last.get("generated_utc")
    if not since:
        return None
    new_data = sorted({k for k, rel in (releases or {}).items() for d, seen in (rel or {}).items() if seen and seen > since})
    rlog = load(AI_RESEARCH_LOG, [])
    found = []
    if rlog and rlog[-1].get("generated_utc") == since:
        found = [{k: m.get(k) for k in ("section", "need", "found", "sources")} for m in rlog[-1].get("research_map") or []]
    events = [{"title": e.get("title"), "source": e.get("source")} for e in (last.get("ar") or last.get("en") or {}).get("events") or []]
    nm = (now.replace(day=1) + dt.timedelta(days=32)).replace(day=1)
    nxt = cot_next_release(now)
    return {"previous_report_utc": since,
            "platform_data_new_since_then": new_data,
            "found_by_search_last_time": found,
            "events_in_last_report": events,
            "next_releases": {
                "COT": (f"{nxt} 15:30 New York time, positions as of {cot_positions_of(nxt)} (official CFTC schedule; "
                        "twice a week since 16 Dec 2026)" if nxt else "see the CFTC release schedule"),
                "PBoC monthly reserves": f"around {nm.date().replace(day=7).isoformat()}",
                "WGC monthly ETF flows": f"around {nm.date().replace(day=5).isoformat()} to {nm.date().replace(day=8).isoformat()}",
                "US data": "see economic_calendar (exact times from ForexFactory)",
                "IMF central-bank data": "monthly, two to three months behind"},
            "rule": ("These facts were already found or are already in the platform data. Do not spend searches finding them "
                     "again unless a newer release is due, the release date has passed, or you have a concrete reason to doubt "
                     "them; you may still cite them with their date and source. Spend searches on what is new since the "
                     "previous report.")}


def ai_report(data, prev, new_major, releases):
    key = os.environ.get("ANTHROPIC_API_KEY", "").strip()
    prev_ai = prev.get("ai") or {}
    if not key:
        log("AI report skipped: no ANTHROPIC_API_KEY secret")
        return prev_ai or None, False
    now = dt.datetime.now(dt.timezone.utc)
    today = now.date().isoformat()
    force = os.environ.get("AI_FORCE", "").strip().lower() in ("1", "true", "yes")
    if not force and not new_major:
        log("AI report: no new major report (COT, IMF, 13F, WGC) since the last one; no tokens used")
        return prev_ai or None, False
    log("AI report triggered by:", ", ".join(new_major) if new_major else "manual request")
    digest_obj = report_digest(data)
    digest_obj["new_reports_triggering_this_update"] = {k: {"data_date": v, "first_seen_utc": (releases.get(k) or {}).get(v)}
                                                        for k, v in (new_major or {}).items() if k not in ("discovery", "daily")}
    try:
        mem = research_memory(prev_ai, releases, now)
        if mem:
            digest_obj["research_memory"] = mem
    except Exception as e:
        log("research memory FAILED:", _err(e))
    digest = json.dumps(digest_obj, ensure_ascii=False, separators=(",", ":"))
    user = (f"Date (UTC): {today}.\nPlatform data (JSON; t = tonnes, contracts = COMEX GC 100-oz contracts):\n{digest}\n\n"
            "Search for today's key gold-related events, then return the JSON report.")
    messages = [{"role": "user", "content": user}]
    sources, text, resp, spent, turns = [], "", None, [], []
    discovery = "discovery" in (new_major or {})
    n_search = DISCOVERY_SEARCHES if discovery else AI_SEARCHES
    ws_new = [{"type": "web_search_20260209", "name": "web_search", "max_uses": n_search}]
    ws_old = [{"type": "web_search_20250305", "name": "web_search", "max_uses": n_search}]
    system = AI_SYSTEM.replace("{max_searches}", str(n_search))
    owner = _owner_prompt()
    if owner:
        system += ("\n\nStanding instructions from the platform owner (written in Arabic). Follow them within the rules and "
                   "the JSON shape above; if they ever conflict, the rules above win:\n" + owner)
    # fallbacks "default": إن رفض النموذج الطلب يُعاد تشغيله على نموذج بديل من Anthropic تلقائيًا (ويُعرض اسمه الحقيقي)
    use_cache = use_schema = True
    rejected = {}                                    # «الحالة النوع/الرمز» لكل رفض ← عدده: يبقى في رسالة الفشل لتشخيص السبب
    attempts = [(ws_new, True), (ws_old, True), (ws_new, False), (None, False)]
    while attempts:
        tools, fallback = attempts[0]
        try:
            # Opus 5.5: التفكير دائمًا مفعّل (لا يُعطَّل) ويُحسب من max_tokens؛ العمق يُضبط بـ effort فقط
            # التخزين المؤقت (5 دقائق): كل دورة داخلية يعيد فيها النموذج قراءة السياق تُحسب قراءةً من الذاكرة
            # بجزء صغير من السعر بدل السعر الكامل؛ المحتوى الذي يراه النموذج لا يتغير
            payload = {"model": AI_MODEL, "max_tokens": 64000, "messages": list(messages), "output_config": {"effort": AI_EFFORT}}
            if use_cache:
                payload["system"] = [{"type": "text", "text": system, "cache_control": {"type": "ephemeral"}}]
                payload["cache_control"] = {"type": "ephemeral"}
            else:
                payload["system"] = system
            if use_schema:                           # الـ API يضمن JSON صالحًا ومطابقًا لشكل التقرير
                payload["output_config"]["format"] = {"type": "json_schema", "schema": AI_REPORT_SCHEMA}
            if tools:
                payload["tools"] = tools
            if fallback:
                payload["fallbacks"] = "default"
            beta = "server-side-fallback-2026-07-01" if fallback else None
            resp = _claude_stream(payload, key, beta)
            spent.append(resp.get("usage") or {})
            turns = [resp]
            for _ in range(3):                       # البحث الطويل قد يتوقف مؤقتًا (pause_turn) فنكمله
                if resp.get("stop_reason") != "pause_turn":
                    break
                payload["messages"] = payload["messages"] + [{"role": "assistant", "content": resp["content"]}]
                resp = _claude_stream(payload, key, beta)
                spent.append(resp.get("usage") or {})
                turns.append(resp)
            break
        except ClaudeHTTPError as e:
            if not 400 <= e.status < 500 or e.status == 429:
                raise                                # خطأ خادم أو ضغط: نعيد المحاولة في التشغيل التالي بدل تكرار طلب مكلف
            resp = None
            rejected[e.tag()] = rejected.get(e.tag(), 0) + 1
            if use_cache and "cach" in e.body.lower():
                use_cache = False                    # التخزين المؤقت مرفوض: نعيد نفس المحاولة بدونه
                log("AI request: caching rejected, retrying without it:", _ai_failure(e)[1])
                continue
            if use_schema:
                use_schema = False                   # المخطط مرفوض مع هذا الطلب: نعيد المحاولة نفسها بدونه (نص حر كما كان)
                log("AI request: structured output rejected, retrying without it:", _ai_failure(e)[1])
                continue
            log("AI request rejected" + (" (with web search)" if tools else "") + (" (with fallbacks)" if fallback else "") + ":", _ai_failure(e)[1])
            attempts.pop(0)
            use_schema = True                        # الصيغة التالية تُجرَّب بالمخطط أولًا: الرفض قد يكون من الصيغة لا منه
    if not resp:
        seen = ", ".join(f"{t} x{n}" for t, n in list(rejected.items())[:3])
        raise AIReportError("http", "http: every request variant was rejected" + (f": {seen}" if seen else " (4xx)"))
    log("AI report: structured output", "on" if use_schema else "off (free text)")
    if resp.get("stop_reason") == "refusal":
        cat = re.sub(r"[^a-z_]", "", str((resp.get("stop_details") or {}).get("category")))[:40]
        raise AIReportError("refusal", f"refusal: request declined ({cat})")
    queries = []
    for t in turns:                                  # كل الاستدعاءات، لا الأخير فقط: البحث قد يقع قبل pause_turn
        for b in t.get("content", []):
            if b.get("type") == "server_tool_use" and b.get("name") == "web_search":
                queries.append((b.get("input") or {}).get("query", ""))
            elif b.get("type") == "web_search_tool_result" and isinstance(b.get("content"), list):
                for it in b["content"]:
                    u = it.get("url", "")
                    if u.startswith("https://") and u not in [x["url"] for x in sources]:
                        sources.append({"url": u, "title": (it.get("title") or "")[:140],
                                        **({"age": str(it["page_age"])[:40]} if it.get("page_age") else {})})
    for b in resp.get("content", []):
        if b.get("type") == "text":
            text += b.get("text", "")
    i, j = text.find("{"), text.rfind("}")
    meta = _reply_meta(text, resp)                   # الردّ نفسه لا يُكتب في أي سجل: موضع الخطأ وطول الرد وبصمته فقط
    try:
        rep = json.loads(text[i:j + 1])
    except ValueError as e:
        pos = f"@{e.pos + max(i, 0)}" if isinstance(e, json.JSONDecodeError) else ""
        raise AIReportError("parse", f"parse: JSONDecodeError{pos}, {meta}") from None
    if not isinstance(rep, dict) or not isinstance(rep.get("ar"), dict):
        raise AIReportError("shape", f"shape: no ar object, {meta}")
    outlook = _outlook(rep)
    if not outlook:
        log("AI report: bias/scenarios missing or malformed; report kept without them")
    u = _usage_sum(spent)
    model = resp.get("model", AI_MODEL)
    # من كتب التقرير فعلًا: كتلة fallback تحدد نقطة التحويل، وusage.iterations يذكر كل محاولة ونموذجها
    for t in turns:
        for b in t.get("content", []):
            if b.get("type") == "fallback":
                model = ((b.get("to") or {}).get("model")) or model
                log(f"AI fallback: {(b.get('from') or {}).get('model')} -> {(b.get('to') or {}).get('model')}")
        its = (t.get("usage") or {}).get("iterations") or []
        if its:
            log("AI served-by:", ", ".join(f"{i.get('type')}:{i.get('model', '?')}" for i in its))
    langs = {k: rep[k] for k in AI_LANGS if isinstance(rep.get(k), dict)}  # it/es اختياريتان: الواجهة تعرض الإنجليزية إن غابتا
    latest = {"date": today, "generated_utc": now.replace(microsecond=0).isoformat(), "model": model,
              **langs, "outlook": outlook, "sources": sources[:10]}
    _event_dates(rep, sources, today)
    for lang in AI_LANGS:
        for e in (rep.get(lang) or {}).get("events") or []:
            e["tier"] = source_tier(e.get("source"))
    fz = _focus_zones(rep.get("focus_zones"), digest_obj.get("statistical_direction_filter"))
    if fz:
        latest["focus"] = fz  # الكلفة تُكتب في سجل Actions فقط، لا في الملفات المنشورة
    latest["config"] = report_config(use_schema)
    latest["structured"] = use_schema                # هل فرض الـ API شكل التقرير (true) أم كُتب نصًّا حرًّا (false)
    last_price = load(PRICES_OUT, {}).get("last") or {}
    if outlook and outlook.get("dirs") and last_price.get("price"):
        olog = load(OUTLOOK_LOG, [])
        br = (digest_obj.get("gold_trend_and_base_rates") or {}).get("base_rates_10_sessions") or {}
        br = br.get("same_week_bucket_and_ma200_side") or next(iter(br.values()), None)
        olog.append({"id": latest["generated_utc"], "date": today, "model": model, "prompt": prompt_fingerprint(), "config": latest["config"],
                     "bias": outlook["bias"], "p": outlook["p"],
                     "dirs": outlook["dirs"], "base": {"date": str(last_price.get("time") or today)[:10], "price": last_price["price"]},
                     **({"base_rates": {k: br[k] for k in ("up", "flat", "down")}} if br else {})})
        save(OUTLOOK_LOG, olog[-300:])
    hist = load(AI_HIST, [])
    hist = [h for h in hist if h.get("generated_utc") != latest["generated_utc"]] + [latest]
    hist = hist[-30:]
    save(AI_HIST, hist)
    rlog = load(AI_RESEARCH_LOG, [])
    rlog.append({"generated_utc": latest["generated_utc"], "model": model, "trigger": list((new_major or {}).keys()) or ["manual"],
                 "queries": queries, "results": sources[:40], "research_map": rep.get("research_map") or []})
    save(AI_RESEARCH_LOG, rlog[-30:])
    log(f"AI report ok: {today}, model {latest['model']}, {u['calls']} calls{'' if use_cache else ' (caching off)'}")
    latest["trigger"] = list((new_major or {}).keys()) or ["manual"]
    hist[-1]["trigger"] = latest["trigger"]
    save(AI_HIST, hist)
    return {"latest": latest,
            "history": [{"date": h["date"], **{k: h[k] for k in AI_LANGS if k in h}, "outlook": h.get("outlook"),
                                           "sources": h.get("sources", []),
                                           "model": h.get("model"), "generated_utc": h.get("generated_utc"),
                                           "trigger": h.get("trigger", [])} for h in hist[-AI_KEEP:]]}, True


AI_LAB_LOG = os.path.join("data", "ai_lab_log.json")


def ai_pipeline_report(data, prev, new_major):
    """تقرير الصيغة الجديدة (المرحلة 3، S8): ai_pipeline.run بطلب حكم حقيقي. الحكم وحده مدفوع والكاتب قالب الكود.
    احتمالات الحكم وبحثه في سجل المختبر AI_LAB_LOG وحده. أي فشل يُرفع إلى main فيطبّق الإعادة والسقف اليومي،
    ويبقى آخر تقرير سليم معروضًا. لا يُكتب في OUTLOOK_LOG: التقييم المقفل يخص الصيغة القديمة."""
    import ai_pipeline as AP
    key = _report_key()
    openrouter = "/" in AI_MODEL
    send = _openrouter if openrouter else _claude_stream
    now = dt.datetime.now(dt.timezone.utc)
    beta = "server-side-fallback-2026-07-01"          # مهارة claude-api: fallbacks "default" يحتاج هذه النسخة
    served = []

    sent = []

    def call(system, user):
        sent.append(user)
        payload = (AP.openrouter_payload(system, user, AI_MODEL, AI_EFFORT) if openrouter
                   else AP.judge_payload(system, user, AI_MODEL, AI_EFFORT, AI_SEARCHES))
        resp = send(payload, key, beta)
        served.append(resp)
        for _ in range(3):                            # البحث قد يتوقف مؤقتًا (pause_turn): يُعاد الرد كما هو ويُكمَل
            if resp.get("stop_reason") != "pause_turn":
                break
            payload["messages"] = payload["messages"] + [{"role": "assistant", "content": resp["content"]}]
            if (resp.get("container") or {}).get("id"):   # تصفية البحث تعمل في حاوية: يُعاد معرّفها كي لا تضيع
                payload["container"] = resp["container"]["id"]
            resp = send(payload, key, beta)
            served.append(resp)
        return resp

    prev_latest = (prev.get("ai") or {}).get("latest") or {}
    def snapshot():
        """ما أُرسل إلى الحكم في الطلب الأول، مضغوطًا في gold-data. ملاحظة الإعادة تُشتق من الرد المرفوض المحفوظ في سجل المختبر."""
        if not sent:
            return None
        try:
            import gzip
            name = now.strftime("%Y-%m-%dT%H%M%S") + ".json.gz"
            os.makedirs(AI_INPUTS, exist_ok=True)
            with gzip.open(os.path.join(AI_INPUTS, name), "wt", encoding="utf-8") as f:
                f.write(sent[0])
            return name
        except Exception as e:
            log("AI inputs snapshot FAILED:", _err(e))
            return None

    try:
        page, lab, st = AP.run(report_digest(data), load(PRICES_OUT, {}).get("daily") or [], now.date(), call, AI_MODEL,
                               _owner_prompt(), prev=prev_latest.get("state") if prev_latest.get("page") else None,
                               max_searches=AI_SEARCHES, now_utc=now, estimates=data.get("estimates"))
    except Exception as e:                            # فشل الطلب نفسه: يُسجَّل في السجل الدائم باسم نوع الخطأ وحده، ثم يُرفع كما هو
        try:
            append_jsonl(AI_LAB_ARCHIVE, [{"date": now.date().isoformat(), "generated_utc": now.isoformat(timespec="seconds"),
                                           "model": AI_MODEL, "fingerprint": AP.pipeline_fingerprint(AI_MODEL, _owner_prompt()),
                                           "status": {"ok": False, "stage": "request", "errors": [type(e).__name__]},
                                           "input_file": snapshot(),
                                           "forced": os.environ.get("AI_FORCE", "").strip().lower() in ("1", "true", "yes")}])
        except Exception as e2:
            log("AI lab archive FAILED:", _err(e2))
        raise
    model = AI_MODEL
    queries, sources = [], []
    for r in served:                                  # من كتب فعلًا (fallback)، وما بحث عنه
        for b in r.get("content") or []:
            if b.get("type") == "fallback":
                model = (b.get("to") or {}).get("model") or model
                log(f"AI fallback: {(b.get('from') or {}).get('model')} -> {model}")
            elif b.get("type") == "server_tool_use" and b.get("name") == "web_search":
                queries.append((b.get("input") or {}).get("query", ""))
            elif b.get("type") == "web_search_tool_result" and isinstance(b.get("content"), list):
                sources += [it.get("url", "") for it in b["content"] if it.get("url", "").startswith("https://")]
    trigger = list((new_major or {}).keys()) or ["manual"]
    # الاستهلاك (ومنه قراءة التخزين المؤقت) في سجل المختبر وحده: gold-data خاص، والوسيط لا يقدّم data/، ولا يدخل سجل Actions
    lab.update({"served_model": model, "trigger": trigger, "status": st, "queries": queries, "results": sources[:40],
                "usage": _usage_sum([r.get("usage") or {} for r in served])})
    # المرحلة 1: كل تقرير مربوط بمدخلاته الفعلية (لقطة خاصة في gold-data ببصمتها)، وسجل المختبر الدائم لا يُقصّ
    lab["forced"] = os.environ.get("AI_FORCE", "").strip().lower() in ("1", "true", "yes")
    lab["input_file"] = snapshot()
    save(AI_LAB_LOG, (load(AI_LAB_LOG, []) + [lab])[-60:])
    try:
        append_jsonl(AI_LAB_ARCHIVE, [lab])
    except Exception as e:
        log("AI lab archive FAILED:", _err(e))
    log(f"AI pipeline: {st['stage']}, {st['calls']} judge request(s), {len(served)} API call(s), {len(queries)} search(es)")
    if page is None:                                  # أسماء الفحوص وحدها، بلا نص من رد النموذج
        raise AIReportError("gate", f"{st['stage']}: {', '.join(st['errors'][:3]) or 'failed'}")
    state = page.pop("_state")
    page["status"]["model"] = model
    rec = {"date": now.date().isoformat(), "generated_utc": now.replace(microsecond=0).isoformat(), "model": model,
           "page": page, "state": state, "trigger": trigger}
    hist = [h for h in load(AI_HIST, []) if h.get("generated_utc") != rec["generated_utc"]] + [rec]
    save(AI_HIST, hist[-30:])
    shown = [{k: h[k] for k in ("date", "generated_utc", "model", "page", "trigger") if k in h} for h in hist[-AI_KEEP:]]
    return {"latest": rec, "history": shown}, True


# ---------------------------------------------------------------- positioning: OI read, concentration, MM cost basis
EXP_DIR = os.path.join("data", "experiments")


def haiku_experiment(data, model, effort="xhigh"):
    """تجربة مؤقتة ليوم واحد: نموذج ثانٍ يقرأ تقرير Opus المنشور اليوم أولًا، ثم يكتب تقريره هو.
    لا يمسّ سجل الانحياز ولا التقرير المعروض، ويُحفظ في data/experiments. التكلفة تُكتب في سجل Actions فقط."""
    key = os.environ.get("ANTHROPIC_API_KEY", "").strip()
    if not key:
        log("experiment skipped: no ANTHROPIC_API_KEY")
        return None
    now = dt.datetime.now(dt.timezone.utc)
    today = now.date().isoformat()
    tag = model.split("-")[1]                        # haiku
    path = os.path.join(EXP_DIR, f"{tag}_{today}.json")
    if os.path.exists(path):
        log("experiment: already done today:", path)
        return None
    opus = (data.get("ai") or {}).get("latest") or {}
    if not isinstance(opus.get("ar"), dict):
        log("experiment: no published report to read first")
        return None
    digest = json.dumps(report_digest(data), ensure_ascii=False, separators=(",", ":"))
    user = (f"Date (UTC): {today}.\nPlatform data (JSON; t = tonnes, contracts = COMEX GC 100-oz contracts):\n{digest}\n\n"
            "Another analyst (Claude Opus 5.5) wrote the report below today, before the US morning releases. "
            "Read it first. Then write your own report from the platform data: say openly where you agree and where "
            "you disagree with it, give your own bias, and say what you would change in its reasoning and why. "
            "Search only for what is new.\n\n"
            "Opus report (JSON):\n" + json.dumps({"outlook": opus.get("outlook"), "ar": opus["ar"]}, ensure_ascii=False) +
            "\n\nThen return the JSON report.")
    system = AI_SYSTEM.replace("{max_searches}", str(AI_SEARCHES))
    owner = _owner_prompt()
    if owner:
        system += ("\n\nStanding instructions from the platform owner (written in Arabic). Follow them within the rules and "
                   "the JSON shape above; if they ever conflict, the rules above win:\n" + owner)
    messages = [{"role": "user", "content": user}]
    # web_search_20250305: web_search_20260209 is not offered to Haiku
    tools = [{"type": "web_search_20250305", "name": "web_search", "max_uses": AI_SEARCHES}]
    resp, turns, spent = None, [], []
    # xhigh thinking plus searches used all 64,000 tokens in the last run without writing any text (stop=max_tokens),
    # so the limit is Haiku's maximum; a larger budget costs only what is actually generated
    payload = {"model": model, "max_tokens": 128000, "messages": messages, "tools": tools,
               "system": [{"type": "text", "text": system, "cache_control": {"type": "ephemeral"}}],
               "cache_control": {"type": "ephemeral"}, "output_config": {"effort": effort}}
    resp = _claude_stream(payload, key, None)
    spent.append(resp.get("usage") or {})
    turns = [resp]
    for _ in range(3):
        if resp.get("stop_reason") != "pause_turn":
            break
        payload["messages"] = payload["messages"] + [{"role": "assistant", "content": resp["content"]}]
        resp = _claude_stream(payload, key, None)
        spent.append(resp.get("usage") or {})
        turns.append(resp)
    u = _usage_sum(spent)
    blocks = [b.get("type") for t in turns for b in t.get("content", [])]
    log(f"EXPERIMENT {model} effort={effort}: stop={resp.get('stop_reason')} blocks={blocks}; {u['calls']} calls")
    if resp.get("stop_reason") == "refusal":
        raise RuntimeError("experiment: request declined")
    queries, sources, text = [], [], ""
    for t in turns:
        for b in t.get("content", []):
            if b.get("type") == "server_tool_use" and b.get("name") == "web_search":
                queries.append((b.get("input") or {}).get("query", ""))
            elif b.get("type") == "web_search_tool_result" and isinstance(b.get("content"), list):
                for it in b["content"]:
                    u = it.get("url", "")
                    if u.startswith("https://") and u not in [x["url"] for x in sources]:
                        sources.append({"url": u, "title": (it.get("title") or "")[:140]})
    for b in resp.get("content", []):
        if b.get("type") == "text":
            text += b.get("text", "")
    i, j = text.find("{"), text.rfind("}")
    if i < 0 or j < i:
        raise RuntimeError(f"experiment: no JSON in the reply (stop={resp.get('stop_reason')}, blocks={blocks})")
    rep = json.loads(text[i:j + 1])
    if not isinstance(rep.get("ar"), dict):
        raise RuntimeError("experiment: report has no ar block")
    outlook = _outlook(rep)
    save(path, {"date": today, "generated_utc": now.replace(microsecond=0).isoformat(), "model": model, "effort": effort,
                "outlook": outlook, "ar": rep["ar"], "research_map": rep.get("research_map") or [], "queries": queries,
                "opus": {"generated_utc": opus.get("generated_utc"), "model": opus.get("model"),
                         "outlook": opus.get("outlook"), "headline": (opus.get("ar") or {}).get("headline")}})
    return path


def _price_at(daily, d):
    i = bisect.bisect_right([r[0] for r in daily], d) - 1
    return daily[i][1] if i >= 0 else None


OI_FLAT_PCT = 0.2          # تغيّر Open Interest أقل من 0.2٪ لا يُعدّ دخول أموال ولا خروجها
GC_MONTHS = (2, 4, 6, 8, 10, 12)


def _oi_kind(dp, doi, oi):
    if oi and abs(doi) / oi * 100 < OI_FLAT_PCT:
        return "flat_oi"
    return ("new_longs" if doi > 0 else "short_covering") if dp > 0 else ("new_shorts" if doi > 0 else "long_liquidation")


def gc_roll(today=None):
    """أول يوم إشعار (FND) لعقد GC النشط: آخر يوم عمل في الشهر السابق لشهر التسليم. قبله بثلاثة أسابيع يدوّر
    المتداولون مراكزهم إلى العقد التالي فيتشوّه تغيّر Open Interest."""
    today = today or dt.date.today()
    for y in (today.year, today.year + 1):
        for m in GC_MONTHS:
            fnd = first_notice(y, m)
            if fnd >= today:
                days = (fnd - today).days
                return {"contract": f"{y}-{m:02d}", "fnd": fnd.isoformat(), "days": days, "warn": days <= 21}


def positioning(d):
    """قراءة Open Interest مع السعر، وتغيّر تركّز أكبر المتداولين، ومتوسط تكلفة صافي Long لدى Managed Money.
    التكلفة: كلما زاد صافي Long يُضاف الجزء الجديد بسعر الذهب يوم التقرير (متوسط مرجّح)، ولا تتغير عند التقليص،
    وتبدأ من جديد إن انقلب الصافي إلى Short. تقدير تقريبي: لا نعرف أسعار تنفيذهم الفعلية."""
    daily = load(PRICES_OUT, {}).get("daily") or []
    nc, mm = d.get("noncomm") or [], (d.get("cot_disagg") or {}).get("mm") or []
    if len(nc) < 5 or not daily:
        return None
    def oi_read(a, b):
        # مراكز Spread (شراء شهر وبيع آخر) ترفع Open Interest بلا اتجاه، فتُطرح قبل الحكم
        pa, pb = _price_at(daily, a[0]), _price_at(daily, b[0])
        dp, doi, dsp = pb / pa - 1, b[4] - a[4], b[3] - a[3]
        return {"from": a[0], "to": b[0], "price_pct": round(dp * 100, 2), "oi_change": doi, "spread_change": dsp,
                "oi_change_dir": doi - dsp, "oi": b[4], "read": _oi_kind(dp, doi - dsp, b[4])}
    # المقارنات الأسبوعية بتاريخ المراكز (أقرب سجل قبل 7 و21 يومًا)، لا بالإصدار السابق: COT يصدر مرتين أسبوعيًا من 16 ديسمبر
    i = len(nc) - 1
    j1, j3 = cot_week_back(nc, i, 1), cot_week_back(nc, i, 3)
    out = {"oi_1w": oi_read(nc[j1 if j1 is not None else -2], nc[-1]), "oi_3w": oi_read(nc[j3 if j3 is not None else -4], nc[-1]),
           "oi_series": [[r[0], r[4], _price_at(daily, r[0])] for r in cot_since(nc, 104)]}
    cost, net0, ser = None, 0, []
    for r in cot_since(mm, 260):
        net, px = r[1] - r[2], _price_at(daily, r[0])
        if px is None:
            continue
        if net <= 0:
            cost = None
        elif cost is None or net0 <= 0:
            cost = px
        elif net > net0:
            cost = (cost * net0 + px * (net - net0)) / net
        net0 = net
        ser.append([r[0], net, round(cost, 1) if cost else None, px])
    if ser and ser[-1][2]:
        last_px = (load(PRICES_OUT, {}).get("last") or {}).get("price") or daily[-1][1]
        start13 = (dt.date.fromisoformat(ser[-1][0]) - dt.timedelta(weeks=13)).isoformat()     # 13 أسبوعًا بالزمن
        adds = [(ser[i][1] - ser[i - 1][1], ser[i][3]) for i in range(1, len(ser)) if ser[i][0] > start13 and ser[i][1] > ser[i - 1][1]]
        recent = round(sum(a * px for a, px in adds) / sum(a for a, _ in adds), 1) if adds else None
        out["mm_cost"] = {"date": ser[-1][0], "net": ser[-1][1], "avg_cost": ser[-1][2], "price_now": last_px,
                          "pnl_pct": round((last_px / ser[-1][2] - 1) * 100, 2),
                          "recent_cost_13w": recent, "recent_added_13w": sum(a for a, _ in adds),
                          "recent_pnl_pct": round((last_px / recent - 1) * 100, 2) if recent else None, "series": ser[-60:]}
    ex = (d.get("cot_extra") or {})
    if ex.get("rows"):
        cols, rows = ex["columns"], ex["rows"]
        get = lambda row, c: row[1 + cols.index(c)]
        k4 = cot_week_back(rows, len(rows) - 1, 4)
        out["concentration"] = {c: {"now": get(rows[-1], c), "4w_ago": get(rows[k4], c) if k4 is not None else None}
                                for c in cols}
        out["concentration"]["date"] = rows[-1][0]
        out["concentration"]["4w_from"] = rows[k4][0] if k4 is not None else None
    od = d.get("oi_daily") or []
    if len(od) > 1:
        a, b = od[-2], od[-1]
        out["oi_daily_last"] = {"date": b[0], "oi": b[1], "change": b[1] - a[1], "volume": b[2],
                                "price_pct": round((_price_at(daily, b[0]) / _price_at(daily, a[0]) - 1) * 100, 2)}
        # الطبقة ١ (الآن): CME اليومي لآخر جلسة و5 و15 جلسة
        reads = []
        for n in (1, 5, 15):
            if len(od) > n:
                a = od[-1 - n]
                dp = _price_at(daily, b[0]) / _price_at(daily, a[0]) - 1
                reads.append({"sessions": n, "from": a[0], "to": b[0], "price_pct": round(dp * 100, 2), "oi_change": b[1] - a[1],
                              "oi": b[1], "avg_volume": round(sum(x[2] for x in od[-n:]) / n), "read": _oi_kind(dp, b[1] - a[1], b[1])})
        out["oi_daily_reads"] = reads
        out["oi_daily_series"] = [[x[0], x[1], _price_at(daily, x[0])] for x in od[-60:]]
    # الطبقة ٢ (التأكيد): من غيّر مراكزه في آخر أسبوع COT
    cats = {"mm": mm, "swap": (d.get("cot_disagg") or {}).get("swap") or [], "prod": (d.get("cot_disagg") or {}).get("prod") or []}
    who, frm = {}, None
    for k, r in cats.items():
        if len(r) > 1:
            j = cot_week_back(r, len(r) - 1, 1)
            a, b = r[j if j is not None else -2], r[-1]
            frm = frm or a[0]
            who[k] = {"long": b[1] - a[1], "short": b[2] - a[2], "spread": (b[3] - a[3]) if len(b) > 3 else 0,
                      "net": (b[1] - b[2]) - (a[1] - a[2])}
    if who:
        out["who"] = {"from": frm, "to": cats["mm"][-1][0] if cats["mm"] else nc[-1][0], **who}
    # الحكم: من أحدث طبقة، مع اتفاقها أو خلافها مع COT
    dr = out.get("oi_daily_reads") or []
    prim = next((x for x in dr if x["sessions"] == 5), dr[0] if dr else None)
    if prim:
        out["verdict"] = {"source": "cme", "sessions": prim["sessions"], "to": prim["to"], "read": prim["read"],
                          "cot_read": out["oi_1w"]["read"], "cot_to": out["oi_1w"]["to"], "agree": prim["read"] == out["oi_1w"]["read"]}
    else:
        out["verdict"] = {"source": "cot", "to": out["oi_1w"]["to"], "read": out["oi_1w"]["read"]}
    out["roll"] = gc_roll()
    return out


POS_NOTE_SYSTEM = """You write ONE short sentence (max 28 words) in Arabic reading COMEX gold futures positioning for a dashboard.
Data has three layers: (1) CME daily open interest with price (freshest, 1/5/15 sessions; cannot split spreads),
(2) COT 'who': changes over the last week (from/to dates) in long/short/spread for managed_money (mm), swap dealers, producers (two to five days old),
(3) mm_cost: estimated average entry of the Managed Money net long vs today's price.
Reads: new_longs, new_shorts = fresh money; short_covering, long_liquidation = exits; flat_oi = no meaningful change.
In COT reads, oi_change_dir already removes spread positions, which add open interest without direction.
Rules: lead with the freshest layer and say its date; say whether COT agrees and who moved; mention mm_cost only if it changes
the meaning (e.g. recent buyers under water = loss-cutting). If roll.warn is true, say open-interest changes are distorted by the roll.
Never write internal codes or field names (flat_oi, long_liquidation, oi_change_dir, mm_cost, roll.warn...): say them in plain words
(e.g. "open interest barely changed", "longs exiting"). Never invent causes or news, never call selling profit-taking unless mm_cost shows profit, no trade advice, no hype.
Arabic in Modern Standard Arabic, keep terms like Open Interest, COT, Managed Money, Long, Short, Spread in English.
Return only JSON: {"ar": "..."}"""


POS_NOTE_V = 3              # رفعه يعيد كتابة السطر عند تغيير التعليمات


def positioning_note(pos, prev_note):
    """سطر رأي Claude لهذا القسم: يُكتب فقط حين تصل بيانات يومية أو أسبوعية جديدة (Haiku، بلا بحث)."""
    key = os.environ.get("ANTHROPIC_API_KEY", "").strip()
    stamp = f"{(pos.get('oi_daily_last') or {}).get('date')}|{pos['oi_1w']['to']}"
    force = os.environ.get("AI_FORCE", "").strip().lower() in ("1", "true", "yes")
    if prev_note and prev_note.get("stamp") == stamp and prev_note.get("v") == POS_NOTE_V and not force:
        return prev_note
    if not key:
        return prev_note
    data = {k: v for k, v in pos.items() if k not in ("oi_series", "oi_daily_series", "concentration", "ai_note")}
    if "mm_cost" in data:
        data["mm_cost"] = {k: v for k, v in data["mm_cost"].items() if k != "series"}
    resp = _claude({"model": WGC_MODEL, "max_tokens": 1500, "thinking": {"type": "disabled"}, "system": POS_NOTE_SYSTEM,
                    "messages": [{"role": "user", "content": json.dumps(data, ensure_ascii=False, separators=(",", ":"))}]}, key)
    txt = "".join(b.get("text", "") for b in resp.get("content", []) if b.get("type") == "text")
    got = json.loads(txt[txt.find("{"):txt.rfind("}") + 1])
    if not all(isinstance(got.get(k), str) and got[k].strip() for k in AI_LANGS):
        raise RuntimeError("positioning note: missing languages")
    log(f"positioning note ok ({stamp})")
    return {"stamp": stamp, "v": POS_NOTE_V, "generated_utc": dt.datetime.now(dt.timezone.utc).replace(microsecond=0).isoformat(),
            "model": resp.get("model", WGC_MODEL), **{k: got[k].strip() for k in AI_LANGS}}


# ---------------------------------------------------------------- data checks before publishing
def series_issues(label, s, lo=None, hi=None, jump=None, jump_abs=None, max_gap=None, tail=30):
    """أخطاء منطقية في آخر نقاط سلسلة [[تاريخ، قيمة], ...]: قيمة خارج المدى، قفزة غير معقولة، فجوة تواريخ، ترتيب أو تاريخ مستقبلي."""
    if not s:
        return [f"{label}: empty"]
    t, out = s[-tail:], []
    v = t[-1][1]
    if lo is not None and not lo <= v <= hi:
        out.append(f"{label}: latest value {v} outside {lo}..{hi}")
    if t[-1][0][:10] > (dt.date.today() + dt.timedelta(days=2)).isoformat():
        out.append(f"{label}: date in the future ({t[-1][0]})")
    for a, b in zip(t, t[1:]):
        gap = (dt.date.fromisoformat(b[0][:10]) - dt.date.fromisoformat(a[0][:10])).days
        if gap <= 0:
            out.append(f"{label}: dates out of order at {b[0]}")
        elif max_gap and gap > max_gap:
            out.append(f"{label}: {gap}-day gap before {b[0]}")
        elif jump and a[1] and abs(b[1] / a[1] - 1) > jump:
            out.append(f"{label}: {(b[1] / a[1] - 1) * 100:+.1f}% jump on {b[0]}")
        elif jump_abs and abs(b[1] - a[1]) > jump_abs:
            out.append(f"{label}: {b[1] - a[1]:+.2f} jump on {b[0]}")
        else:
            continue
        break
    return out


def check_data(name, d):
    """فحص ما جُلب للتو قبل نشره. أي مشكلة تعني: نبقي آخر بيانات سليمة ونُظهر تحذيرًا في القسم."""
    p = []
    if name == "comex":
        c = d.get("comex") or {}
        p += series_issues("COMEX total", c.get("total"), 50_000, 3_000_000, jump=0.15)
        if c.get("registered") and c.get("total") and c["registered"][-1][1] > c["total"][-1][1]:
            p.append("COMEX registered above total")
    elif name == "etf":
        p += series_issues("GLD", (d.get("etf") or {}).get("GLD"), 200_000, 2_500_000, jump=0.05)
    elif name == "etf2":
        for k, ser in (d.get("etf2") or {}).items():
            if ser:
                p += series_issues(k, ser, 1_000, 2_500_000, jump=0.10)
    elif name == "physical":
        ph = d.get("physical") or {}
        if ph.get("efp"):
            p += series_issues("EFP", [r[:2] for r in ph["efp"]], -300, 300, jump_abs=150, max_gap=10)
        if ph.get("sh"):
            p += series_issues("Shanghai premium", [r[:2] for r in ph["sh"]], -400, 400, jump_abs=200, max_gap=14)
    elif name in ("cot", "cot_legacy"):
        recs = (d.get("cot_disagg") or {}).get("mm") if name == "cot" else d.get("noncomm")
        p += series_issues(name, [r[:2] for r in recs or []], 0, 2_000_000, tail=12)
        if recs and min(recs[-1][1], recs[-1][2]) < 0:
            p.append(f"{name}: negative positions")
    elif name == "cot_usd":
        nc = (d.get("usd_cot") or {}).get("noncomm")
        p += series_issues("USD COT", [r[:2] for r in nc or []], 0, 500_000, tail=12)
        if nc and min(nc[-1][1], nc[-1][2]) < 0:
            p.append("USD COT: negative positions")
    elif name == "safe":
        s = (d.get("china_safe") or {}).get("series")
        p += series_issues("China SAFE", s, 1_500_000, 4_000_000, jump=0.03, max_gap=45, tail=12)
        imf = dict((d.get("countries") or {}).get("CHN") or [])
        for m, kg in s or []:                                # الشهر نفسه في المصدرين: الرقم واحد (فرق التقريب إلى 10 آلاف أونصة)
            if m in imf and abs(kg - imf[m]) > 0.002 * imf[m]:
                p.append(f"China SAFE {m[:7]} differs from IMF by {abs(kg - imf[m]) / imf[m]:.1%}")
    elif name == "imf":
        p += series_issues("central banks", (d.get("central_banks") or {}).get("series"), 10_000_000, 50_000_000, jump=0.03, max_gap=45, tail=12)
    elif name == "macro":
        m = d.get("macro") or {}
        p += series_issues("real 10y", m.get("real10"), -4, 8, jump_abs=0.6, max_gap=10)
        for k, lo, hi, ja in (("nom10", -1, 15, 0.6), ("be10", -1, 6, 0.5)):
            if m.get(k):
                p += series_issues(k, m[k], lo, hi, jump_abs=ja, max_gap=10)
        if m.get("dxy"):
            p += series_issues("DXY", m["dxy"], 60, 160, jump=0.04, max_gap=10)
        if m.get("vix"):
            p += series_issues("VIX", m["vix"], 5, 150, max_gap=10)
        if m.get("nq"):
            p += series_issues("NQ", m["nq"], 1000, 100000, jump=0.15, max_gap=10)
        f = m.get("fed") or {}
        if f:
            if not -1 <= (f.get("effr") or [0, 0])[1] <= 20:
                p.append(f"Fed funds {f.get('effr')} out of range")
            for k in ("cpi", "core"):
                if f.get(k) and not -5 <= f[k]["yoy"] <= 25:
                    p.append(f"{k} YoY {f[k]['yoy']} out of range")
    elif name == "vp":
        for s in (d.get("vp") or {}).get("sessions") or []:
            if not (s["val"] <= s["poc"] <= s["vah"] and 500 < s["poc"] < 30000):
                p.append(f"VP {s['session']}: POC {s['poc']} outside VA {s['val']}-{s['vah']}")
    elif name == "oi_daily":
        p += series_issues("CME daily OI", [r[:2] for r in d.get("oi_daily") or []], 100_000, 2_000_000, jump=0.15, max_gap=7)
    elif name == "gex":
        g = d.get("gex") or {}
        S = g.get("spot") or 0
        if not 50 <= S <= 2000:
            p.append(f"GEX: GLD price {S} out of range")
        for k in ("call_wall", "put_wall", "zero_all"):
            if g.get(k) is not None and S and abs(g[k] / S - 1) > 0.3:
                p.append(f"GEX: {k} {g[k]} too far from price {S}")
    return p


# ---------------------------------------------------------------- bias track record (scored after 14 days)
OUTLOOK_DAYS, OUTLOOK_BAND = 14, 0.02


def score_outlooks():
    """يقارن كل انحياز واحتمالاته بما فعله الذهب بعد 14 يومًا: صعود إن زاد أكثر من 2٪، هبوط إن نقص أكثر من 2٪، وإلا عرضي.
    Brier = مجموع (الاحتمال − النتيجة)² على الاتجاهات الثلاثة: 0 مثالي، و0.667 لمن يعطي كل اتجاه الثلث."""
    log_ = load(OUTLOOK_LOG, [])
    daily = load(PRICES_OUT, {}).get("daily") or []
    if not log_ or not daily:
        return None
    days = [r[0] for r in daily]
    changed = False
    for e in log_:
        if e.get("result") or not e.get("base"):
            continue
        due = (dt.date.fromisoformat(e["base"]["date"]) + dt.timedelta(days=OUTLOOK_DAYS)).isoformat()
        if days[-1] <= due:
            continue                                    # لم تُغلق جلسة بعد تاريخ الاستحقاق
        i = bisect.bisect_right(days, due) - 1
        close = daily[i][1]
        ret = close / e["base"]["price"] - 1
        out = "up" if ret > OUTLOOK_BAND else "down" if ret < -OUTLOOK_BAND else "flat"
        probs = dict(zip(e["dirs"], [x / 100 for x in e["p"]]))
        brier = sum((probs.get(k, 0) - (k == out)) ** 2 for k in ("up", "flat", "down"))
        e["result"] = {"date": daily[i][0], "price": close, "ret": round(ret * 100, 2), "outcome": out,
                       "bias_hit": {"bullish": "up", "bearish": "down", "neutral": "flat"}[e["bias"]] == out,
                       "p_outcome": round(probs.get(out, 0) * 100), "brier": round(brier, 3)}
        if e.get("base_rates"):
            tot = sum(e["base_rates"].values()) or 1
            e["result"]["brier_base"] = round(sum((e["base_rates"][k] / tot - (k == out)) ** 2 for k in ("up", "flat", "down")), 3)
        changed = True
    if changed:
        save(OUTLOOK_LOG, log_)
    need = SC_RULES["fable"]["prelim_windows"]
    summ = {**_track_stats(log_, need), "windows_prelim": need, "windows_final": SC_RULES["fable"]["min_windows"]}
    summ["metrics_withheld"] = "hit" not in summ          # الصفحة والبريد يقرآن هذا الملخص: لا متوسطات قبل العتبة
    dr = outlook_direction(log_)
    if dr:
        dneed = SC_RULES["fable_direction"]["prelim_windows"]
        summ["direction"] = dr if dr["windows"] >= dneed else {k: dr[k] for k in ("n", "n_lean", "windows") if k in dr}
    # كل نموذج على حدة، وكل نسخة تعليمات على حدة (بصمة AI_SYSTEM وprompts/fable.md؛ ما قبل 6 نوفمبر بلا بصمة)،
    # بالقاعدة نفسها: الأعداد دائمًا، والمتوسطات بعد عتبة النوافذ في المجموعة نفسها
    byx, byp, byc = {}, {}, {}
    for e in log_:
        byx.setdefault(e.get("model") or "?", []).append(e)
        byp.setdefault(e.get("prompt") or "unrecorded", []).append(e)
        byc.setdefault(e.get("config") or "unrecorded", []).append(e)
    summ["by_model"] = {m: _track_stats(es, need) for m, es in byx.items()}
    summ["by_prompt"] = {k: {"since": es[0].get("date"), **_track_stats(es, need)} for k, es in byp.items()}
    summ["by_config"] = {k: {"since": es[0].get("date"), **_track_stats(es, need)} for k, es in byc.items()}
    return {"summary": summ, "days": OUTLOOK_DAYS, "band": OUTLOOK_BAND * 100, "rows": log_[-30:]}


def _track_stats(es, need):
    """إحصاءات مجموعة توقعات (المادة 20): الأعداد والنوافذ المستقلة دائمًا. نسبة الإصابة ومتوسط Brier واحتمال النتيجة
    بعد `need` نافذة مستقلة من التوقعات المقيَّمة فقط. والمقارنة بالمعدل التاريخي (brier_base وbrier_paired وskill)
    بعد `need` نافذة من التوقعات المقيَّمة التي لها معدل تاريخي فقط. قبل ذلك تغيب، فلا يُقرأ غياب الدليل صفرًا."""
    scored = [e for e in es if e.get("result")]
    based = [e for e in scored if "brier_base" in e["result"]]
    dates = lambda xs: [e["base"]["date"] for e in xs if e.get("base")]
    out = {"n": len(scored), "pending": len(es) - len(scored), "windows": _windows(dates(scored)),
           "n_base": len(based), "windows_base": _windows(dates(based))}
    rs = [e["result"] for e in scored]
    if rs and out["windows"] >= need:
        out.update(hit=round(sum(r["bias_hit"] for r in rs) / len(rs) * 100), brier=round(sum(r["brier"] for r in rs) / len(rs), 3),
                   brier_naive=0.667, p_outcome=round(sum(r["p_outcome"] for r in rs) / len(rs)))
    if based and out["windows_base"] >= need:
        b = sum(e["result"]["brier"] for e in based) / len(based)
        bb = sum(e["result"]["brier_base"] for e in based) / len(based)
        # brier_paired: Brier النموذج على التوقعات نفسها التي لها معدل تاريخي، فتُقارن بـ brier_base زوجًا بزوج
        out.update(brier_base=round(bb, 3), brier_paired=round(b, 3), skill=round((1 - b / bb) * 100, 1) if bb else None)
    return out


def outlook_direction(log_):
    """الاتجاه وحده: في النوافذ التي تحرّك فيها الذهب أكثر من 2٪ فقط، هل كان ميل النموذج (صعود مقابل هبوط، مع تجاهل
    العرضي) في الجهة الصحيحة؟ ومعه Brier ثنائي لحصة الصعود صعود ÷ (صعود + هبوط): 0.25 لمن يقول 50/50 دائمًا."""
    dec = [e for e in log_ if e.get("result") and e["result"]["outcome"] != "flat"]
    if not dec:
        return None
    hits, br, brb = [], [], []
    for e in dec:
        P = dict(zip(e["dirs"], e["p"]))
        u, dn = P.get("up", 0), P.get("down", 0)
        up = e["result"]["outcome"] == "up"
        if u != dn:
            hits.append((u > dn) == up)
        br.append(((u / (u + dn) if u + dn else 0.5) - up) ** 2)
        b = e.get("base_rates") or {}
        if b.get("up", 0) + b.get("down", 0):
            brb.append((b["up"] / (b["up"] + b["down"]) - up) ** 2)
    out = {"n": len(dec), "n_lean": len(hits), "hit": round(sum(hits) / len(hits) * 100) if hits else None,
           "brier": round(sum(br) / len(br), 3), "brier_coin": 0.25,
           "windows": _windows([e["base"]["date"] for e in dec if e.get("base")])}
    if len(brb) == len(br):
        bb = sum(brb) / len(brb)
        out.update(brier_base=round(bb, 3), skill=round((1 - out["brier"] / bb) * 100, 1) if bb else None)
    return out


MIRROR_MIN = 10


def performance_mirror():
    """مرآة الأداء: ملخص سجل انحيازات النموذج نفسه بعد تقييمها، يُعطى له ليصحح معايرته. يعمل تلقائيًا من التقييم
    العاشر؛ قبل ذلك العيّنة أصغر من أن تفيد وقد تضلّل."""
    log_ = [e for e in load(OUTLOOK_LOG, []) if e.get("result")]
    if len(log_) < MIRROR_MIN:
        return None
    n = len(log_)
    res = [e["result"] for e in log_]
    calib = {}
    for k in ("up", "flat", "down"):
        pred = [dict(zip(e["dirs"], e["p"])).get(k, 0) for e in log_]
        calib[k] = {"avg_predicted_pct": round(sum(pred) / n), "realized_pct": round(sum(r["outcome"] == k for r in res) / n * 100)}
    starts = sorted(dt.date.fromisoformat(e["base"]["date"]) for e in log_)
    indep, last = 0, None
    for d in starts:                                     # نوافذ 14 يومًا لا تتداخل: العيّنة المستقلة الفعلية
        if last is None or (d - last).days >= OUTLOOK_DAYS:
            indep, last = indep + 1, d
    out = {"scored_reports": n, "independent_14d_windows": indep,
           "bias_hit_rate_pct": round(sum(r["bias_hit"] for r in res) / n * 100),
           "avg_brier": round(sum(r["brier"] for r in res) / n, 3),
           "calibration": calib,
           "last_10": [{"date": e["date"], "bias": e["bias"], "p": dict(zip(e["dirs"], e["p"])), "outcome": e["result"]["outcome"],
                        "ret_pct": e["result"]["ret"]} for e in log_[-10:]],
           "note": ("Your own scored forecasts (14 days, ±2% band). Use them to correct systematic errors, e.g. if you predict "
                    "a direction more often than it happens, lower it. Overlapping windows make the sample smaller than it looks "
                    "(see independent_14d_windows): do not over-react to a few results.")}
    based = [r for r in res if "brier_base" in r]
    if based:
        b, bb = sum(r["brier"] for r in based) / len(based), sum(r["brier_base"] for r in based) / len(based)
        out["vs_base_rates"] = {"avg_brier_base_rate_forecast": round(bb, 3), "skill_pct": round((1 - b / bb) * 100, 1) if bb else None,
                                "n": len(based)}
    return out


# ---------------------------------------------------------------- main: release-aware scheduler
SECTIONS = {
    "price": (fetch_prices, ()),
    "imf": (fetch_imf, ("countries", "central_banks")),
    "safe": (fetch_safe, ("china_safe",)),
    "cot": (fetch_cot, ("banks", "cot_disagg")),
    "cot_legacy": (fetch_cot_legacy, ("noncomm", "noncomm_source", "cot_extra", "oi_fo")),
    "cot_usd": (fetch_cot_usd, ("usd_cot",)),
    "deliveries": (fetch_deliveries, ()),
    "comex": (fetch_comex, ()),
    "etf": (fetch_gld, ("etf",)),
    "etf2": (fetch_etfs, ("etf2", "etf2_errors")),
    "physical": (fetch_physical, ("physical",)),
    "f13": (fetch_f13, ("f13",)),
    "f13_early": (fetch_f13_early, ("f13_early",)),
    "wgc": (fetch_wgc, ("wgc_etf",)),
    "macro": (fetch_macro, ("macro", "liquidation")),
    "gex": (fetch_gex, ("gex",)),
    "oi_daily": (fetch_oi_daily, ("oi_daily",)),
    "vp": (fetch_vp, ("vp",)),
    "calendar": (fetch_calendar, ("calendar",)),
}
CHECK_KEYS = {"comex": ("comex",), "deliveries": ("deliveries",)}     # مفاتيح تُبنى من ملفات السجل لا من دالة الجلب
MAJOR = ("cot", "cot_legacy", "imf", "f13", "wgc")      # تقارير كبرى تستحق تقريرًا ذكيًا جديدًا


def latest_of(name, d):
    """تاريخ أحدث تقرير لكل مصدر، لاكتشاف صدور تقرير جديد."""
    try:
        if name == "imf":
            return max(s[-1][0] for s in (d.get("countries") or {}).values())
        if name == "safe":
            return d["china_safe"]["series"][-1][0]
        if name == "cot":
            return d["cot_disagg"]["swap"][-1][0]
        if name == "cot_legacy":
            return d["noncomm"][-1][0]
        if name == "cot_usd":
            return d["usd_cot"]["noncomm"][-1][0]
        if name == "deliveries":
            return max((d.get("deliveries") or {}).get("daily") or {"": 0}) or None
        if name == "comex":
            return d["comex"]["total"][-1][0]
        if name == "etf":
            return d["etf"]["GLD"][-1][0]
        if name == "etf2":
            return max(v[-1][0] for v in d["etf2"].values() if v)
        if name == "physical":
            return max(v[-1][0] for k, v in d["physical"].items() if k in ("efp", "sh") and v)
        if name == "f13":
            return d["f13"]["periods"][-1]["p"]
        if name == "f13_early":
            return d["f13_early"]["latest_filed"]           # None قبل أول إيداع في الربع الجاري
        if name == "wgc":
            return d["wgc_etf"][-1]["data_month"]
        if name == "macro":
            return d["macro"]["real10"][-1][0]
        if name == "gex":
            return d["gex"]["asof"][:10]
        if name == "oi_daily":
            return d["oi_daily"][-1][0]
        if name == "vp":
            return d["vp"]["sessions"][-1]["session"]
    except Exception:
        return None
    return None


def hours_since(iso, now=None):
    if not iso:
        return 1e9
    return ((now or dt.datetime.now(dt.timezone.utc)) - dt.datetime.fromisoformat(iso)).total_seconds() / 3600


def is_due(name, st, prev, now=None):
    """متى نفحص كل مصدر: قرب موعد التقرير المتوقع فقط، بدل فحص كل شيء كل ساعة."""
    if os.environ.get("FULL_REFRESH", "").strip().lower() in ("1", "true", "yes"):
        return True
    now = now or dt.datetime.now(dt.timezone.utc)
    if name == "price":
        return True                                                        # كل ساعة
    if name in ("cot", "cot_legacy"):
        # 20 ديسمبر 2026: مراقبة خفيفة كل تشغيل تجلب أي إصدار جديد (داخل جدول CFTC أو خارجه)، والجدول الرسمي احتياطًا
        return cot_is_due(latest_of(name, prev), now, st.get("checked"), prev.get("cot_releases"))
    if name == "cot_usd":
        # المراقبة نفسها (تسأل عن عقد الذهب: الإصدار واحد). وإن جاء إصدار بلا عقد الدولار، لا نكرر الطلب كل تحديث:
        # بعد محاولة رأت فيها المراقبة التاريخ نفسه ننتظر 3 ساعات تقريبًا
        due = cot_is_due(latest_of(name, prev), now, st.get("checked"), prev.get("cot_releases"))
        seen = _COT_PROBE.get("latest")
        if due and seen and st.get("probe_seen") == seen and hours_since(st.get("checked"), now) < 2.8:
            return False
        if due and seen:
            st["probe_seen"] = seen
        return due
    if name == "gex":
        # Refresh the independent reference before the first eligible daily report.
        ny = now.astimezone(NEW_YORK)
        if os.getenv("GLD_ENGINE") == "on" and is_session(ny.date()) and (9,0) <= (ny.hour,ny.minute) < (9,30):
            return hours_since(st.get("checked"), now) >= .45
        # أثناء جلسة الأسهم الأمريكية (9:30 إلى 16:15 نيويورك، مع توقيت الصيف) يتحرك GLD وتتغير سلسلة الخيارات: كل تحديث
        ny = now.astimezone(NEW_YORK)
        if is_session(ny.date()) and (9, 30) <= (ny.hour, ny.minute) < (16, 15):
            return hours_since(st.get("checked"), now) >= 0.45
        return now.weekday() != 6 and hours_since(st.get("checked"), now) >= 2.8
    if name == "vp":
        if now.weekday() != 6 and hours_since(st.get("checked"), now) >= 2.8:
            return True
        # أول تحديث بعد إغلاق جلسة GC (17:00 نيويورك): POC/VAH/VAL للجلسة المنتهية تصل إلى السطر فورًا
        done = _last_closed_session(now)
        last = latest_of("vp", prev)
        closed_at = dt.datetime.combine(dt.date.fromisoformat(done), dt.time(17, 0), NEW_YORK)
        checked = st.get("checked")
        return (not last or last < done) and (not checked or dt.datetime.fromisoformat(checked) < closed_at)
    if name in ("deliveries", "comex", "etf", "etf2", "physical", "macro", "oi_daily"):
        return now.weekday() != 6 and hours_since(st.get("checked"), now) >= 2.8      # تقارير يومية: كل 3 ساعات
    if name == "calendar":
        return hours_since(st.get("checked"), now) >= 5.5
    if name == "safe":
        # رقم الشهر السابق يصدر نحو 7 من الشهر: كل 3 ساعات حتى يصل، ثم مرة يوميًا
        have = latest_of("safe", prev) or ""
        prev_month = (now.date().replace(day=1) - dt.timedelta(days=1)).strftime("%Y-%m-01")
        return hours_since(st.get("checked"), now) >= (23.5 if have >= prev_month else 2.8)
    if name in ("imf", "f13", "f13_early", "wgc"):
        return hours_since(st.get("checked"), now) >= 11.5                          # شهرية وربعية: مرتين يوميًا
    return True


# ---------------------------------------------------------------- سجل التقديرات وساعة المصادر (المرحلة 1 من «الرصد المبكر»)
EST_LEDGER = os.path.join("data", "estimates_ledger.jsonl")
AI_LAB_ARCHIVE = os.path.join("data", "ai_lab_archive.jsonl")
AI_INPUTS = os.path.join("data", "ai_inputs")


def read_jsonl(path):
    out = []
    try:
        with open(path, encoding="utf-8") as f:
            for i, x in enumerate(f, 1):
                if x.strip():
                    try:
                        out.append(json.loads(x))
                    except ValueError:                      # سطر تالف لا يوقف السجل: يُتخطى مع تحذير
                        log(f"{os.path.basename(path)}: line {i} is not valid JSON, skipped")
    except OSError:
        pass
    return out


def append_jsonl(path, rows):
    """إضافة فقط: لا يُعاد كتابة سطر سابق أبدًا."""
    if not rows:
        return
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "a", encoding="utf-8") as f:
        for r in rows:
            f.write(json.dumps(r, ensure_ascii=False, separators=(",", ":")) + "\n")


def ledger_forecasts(est, now):
    """أسطر التقدير من الحزمة الظاهرة. المعرّف = السلسلة | تاريخ الهدف | وقت الإصدار. تقدير COT يُسجَّل من جلسات مكتملة فقط:
    سعر اليوم الجاري يتغير كل تحديث، وتسجيله يملأ السجل بأسطر لا تُقارن."""
    n, out = (est or {}).get("nowcasts") or {}, []

    def row(series, e, target, through, value, err, horizon, **more):
        if value is None or not target:
            return
        out.append({"type": "forecast", "id": f"{series}|{target}|{now}", "series": series, "target": target, "issued_utc": now,
                    "inputs_through": through, "value": value, "error_1sd": err, "baseline": (e.get("official") or {}).get("value"),
                    "horizon": horizon, "status": e.get("status"), "reason": e.get("reason"),
                    "code": os.environ.get("GITHUB_SHA", "")[:7] or None, **more})
    e = n.get("real_yield") or {}
    x = e.get("estimate") or {}
    row("real_yield", e, x.get("as_of"), x.get("as_of"), x.get("value"),
        round(x["error_1sd_bp"] / 100, 4) if x.get("error_1sd_bp") is not None else None, f"{x.get('sessions_ahead')}s")
    e = n.get("cot_managed_money") or {}
    x = e.get("estimate") or {}
    if x.get("data_through") and _session_done(x["data_through"], dt.datetime.fromisoformat(now)):
        row("cot_managed_money", e, x.get("as_of"), x.get("data_through"), x.get("value"), x.get("error_1sd"),
            f"{x.get('horizon_days')}d", complete=bool(x.get("covers_full_week")))
    e = n.get("wgc_global_etf_flows") or {}
    for x in e.get("estimates") or []:
        row("wgc_global_etf_flows", e, x.get("month"), x.get("data_through"), x.get("value"), x.get("error_1sd"), "1m",
            complete=bool(x.get("month_complete")))
    return out


def ledger_actual(series, target, data):
    """الرقم الرسمي لتاريخ هدف، أو None إن لم يصدر."""
    if series == "real_yield":
        return dict((data.get("macro") or {}).get("real10") or []).get(target)
    if series == "cot_managed_money":
        return next((r[1] - r[2] for r in (data.get("cot_disagg") or {}).get("mm") or [] if r[0] == target), None)
    if series == "wgc_global_etf_flows":
        return next((x.get("global_flow_usd_bn") for x in data.get("wgc_etf") or [] if x.get("data_month") == target), None)
    return None


def update_ledger(data, now):
    """يضيف تقديرات اليوم، ويحاسب كل هدف صدر رقمه الرسمي: يُقيَّم آخر تقدير سُجّل قبل وصول الرسمي، مرة واحدة، بأول قيمة
    رسمية. مراجعة لاحقة للرقم الرسمي سطر جديد (revision) لا يمحو التقييم. ولا يُسجَّل تقدير لهدف صدر رقمه."""
    rows = read_jsonl(EST_LEDGER)
    fc = [r for r in rows if r.get("type") == "forecast"]
    last = {(r["series"], r["target"]): (r.get("inputs_through"), r.get("value")) for r in fc}     # آخر سطر لكل هدف
    # سطر جديد حين تتغير المدخلات أو القيمة (مثلًا يصل OI اليومي بعد الإغلاق)، فآخر سطر هو فعلًا آخر تقدير قبل الرسمي
    new = [f for f in ledger_forecasts(data.get("estimates"), now)
           if last.get((f["series"], f["target"])) != (f["inputs_through"], f["value"])
           and ledger_actual(f["series"], f["target"], data) is None]
    seen = {}                                               # (السلسلة، الهدف) -> آخر قيمة رسمية مسجلة
    for r in rows:
        if r.get("type") in ("eval", "revision"):
            seen[(r["series"], r["target"])] = r["actual"]
    rnd = lambda v: None if v is None else round(v, 4)
    for key in sorted({(f["series"], f["target"]) for f in fc}):
        actual = ledger_actual(key[0], key[1], data)
        if actual is None:
            continue
        if key not in seen:
            f = [x for x in fc if (x["series"], x["target"]) == key][-1]
            err, base = actual - f["value"], (actual - f["baseline"] if f.get("baseline") is not None else None)
            moved = f["value"] - f["baseline"] if f.get("baseline") is not None else None
            new.append({"type": "eval", "id": f["id"], "series": key[0], "target": key[1], "evaluated_utc": now, "actual": actual,
                        "error": rnd(err), "abs_error": rnd(abs(err)), "baseline_error": rnd(base),
                        "direction_ok": None if not base or not moved else (moved > 0) == (base > 0),
                        "surprise": round(err / f["error_1sd"], 2) if f.get("error_1sd") else None,
                        "horizon": f.get("horizon"), "complete": f.get("complete"), "status": f.get("status")})
        elif seen[key] != actual:
            new.append({"type": "revision", "series": key[0], "target": key[1], "seen_utc": now, "actual": actual, "previous": seen[key]})
        seen[key] = actual
    append_jsonl(EST_LEDGER, new)
    return rows + new


def estimate_record(rows):
    """ملخص السجل الحي لكل سلسلة وأفق: عدد التقييمات، ومتوسط الخطأ مقابل «لا تغيير»، وإصابة الاتجاه، وآخر 8 تقييمات."""
    out = {}
    for r in rows:
        if r.get("type") != "eval":
            continue
        s = out.setdefault(r["series"], {}).setdefault(r.get("horizon") or "-", {"n": 0, "abs": 0.0, "base": 0.0, "nb": 0, "hits": 0, "nd": 0, "last": []})
        s["n"] += 1
        s["abs"] += r["abs_error"]
        if r.get("baseline_error") is not None:
            s["base"] += abs(r["baseline_error"])
            s["nb"] += 1
        if r.get("direction_ok") is not None:
            s["nd"] += 1
            s["hits"] += bool(r["direction_ok"])
        s["last"] = (s["last"] + [{k: r.get(k) for k in ("target", "actual", "error", "baseline_error", "surprise", "direction_ok")}])[-8:]
    return {k: {h: {"n": s["n"], "mae": round(s["abs"] / s["n"], 4), "mae_no_change": round(s["base"] / s["nb"], 4) if s["nb"] else None,
                    "direction_hits": s["hits"], "direction_n": s["nd"], "last": s["last"]} for h, s in v.items()} for k, v in out.items()}


# الإيقاع، وأقصى عمر معتاد بالأيام (يطابق شارات الحداثة في الصفحة). None: يُحكم بجدول الإصدار (COT) أو بنجاح الجلب وحده
CLOCK = {"price": ("live", 4), "imf": ("monthly", 80), "safe": ("monthly", 45), "cot": ("twice_weekly", None), "cot_legacy": ("twice_weekly", None),
         "cot_usd": ("twice_weekly", None), "deliveries": ("daily", 6), "comex": ("daily", 6), "etf": ("daily", 6), "etf2": ("daily", 6),
         "physical": ("daily", 6), "f13": ("quarterly", 185), "wgc": ("monthly", 45), "macro": ("daily", 5), "gex": ("daily", 4),
         "oi_daily": ("daily", 6), "vp": ("daily", 6)}


def _age_days(latest, now, monthly=False):
    """عمر آخر قراءة بالأيام. الشهر (2026-11، أو 2026-11-01 في مصدر شهري مثل IMF) يُقاس من آخر يوم فيه."""
    if not latest:
        return None
    s = str(latest)
    try:
        if len(s) == 7 or monthly:
            y, m = int(s[:4]), int(s[5:7])
            d = dt.date(y + (m == 12), m % 12 + 1, 1) - dt.timedelta(days=1)
        else:
            d = dt.date.fromisoformat(s[:10])
    except ValueError:
        return None
    return (now.date() - d).days


def source_clock(data, sources, now):
    """ساعة المصادر: لكل مصدر آخر فترة وعمرها، وأول رصد، وحالته وسببها (آخر محاولة وآخر نجاح في status.json).
    ok في موعده؛ overdue المصدر لم يحدّث (الجلب ناجح والقراءة أقدم من المعتاد، أو فات إصدار في جدول CFTC)؛
    failing الجلب يفشل؛ bad وصلت بيانات رفضها الفحص. within_horizon: القراءة داخل أفق التوقع (14 يومًا)."""
    sched, out = data.get("cot_schedule") or {}, {}
    for name, st in (sources or {}).items():
        cad, max_age = CLOCK.get(name, (None, None))
        latest = latest_of(name, data) or st.get("latest")
        if name == "price":                                 # آخر يوم له سعر في prices.json
            latest = ((load(PRICES_OUT, {}).get("daily") or [[None]])[-1] or [None])[0]
        age = _age_days(latest, now, cad == "monthly")
        if st.get("ok") is False:
            state, why = ("bad", "data_check") if str(st.get("error") or "").startswith("data check") else ("failing", "fetch")
        elif (sched.get(name) or {}).get("missed"):
            state, why = "overdue", "release_missed"
        elif max_age is not None and age is not None and age > max_age:
            state, why = "overdue", "older_than_usual"
        else:
            state, why = "ok", None
        # آخر محاولة وآخر نجاح في status.json (يتغيران كل دورة): لا يُكرَّران هنا كي لا يُكتب data.json بلا تغيّر في البيانات
        row = {"cadence": cad, "latest": latest, "age_days": age, "max_age_days": max_age, "first_seen": st.get("new"),
               "state": state, "why": why,
               "within_horizon": age is not None and age <= OUTLOOK_DAYS}
        if cad == "twice_weekly" and sched.get("next"):
            row["next_expected"] = sched["next"].get("utc")
        out[name] = row
    return out


def update_estimates(data, prev, state, now, new_report=False):
    """الحزمة الظاهرة (الدليل 2.1 البند 9): كل 3 ساعات، وفور وصول تقرير رسمي جديد (new_report) كي لا يُعرض تقدير لرقم صدر، ومعزولة: فشلها يُبقي السابق ولا يمس بقية الأقسام.
    تُعيد حالة المصدر لـ status.json (فشل أكثر من 24 ساعة مخالفة في المادة 27 مكرر كأي مصدر)."""
    st = state.setdefault("estimates", {})
    full = os.environ.get("FULL_REFRESH", "").strip().lower() in ("1", "true", "yes")
    if full or new_report or hours_since(st.get("checked"), dt.datetime.fromisoformat(now)) >= 2.8:
        st["checked"] = now
        try:
            ep = estimates_pack(data)
            if not ep:
                raise RuntimeError("no estimate could be computed")
            data["estimates"] = {"asof": now, **ep}
            st.update(ok=True, last_ok=now, error=None)
        except Exception as e:
            log("estimates FAILED:", _err(e))
            st.update(ok=False, error=(str(e) or repr(e))[:300])
            if "estimates" in prev:
                data["estimates"] = prev["estimates"]
    elif "estimates" in prev:
        data["estimates"] = prev["estimates"]
    return {**st}

def main():
    prev = load(OUT, {})
    state = load(STATE, {})
    releases = load(RELEASES, {})
    now = dt.datetime.now(dt.timezone.utc).replace(microsecond=0).isoformat()
    data = {k: v for k, v in prev.items() if k not in ("generated_utc", "sources")}
    status = {"checked_utc": now, "sources": {}}
    new_major = {}
    new_official = False                                    # رقم رسمي جديد له تقدير مبكر: يُعاد حساب التقديرات فورًا
    for name, (fn, keys) in SECTIONS.items():
        st = state.setdefault(name, {})
        if not is_due(name, st, prev):
            status["sources"][name] = {**st, "ok": st.get("ok", True), "skipped": True}
            continue
        before = latest_of(name, prev)
        st["checked"] = now
        try:
            data.update(fn() or {})
            if name == "comex":
                data["comex"] = load(COMEX_HIST, {"registered": [], "eligible": [], "total": []})
            if name == "deliveries":
                dh = load(DELIV_HIST, {"daily": {}, "mtd": {}})
                data["deliveries"] = {"daily": {d: dh["daily"][d] for d in sorted(dh["daily"])[-120:]}, "mtd": dh.get("mtd", {})}
            problems = check_data(name, data)
            if problems:
                raise RuntimeError("data check: " + "; ".join(problems)[:260])
            st.update(ok=True, last_ok=now, error=None)
            after = latest_of(name, data)
            if after and after != before:
                # لحظة جاهزية التقرير بعد الجلب والفحص، لا لحظة بدء التشغيل: ما وصل بعد وقت القطع لا يُنسب إلى ما قبله
                seen = dt.datetime.now(dt.timezone.utc).replace(microsecond=0).isoformat()
                st["new"] = seen
                new_official |= name in ("cot", "macro", "wgc")
                st["latest"] = after
                log(f"{name}: NEW report {after} (previous {before})")
                if name == "cot":                                   # تاريخ إصدار كل تاريخ مراكز جديد وأساسه (الجدول أو خارجه)
                    cot_label_new(data, before, dt.datetime.fromisoformat(now))
                if before is not None:                              # أول تشغيل لا يعرف لحظة النشر الحقيقية
                    releases.setdefault(name, {})[after] = seen     # اللحظة التي رُصد فيها التقرير الجديد
                    if name in MAJOR:
                        new_major[name] = after
        except Exception as e:
            log(name, "FAILED:", _err(e))
            st.update(ok=False, error=(str(e) or repr(e))[:300])
            for key in keys + CHECK_KEYS.get(name, ()):
                if key in prev:
                    data[key] = prev[key]
        status["sources"][name] = {**st}
    for k in releases:
        releases[k] = dict(sorted(releases[k].items())[-80:])
    data["releases"] = releases
    try:                                   # جدول CFTC: تاريخ المراكز منفصل عن تاريخ الإصدار، والموعد القادم (كل تحديث)
        data["cot_schedule"] = cot_schedule_info(data, dt.datetime.fromisoformat(now))
        # اليوم بتوقيت نيويورك: أبعد المناطق الثلاث غربًا، فلا تسقط عطلة ما زالت «اليوم» في سوق منها
        data["market_holidays"] = upcoming_holidays(dt.datetime.fromisoformat(now).astimezone(NEW_YORK).date())
        nxt = (data["cot_schedule"].get("next") or {}).get("release")
        if not nxt or nxt >= (dt.date.fromisoformat(COT_RELEASES[-1]) - dt.timedelta(days=60)).isoformat():
            log(f"COT schedule: the listed releases end {COT_RELEASES[-1]}; copy the new ones from {COT_SCHEDULE_URL}")
    except Exception as e:
        log("COT schedule FAILED:", _err(e))
    status["sources"]["estimates"] = update_estimates(data, prev, state, now, new_official)
    live = None
    try:
        lvp = (load(PRICES_OUT, {}).get("last") or {}).get("price")
        live = gex_live(data.get("gex"), lvp)
        if live:
            # نسخة جديدة: data نسخة سطحية من prev. وقت السوق يُعاد من حقول Cboe المحفوظة كل تحديث (اللقطات القديمة أيضًا)
            data["gex"] = {**data["gex"], "live": live, "market": gex_market(data["gex"])}
            log(f"GEX live ok; snapshot market {data['gex'].get('market')}")
    except Exception as e:
        log("GEX live FAILED:", _err(e))
    if data.get("gex") and not live:
        data["gex"] = {k:v for k,v in data["gex"].items() if k != "live"}
    if data.get("gex"):
        stale = gex_stale(data["gex"])
        data["gex"] = {k: v for k, v in data["gex"].items() if k != "stale"}
        if stale:
            data["gex"]["stale"] = stale
            log(f"GEX STALE: last snapshot from session {stale['session']} ({stale['weekdays']} weekdays missed); shown as stopped")
    try:
        fj = fj_read()
        if fj is None:
            try:
                mw = macro_wire()
                data["_wire"] = fj_pack(mw, [], via_macro=True)  # للتقرير فقط؛ يُحذف قبل الحفظ
                log(f"wire: no listener here; {len(mw['news'])} headlines from the macro platform (updated {mw['last_recv']})")
            except Exception as e:
                log("wire: no listener here, and the macro platform feed failed:", _err(e))
            publish_news()                                      # أخبار الصحف والقنوات (RSS) مع كل تحديث كامل
        else:
            filled, unmatched = fj_calendar_apply(data, fj)
            data["_wire"] = fj_pack(fj, unmatched)              # للتقرير فقط؛ يُحذف قبل الحفظ
            publish_news(fj)
            log(f"wire: {fj['lines']} messages, {len(fj['news'])} headlines, {len(fj['cal'])} calendar items, "
                f"{filled} actual(s) filled, {len(unmatched)} US release(s) not in the calendar; last {fj['last_recv']}")
    except Exception as e:
        log("wire FAILED:", _err(e))
    try:
        pos = positioning(data)
        if pos:
            prev_note = (prev.get("positioning") or {}).get("ai_note")
            try:
                note = positioning_note(pos, prev_note)
            except Exception as e:
                log("positioning note FAILED:", _err(e))
                note = prev_note
            if note:
                pos["ai_note"] = note
            data["positioning"] = pos
    except Exception as e:
        log("positioning FAILED:", _err(e))
    try:
        cb = data.get("central_banks") or {}
        if cb.get("as_of") and data.get("countries"):
            cb["coverage"] = cb_coverage(data["countries"], cb["as_of"])
    except Exception as e:
        log("central bank coverage FAILED:", _err(e))
    data.pop("residual_strength", None)                     # مثل ما يليه: لا تبقى قراءة قديمة إن تعذّر الحساب
    try:
        mac = data.get("macro") or {}
        rs = residual_strength(dict(load(PRICES_OUT, {}).get("daily") or []), dict(mac.get("real10") or []), dict(mac.get("dxy") or []))
        if rs:
            data["residual_strength"] = rs
    except Exception as e:
        log("residual strength FAILED:", _err(e))
    data.pop("delivery_pressure", None)                     # لا تبقى قراءة قديمة من الملف السابق إن تعذّر الحساب
    try:
        dp = delivery_pressure(load(OI_MONTHS, {}), data.get("comex") or {}, dt.datetime.fromisoformat(now).date())
        if dp:
            data["delivery_pressure"] = dp
    except Exception as e:
        log("delivery pressure FAILED:", _err(e))
    try:
        data["direction_filter"] = direction_filter(data)
        stable_zone_ids(data["direction_filter"], state)
        log(f"zones: {len(data['direction_filter'].get('zones') or [])}")
    except Exception as e:
        log("direction filter FAILED:", _err(e))
    gamma_enabled = os.environ.get("GLD_ENGINE") == "on"
    if gamma_enabled:
        data["gamma_lab"] = {"forecast_use": False, "reasons":["outside_session"],
                             "history":(prev.get("gamma_lab") or {}).get("history", [])}
    pending = state.get("ai_pending") or {}
    new_major = {**pending, **new_major}
    disc = state.setdefault("ai_discovery", {})
    if "left" in disc:                                # الصيغة القديمة (عدد ثابت من التقارير)
        disc["reports"] = 4 - disc.pop("left")
        disc.pop("last", None)
    now_d = dt.datetime.now(dt.timezone.utc)
    today_s = now_d.date().isoformat()
    if not disc.get("done") and today_s > DISCOVERY_END:
        disc["done"] = today_s
        log("AI discovery: ended (deadline reached without a new COT report)")
    active = not disc.get("done")
    last_ai = ((prev.get("ai") or {}).get("latest") or {}).get("date")
    forced = os.environ.get("AI_FORCE", "").strip().lower() in ("1", "true", "yes")
    if active and not new_major and (forced or (now_d.weekday() < 4 and now_d.hour >= DISCOVERY_HOUR_UTC
                                                and last_ai != today_s)):
        new_major = {"discovery": today_s}
    elif active and new_major:
        new_major = {**new_major, "discovery": now_d.date().isoformat()}   # كل تقرير في المرحلة يبحث بحرية ويُسجَّل
    vn = now_d.astimezone(VIENNA)
    last_utc = ((prev.get("ai") or {}).get("latest") or {}).get("generated_utc")
    last_vn = dt.datetime.fromisoformat(last_utc).astimezone(VIENNA).date() if last_utc else None
    ny = now_d.astimezone(NEW_YORK)
    last_ny = dt.datetime.fromisoformat(last_utc).astimezone(NEW_YORK).date() if last_utc else None
    holiday = ny.date().isoformat() in REPORT_HOLIDAYS
    if ny.year > int(max(REPORT_HOLIDAYS)[:4]):
        log("AI report: REPORT_HOLIDAYS ends", max(REPORT_HOLIDAYS), "- extend it with this year's holidays")
    # 8 ديسمبر (قرار Abdu): التقرير المجدول مستقل عن اليدوي. يُعدّ «تم اليوم» بتاريخ آخر تقرير مجدول وحده (ai_daily_ny)،
    # فتقرير يدوي قبل 9:00 نيويورك لا يلغي تقرير اليوم المجدول. الحالة القديمة بلا هذا المفتاح تبدأ من تاريخ آخر تقرير منشور.
    if "ai_daily_ny" not in state:
        state["ai_daily_ny"] = last_ny.isoformat() if last_ny else None
    due_daily = (ny.weekday() < 5 and not holiday and (ny.hour, ny.minute) >= DAILY_REPORT_NY
                 and state.get("ai_daily_ny") != ny.date().isoformat())
    if due_daily and not active:
        new_major = {**new_major, "daily": vn.date().isoformat()}
    # فشل التقرير: يُعاد في التحديث التالي، بسقف AI_RETRY_MAX محاولة إضافية في يوم نيويورك. الحالة تبقى في
    # status.json حتى ينجح تقرير. AI_FORCE يتجاوز مهلة الانتظار ولا يتجاوز السقف.
    fail = state.get("ai_fail") or {}
    ny_day = ny.date().isoformat()
    tries = state.get("ai_tries") or {}
    failed_today = tries.get("failed", 0) if tries.get("day") == ny_day else 0
    mtries = state.get("ai_tries_manual") or {}                 # 8 ديسمبر: فشل الطلب اليدوي يُعدّ وحده، لا من محاولات المجدول
    manual_failed = mtries.get("failed", 0) if mtries.get("day") == ny_day else 0
    # 8 ديسمبر (قرار Abdu): بعد 3 محاولات مجدولة فاشلة يتوقف المجدول كليًا، لا يومه فقط، وتظهر رسالة خطأ في الصفحة،
    # والطلب اليدوي (ai_force) يبقى متاحًا بلا سقف. أول تقرير ناجح، يدوي أو مجدول، يعيد الجدولة.
    stopped = state.get("ai_stopped") or {}
    if stopped and due_daily and not forced:
        due_daily = False
        log(f"AI report: the scheduled report is stopped since {stopped.get('since', '')[:16]} UTC after "
            f"{stopped.get('attempts')} failed attempts; a manual run (ai_force=true) is still available, and a successful report resumes it")
    wait_until = fail.get("retry_after") if fail.get("day") == ny_day else None
    off = os.environ.get("AI_REPORT") != "on"       # مغلق بقرار المالك (AI_MODE=off) أو اختبار جاف، لا عطل
    key = _report_key()
    if not off and fail.get("paused"):              # أُعيد فتح التقرير: عمر الفشل القديم يُقاس من الآن، لا من قبل الإغلاق
        fail["since"] = now_d.isoformat()
        fail.pop("paused")
    try:
        # F33/F34: التقرير مغلق أو بلا مفتاح؛ _AIWait يحفظ المعلّق. الإغلاق يُعلَن «off»، وغياب المفتاح فشل ظاهر
        if off or not key:
            log(f"AI report: off (needs the {_report_key_name()} secret; the repository variable AI_MODE=off or a dry run turns it off)")
            raise _AIWait()
        if not active and not forced and not due_daily:
            if holiday:
                log("AI report: market or bank holiday (REPORT_HOLIDAYS); no daily report today")
            elif new_major:
                log("AI report: held for the next daily report (9:00 New York):", ", ".join(new_major))
            raise _AIWait()
        if failed_today > AI_RETRY_MAX and not forced:
            log(f"AI report: {failed_today} failed scheduled attempts today (New York); no more scheduled requests")
            raise _AIWait()
        if new_major and not forced and wait_until and now_d.isoformat() < wait_until:
            log(f"AI report: last attempt failed; next try after {wait_until}")
            raise _AIWait()
        if gamma_enabled:
            refresh_gamma(data, status)
        ai, wrote = ai_pipeline_report(data, prev, new_major)
        if wrote:
            state.pop("ai_fail", None)
            state.pop("ai_stopped", None)
            if due_daily and not forced:
                state["ai_daily_ny"] = ny_day
        if wrote and active:
            disc["reports"] = disc.get("reports", 0) + 1
            if ("cot" in new_major or "cot_legacy" in new_major) and today_s >= DISCOVERY_COT_FROM:
                disc["done"] = today_s
                log(f"AI discovery: ended after the COT report ({disc['reports']} reports logged)")
            else:
                log(f"AI discovery: {disc['reports']} report(s) logged; continues until the next COT report")
        ai = _no_cost(ai)
        if ai:
            data["ai"] = ai
        state["ai_pending"] = {}
        status["sources"]["ai"] = {"ok": True, "checked": now, "wrote": wrote, "off": not bool(ai)}
    except _AIWait:
        state["ai_pending"] = new_major
        if off:                                                     # (ب): «مغلق بقرار»؛ آخر فشل يبقى معلومةً لا مخالفة
            if fail:
                fail["paused"] = True
            status["sources"]["ai"] = {"ok": True, "state": "off", "checked": now, **({"last_ok": last_utc} if last_utc else {}),
                                       **({"last_fail_at": fail.get("at"), "error": fail.get("error")} if fail else {})}
        elif not key:                                               # مفتوح بلا مفتاح: فشل ظاهر ولو لم يسبقه فشل
            status["sources"]["ai"] = {"ok": False, "state": "no_key", "checked": now,
                                       "error": f"{_report_key_name()} missing while the AI report is on",
                                       **({"last_ok": last_utc} if last_utc else {})}
        elif fail:                                                  # لم يُحاوَل في هذا التشغيل، والفشل السابق قائم: يبقى ظاهرًا
            status["sources"]["ai"] = _ai_fail_status(fail, last_utc)
        if prev.get("ai"):
            data["ai"] = _no_cost(prev["ai"])
    except Exception as e:
        kind, detail = _ai_failure(e)
        if forced:
            manual_failed += 1
            state["ai_tries_manual"] = {"day": ny_day, "failed": manual_failed}
        else:
            failed_today += 1
            state["ai_tries"] = {"day": ny_day, "failed": failed_today}
            if failed_today > AI_RETRY_MAX:
                state["ai_stopped"] = {"since": now_d.isoformat(), "day": ny_day, "attempts": failed_today, "error": detail,
                                       "failed_since": fail.get("since") or fail.get("at") or now_d.isoformat()}
        n_att = manual_failed if forced else failed_today
        retry_at = (now_d + dt.timedelta(minutes=AI_RETRY_MINUTES)
                    if due_daily and not forced and failed_today <= AI_RETRY_MAX else None)
        state["ai_pending"] = new_major
        state["ai_fail"] = {"day": ny_day, "at": now_d.isoformat(), "since": fail.get("since") or fail.get("at") or now_d.isoformat(),
                            "kind": kind, "attempts": n_att, **({"manual": True} if forced else {}),
                            "error": f"{detail}; {'manual request ' if forced else ''}attempt {n_att}/{1 + AI_RETRY_MAX}; "
                                     + (f"retry after {retry_at:%H:%M} UTC" if retry_at else "no more attempts today"),
                            "retry_after": retry_at.isoformat() if retry_at else None}
        log("ai FAILED:", state["ai_fail"]["error"])
        status["sources"]["ai"] = _ai_fail_status(state["ai_fail"], last_utc)
        if prev.get("ai"):
            data["ai"] = _no_cost(prev["ai"])
    stopped = state.get("ai_stopped")
    if stopped and not off:                                         # المجدول متوقف: خطأ ظاهر في الصفحة حتى ينجح تقرير
        status["sources"]["ai"] = {"ok": False, "state": "scheduled_stopped", "checked": now,
                                   "stopped_since": stopped.get("since"), "failed_since": stopped.get("failed_since") or stopped.get("since"),
                                   "attempts": stopped.get("attempts"),
                                   "error": stopped.get("error"), **({"last_ok": last_utc} if last_utc else {})}
    try:
        backfill_event_dates(data.get("ai"), dt.datetime.now(VIENNA).date().isoformat())
    except Exception as e:
        log("event dates FAILED:", _err(e))
    if data.get("direction_filter"):
        try:
            data["direction_filter"]["tv_code"], data["direction_filter"]["focus"] = tv_code(data["direction_filter"], data.get("ai"))
        except Exception as e:
            log("tv code FAILED:", _err(e))
    try:
        track = score_outlooks()
        if track:
            data["outlook_track"] = track
    except Exception as e:
        log("outlook scoring FAILED:", _err(e))
    try:
        save(SCORECARD, scorecard(data))
    except Exception as e:
        log("scorecard FAILED:", _err(e))
    if gamma_enabled and "gamma_lab" not in status["sources"]:
        if is_session(ny.date()) and (7,30) <= (ny.hour,ny.minute) < (16,15):
            refresh_gamma(data, status)
        elif prev.get("gamma_lab",{}).get("groups"):
            data["gamma_lab"] = {**prev["gamma_lab"], "archived":True}
    exp_model = os.environ.get("EXPERIMENT_MODEL", "").strip()
    if exp_model and os.environ.get("AI_REPORT") != "on":
        log("experiment skipped: the AI report is off")
    elif exp_model:
        try:
            haiku_experiment(data, exp_model)
        except Exception as e:
            log("experiment FAILED:", _err(e))
    try:                                        # المرحلة 1: سجل التقديرات والمحاسبة، ثم ساعة المصادر. فشلهما لا يمس غيرهما
        data["estimate_record"] = estimate_record(update_ledger(data, now))
    except Exception as e:
        log("estimates ledger FAILED:", _err(e))
        if "estimate_record" in prev:
            data["estimate_record"] = prev["estimate_record"]
    try:
        data["source_clock"] = source_clock(data, status["sources"], dt.datetime.fromisoformat(now))
    except Exception as e:
        log("source clock FAILED:", _err(e))
    data.pop("_wire", None)                     # نص العناوين لا يُرفع إلى المستودع العام
    # data.json لا يُكتب إلا إذا تغيّرت البيانات فعلًا، كي لا يتضخم سجل المستودع
    core = lambda x: json.dumps({k: v for k, v in x.items() if k not in ("generated_utc", "sources", "data_utc")},
                                ensure_ascii=False, sort_keys=True)
    if core(data) != core(prev):
        data["data_utc"] = now
        save(OUT, data)
        log("data.json updated")
    else:
        log("data.json unchanged")
    status["data_utc"] = data.get("data_utc") or prev.get("data_utc") or prev.get("generated_utc")
    save(STATUS_OUT, status)
    save(STATE, state)
    save(RELEASES, releases)
    ran = [n for n, x in status["sources"].items() if not x.get("skipped")]
    log(f"done. checked: {ran}; skipped (not due): {[n for n, x in status['sources'].items() if x.get('skipped')]}")


if __name__ == "__main__":
    import sys
    if "--news" in sys.argv[1:]:          # تحديث الأخبار وحدها بين التحديثات الكاملة (run_loop.sh كل 10 دقائق)
        publish_news()
    else:
        main()
