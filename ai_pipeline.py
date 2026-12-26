#!/usr/bin/env python3
"""التقرير الذكي بعد إعادة البناء (الدليل، المرحلة 3.1): الكود ← نموذج الحكم ← بوابة بالكود ← الكاتب ← بوابة نهائية.

- الكود يحسب كل الأرقام: جدول أرقام عامة بمعرّفات، وتدقيق التواريخ والتعارض، وخط الأساس التاريخي لسؤال 14 يومًا.
- نموذج الحكم يعيد JSON فقط بمعرّفات لا بأرقام. احتمالاته تذهب إلى سجل المختبر، ولا تظهر في الصفحة (الدليل 3.2).
- الاحتمالات الرسمية في الصفحة هي خط الأساس الذي يحسبه الكود (القسم 13، القرار 1). وزن الحكم والكاتب فيها صفر.
- الكاتب لا يكتب رقمًا: يضع رموزًا مثل {cot_contracts.managed_money.net} يملؤها الكود. الافتراضي AI_WRITER="template"،
  أي قالب ثابت بالكود بلا طلب مدفوع، وضع انتقالي حتى يقرر عبدو (الدليل 3.3).
- الحزمة المخفية لا تدخل جدول الأرقام، فلا رمز يشير إليها، ولا يصل أي رقم منها إلى النص المنشور.

هذه الوحدة لا تتصل بالشبكة: كل طلب نموذج يُمرَّر إليها دالةً من المستدعي. من 7 ديسمبر (S8) يستدعيها
fetch_gold.ai_pipeline_report بطلب حكم حقيقي، والاختبارات تمرّر ردودًا وهمية. التشغيل المدفوع يحتاج موافقة عبدو كل مرة.
"""
import bisect
import datetime as dt
import hashlib
import json
import os
import re
from urllib.parse import urlparse

HORIZON_DAYS, BAND = 14, 0.02          # تعريف سؤال التوقع نفسه (OUTLOOK_DAYS وOUTLOOK_BAND في fetch_gold.py)، لا يُغيَّر هنا
HIDDEN = ("hidden_correlations", "hidden_nowcasts")
# سياسة ما يصل إلى الحكم، وتدخل البصمة: تُغيَّر مع كل تغيير في أهلية البيانات أو تحويلها كي لا يختلط سجلان
INPUT_POLICY = ("2026-12-26: an estimate reaches the judge only when judge_eligible; none is. "
                "code_audit carries context_sections and depends_on (change this line with DEPENDS_ON or the context rule)")
SHOWN = ("display_only", "judge_eligible")      # حالات التقدير التي تسمح بعرض رقمه (eligibility في fetch_gold.py)
JUDGE_ONLY = ("your_track_record",)    # يراه الحكم، ولا يدخل جدول الصفحة
NOWCAST_SECTIONS = {"cot_contracts": "cot_managed_money", "central_banks": "central_banks",
                    "global_gold_etfs_wgc_latest_month": "wgc_global_etf_flows", "fed_and_inflation": "cpi"}
EARLY_NONE = "لا تقدير مبكر بالأرقام"         # قسم بلا تقدير رقمي في الحزمة (البنوك المركزية والتضخم: بحث فقط)
AI_WRITER = os.environ.get("AI_WRITER", "template")
WRITER_MODEL = "claude-sonnet-5-5"
MAX_TEXT_CHARS = 8000
DATE_KEYS = ("date", "as_of", "asof", "close_date", "data_month", "quarter_end", "to", "last_time_utc")
TEXT_LEAVES = ("title", "vienna")              # نصوص من البيانات تُعرض عبر رموز (عناوين الأحداث قد تحوي أرقامًا)

# أسماء الأقسام في الصفحة: نص بالكود، بلا أرقام ولا كلمات أعداد، لأن البوابة النهائية تفحص النص كله
LABELS = {
    "central_banks": "مشتريات البنوك المركزية", "country_moves_latest_month": "تغيّر احتياطيات الدول",
    "cot_contracts": "مراكز COT", "comex_vaults": "مخزون COMEX", "comex_deliveries_last_day": "تسليمات COMEX",
    "gold_etfs": "صناديق ETF الأمريكية", "comex_minus_london_usd_oz": "فرق COMEX ولندن",
    "shanghai_premium_usd_oz": "علاوة شنغهاي", "gold_price_usd_oz": "سعر الذهب",
    "global_gold_etfs_wgc_latest_month": "صناديق ETF العالمية (WGC)", "us_10y_real_yield_tips_pct": "العائد الحقيقي (TIPS)",
    "us_10y_nominal_yield_pct": "العائد الاسمي الأمريكي", "us_10y_breakeven_inflation_pct": "تضخم التعادل",
    "dollar_index_dxy": "مؤشر الدولار DXY", "vix": "مؤشر VIX", "nasdaq100_futures_nq": "عقود ناسداك",
    "fed_and_inflation": "الفيدرالي والتضخم", "futures_positioning": "مراكز العقود الآجلة (OI)",
    "gold_trend_and_base_rates": "اتجاه الذهب", "economic_calendar": "التقويم الاقتصادي",
    "statistical_direction_filter": "الفلتر الإحصائي", "volume_profile": "ملف الحجم",
    "forced_selling_monitor": "مراقب البيع القسري", "gld_options_gamma": "GEX (خيارات GLD)",
    "institutions_13f_latest_quarter": "إفصاحات المؤسسات الفصلية",
}
# الأقسام التي يُدقَّق عمرها، وغيابها يُذكر صراحة (القاعدة 14 في fable.md، منقولة إلى الكود)
AUDIT_SECTIONS = ("gold_price_usd_oz", "cot_contracts", "futures_positioning", "gold_etfs", "global_gold_etfs_wgc_latest_month",
                  "central_banks", "us_10y_real_yield_tips_pct", "us_10y_nominal_yield_pct", "dollar_index_dxy",
                  "fed_and_inflation", "comex_vaults", "gld_options_gamma", "institutions_13f_latest_quarter",
                  "statistical_direction_filter")

# المرحلة 6 من «الرصد المبكر»: المدخل الأصلي الذي يعتمد عليه كل قسم يصل التقرير. قسمان يشتركان في مدخل دليل واحد لا تأكيدان
# (تضخم التعادل = العائد الاسمي ناقص الحقيقي؛ تدفقات WGC مجموع حيازات الصناديق نفسها؛ قراءة OI الأسبوعية من تقرير COT).
# قسم غير مذكور هنا يُعدّ مدخل نفسه، واختبار يفشل إن أضاف fetch_gold.ai_digest قسمًا بلا سطر.
DEPENDS_ON = {
    "central_banks": ("official_reserves",), "country_moves_latest_month": ("official_reserves",),
    "cot_contracts": ("cftc_cot",), "futures_positioning": ("cftc_cot", "cme_open_interest"),
    "comex_vaults": ("cme_warehouse_stocks",),
    "comex_deliveries_last_day": ("cme_delivery_notices",), "comex_deliveries_month_to_date": ("cme_delivery_notices",),
    "gold_etfs": ("gold_etf_holdings",), "global_gold_etfs_wgc_latest_month": ("gold_etf_holdings",),
    "institutions_13f_latest_quarter": ("sec_13f",),
    "gold_price_usd_oz": ("gold_price",), "gold_trend_and_base_rates": ("gold_price",), "volume_profile": ("gold_price",),
    "statistical_direction_filter": ("gold_price", "gld_options"), "gld_options_gamma": ("gld_options",),
    "comex_minus_london_usd_oz": ("gold_price", "london_spot"), "shanghai_premium_usd_oz": ("shanghai_price", "london_spot"),
    "us_10y_real_yield_tips_pct": ("tips_real_yield",), "us_10y_nominal_yield_pct": ("nominal_yield",),
    "us_10y_breakeven_inflation_pct": ("tips_real_yield", "nominal_yield"),
    "dollar_index_dxy": ("dollar_index",), "vix": ("vix",), "nasdaq100_futures_nq": ("nasdaq_futures",),
    "forced_selling_monitor": ("gold_price", "nasdaq_futures", "vix", "tips_real_yield"),
    "fed_and_inflation": ("fed_and_cpi",), "economic_calendar": ("economic_calendar",),
    "weekly_expert_brief": ("expert_brief",), "live_wire": ("news_wire",),
    "hidden_correlations": ("gold_price", "tips_real_yield", "dollar_index"), "hidden_nowcasts": ("platform_estimates",),
    "your_track_record": ("ai_lab_log",),
}
_deps = lambda sec: set(DEPENDS_ON.get(sec, (sec,)))


def context_sections(audit):
    """الأقسام التي هي «سياق لا محرّك»: ما دقّق الكود عمره فوجده أقدم من الأفق، وكل قسم كل مداخله مداخل أقسام قديمة
    وليس أيٌّ منها مدخل قسم دُقّق فلم يكن قديمًا (تغيّر احتياطيات الدول من بيانات البنوك المركزية نفسها)."""
    rows = audit.get("rows") or []
    old = {r["section"] for r in rows if r["status"] == "older_than_horizon"}
    stale = set().union(*map(_deps, old)) - set().union(*(_deps(r["section"]) for r in rows if r["section"] not in old))
    return old | {s for s in DEPENDS_ON if _deps(s) <= stale}


def shared_inputs(drivers):
    """لكل محرّك: رقم أول محرّك أعلى منه باتجاه (up أو down) يشاركه مدخلًا أصليًا، أو None. محرّك بلا اتجاه ليس تأكيدًا
    فلا يُحسب ولا يُقارَن به. مداخل المحرّك مداخل قسمه ومداخل أقسام أدلته من الجدول (الأخبار ليست قسمًا). أي مدخل مشترك
    يكفي: العدّ متحفظ ويتبع ترتيب المحرّكات (عائد حقيقي ثم تعادل ثم اسمي = مستقل واحد؛ حقيقي ثم اسمي ثم تعادل = اثنان)؛
    قد يعدّ دليلين مستقلّين جزئيًا دليلًا واحدًا، ولا يعدّ دليلًا مرتين."""
    out, seen = [], []
    for i, d in enumerate(drivers):
        own = [d.get("section")] + [p for p in (re.split(r"[.\[]", str(e))[0] for e in d.get("evidence_ids") or []) if p != "news"]
        deps = set().union(*map(_deps, own)) if d.get("direction") in ("up", "down") else set()
        out.append(next((j for j, s in seen if s & deps), None))
        if deps:
            seen.append((i, deps))
    return out


JUDGE_SYSTEM = """You are the judging stage of the daily gold report on the "Gold Flows" dashboard. Return JSON only, matching the
given schema. Write no narrative: a separate stage writes the page text.
Inputs: the platform data table (every number has an id), the code's data audit (age of each input, source conflicts,
missing or stale inputs), the economic calendar, the code's historical base rate for the 14-day question, the direction
filter, and the hidden sections.
Rules:
- The owner's standing instructions follow this text and apply in full to your analysis; where they refer to the
  report text, apply them to the matching JSON fields (data_audit, drivers).
- {search_rule} Record each item with its date,
  source URL, source grade (1 = official or primary source, 2 = major wire or established outlet, 3 = other) and the fact
  in one sentence.
- Refer to platform numbers only by their id from the data table. Write free-text fields in Arabic (Modern Standard).
  Free-text fields other than news facts contain no digits and no number words in any language (not even واحد,
  واحدة, اثنان, ثلاثة, نصف, ربع, one, half); write "a single session" as "جلسة منفردة", not "جلسة واحدة".
- data_audit: add what you find beyond the code's audit (an input you doubt, and why), each tied to an id.
- drivers: rank the drivers by the weight you give them for the next 14 calendar days. Name each by its section key from
  the data table, tie it to the ids of its evidence (a table id, or news[i] for your i-th news item), and mark whether it
  rests on an official number or an early estimate. An evidence id is a full id copied exactly from the data table, a
  section key followed by its field (us_10y_real_yield_tips_pct.value, central_banks.change_1m_t) or by a group inside it
  (fed_and_inflation.cpi, futures_positioning.oi_1w); a bare section key
  such as us_10y_real_yield_tips_pct is not an id and fails the check. A grade-3 news item may not be the top driver's only evidence.
  Give each driver its direction for gold over those 14 days: up, down or unclear. A section listed in
  code_audit.context_sections is older than the horizon: it is context, so a driver that names it, or cites any id from
  it, has direction unclear; up or down there fails the check. code_audit.depends_on names the underlying input of each
  section: sections that share an input are one piece of evidence, not separate confirmations, and the code counts them once.
- probabilities: your reading of up / flat / down for the close 14 calendar days after today's close (flat = within
  ±2%). Integers that sum to exactly 100. In one sentence, say why they differ from the base rate, or that they equal it.
- flip: in words, the condition that would change your reading.
- No technical chart patterns.
- Hidden sections: you may use them to inform your reading. Never put any number from them in any field, and never
  name them."""

# تعليمات الكاتب إن قرر عبدو كاتبًا من نموذج (AI_WRITER="model"). لا تُستعمل في هذا الفرع، وتُعرض حرفيًا على المحاسب قبل 3.3.
WRITER_SYSTEM = """You write the Arabic (Modern Standard) text of the daily gold report on the "Gold Flows" dashboard.
You receive the checked output of the judging stage and the table of public platform numbers with their ids.
Rules:
- Write no digit and no number word. Where a number belongs, write its token exactly as given: {id} for a value,
  {date:id} for the date of a value. The code fills every token.
- Do not change, add or reorder any driver, probability, source or audit note. Space follows the judge's ranking:
  the top driver gets the most words; a driver ranked low gets one line.
- Every lagging input is shown with its last official value, its date and its age, as tokens.
- The official probabilities are the code's base rate. Do not present the judge's reading as the forecast.
- No technical chart patterns, no price levels or zones, no advice to buy or sell.
Return JSON only, matching the given schema."""

JUDGE_SCHEMA = {
    "type": "object", "additionalProperties": False,
    "required": ["data_audit", "news", "drivers", "probabilities", "prob_reason", "flip"],
    "properties": {
        "data_audit": {"type": "array", "items": {
            "type": "object", "additionalProperties": False, "required": ["id", "note"],
            "properties": {"id": {"type": "string"}, "note": {"type": "string"}}}},
        "news": {"type": "array", "items": {
            "type": "object", "additionalProperties": False, "required": ["date", "url", "grade", "fact"],
            "properties": {"date": {"type": "string", "format": "date"}, "url": {"type": "string", "format": "uri"},
                           "grade": {"type": "integer", "enum": [1, 2, 3]}, "fact": {"type": "string"}}}},
        "drivers": {"type": "array", "items": {
            "type": "object", "additionalProperties": False, "required": ["section", "evidence_ids", "basis", "direction", "why"],
            "properties": {"section": {"type": "string"}, "evidence_ids": {"type": "array", "items": {"type": "string"}},
                           "basis": {"type": "string", "enum": ["official", "estimate"]},
                           "direction": {"type": "string", "enum": ["up", "down", "unclear"]}, "why": {"type": "string"}}}},
        # المخطط لا يدعم minimum/maximum: المجموع والنطاق تفحصهما gate_judge
        "probabilities": {"type": "object", "additionalProperties": False, "required": ["up", "flat", "down"],
                          "properties": {"up": {"type": "integer"}, "flat": {"type": "integer"}, "down": {"type": "integer"}}},
        "prob_reason": {"type": "string"},
        "flip": {"type": "string"},
    },
}

WRITER_SCHEMA = {
    "type": "object", "additionalProperties": False, "required": ["summary", "drivers"],
    "properties": {"summary": {"type": "string"}, "drivers": {"type": "array", "items": {"type": "string"}}},
}


def pipeline_fingerprint(model, owner_prompt="", writer=AI_WRITER):
    """بصمة الإعداد كله (القسم 7: أي تعديل بعد التفعيل يعيد العدّاد): تعليمات الحكم ومخططه، ونموذج الحكم، ووضع الكاتب
    وتعليماته ونموذجه، ونص fable.md كما يُرسل، وسياسة البيانات المرسلة (لا قيمها: لقطة كل يوم لا تبدأ سجلًا جديدًا). تُكتب في سجل المختبر مع كل تقرير، فيُتحقق من التجميد."""
    parts = [INPUT_POLICY, JUDGE_SYSTEM, json.dumps(JUDGE_SCHEMA, sort_keys=True), model, writer,
             WRITER_SYSTEM if writer == "model" else "", WRITER_MODEL if writer == "model" else "", owner_prompt]
    return hashlib.sha256("\n--\n".join(parts).encode("utf-8")).hexdigest()[:10]


# ---------------------------------------------------------------- الكود: جدول الأرقام، وتدقيق البيانات، وخط الأساس

_ISO = re.compile(r"^\d{4}-\d{2}(-\d{2})?")
_NUMSTR = re.compile(r"^[-+]?\d[\d,]*(\.\d+)?[%KMBkmb]?$")


def _leaves(o, path, date):
    if isinstance(o, dict):
        date = next((str(o[k]) for k in DATE_KEYS if isinstance(o.get(k), str) and o.get(k)), date)
        for k, v in o.items():
            yield from _leaves(v, f"{path}.{k}", date)
    elif isinstance(o, list):
        if len(o) == 2 and isinstance(o[0], str) and _ISO.match(o[0]):
            date = o[0]                                   # سلسلة [تاريخ، قيمة] كما في fed_and_inflation
        for i, v in enumerate(o):
            yield from _leaves(v, f"{path}[{i}]", date)
    else:
        yield path, o, date


def _nodes(o, path):
    """كل مسار مجموعة (قاموس أو قائمة) تحت القسم، لا القسم نفسه: fed_and_inflation.cpi وfutures_positioning.oi_1w."""
    items = o.items() if isinstance(o, dict) else enumerate(o) if isinstance(o, list) else ()
    for k, v in items:
        p = f"{path}.{k}" if isinstance(o, dict) else f"{path}[{k}]"
        if isinstance(v, (dict, list)):
            yield p
            yield from _nodes(v, p)


def number_table(digest):
    """كل رقم عام في الملخص بمعرّف هو مساره (مثل cot_contracts.managed_money.net) وتاريخه الأقرب.
    الحزمة المخفية وسجل أداء النموذج خارج الجدول."""
    table = {}
    for sec, body in (digest or {}).items():
        if sec in HIDDEN or sec in JUDGE_ONLY:
            continue
        for path, v, date in _leaves(body, sec, None):
            leaf = re.split(r"[.\[]", path)[-1]
            if isinstance(v, bool) or v is None:
                continue
            if isinstance(v, (int, float)):
                table[path] = {"v": v, "date": date, "kind": "num"}
            elif isinstance(v, str) and _NUMSTR.match(v.strip()):
                table[path] = {"v": v.strip(), "date": date, "kind": "num"}
            elif isinstance(v, str) and leaf in TEXT_LEAVES:
                table[path] = {"v": v, "date": date, "kind": "text"}
    return table


def hidden_values(digest):
    """قيم الحزمة المخفية (للاختبار وللفحص): لا تظهر في أي نص منشور."""
    out = set()
    for sec in HIDDEN:
        for _, v, _ in _leaves((digest or {}).get(sec) or {}, sec, None):
            if isinstance(v, (int, float)) and not isinstance(v, bool):
                out.add(v)
    return out


def _as_date(s):
    """تاريخ من صيغ الملخص: يوم، أو وقت ISO، أو شهر (آخر يوم فيه، لأن البيان الشهري يصف الشهر كله)."""
    if not s:
        return None
    s = str(s)
    try:
        if re.match(r"^\d{4}-\d{2}$", s):
            y, m = map(int, s.split("-"))
            return dt.date(y + (m == 12), m % 12 + 1, 1) - dt.timedelta(days=1)
        return dt.date.fromisoformat(s[:10])
    except ValueError:
        return None


def _section_date(body, today):
    """تاريخ القسم: مفتاح التاريخ في أعلاه، وإلا أحدث تاريخ في داخله لا يتجاوز اليوم (تواريخ المستقبل مواعيد لا بيانات)."""
    if not isinstance(body, dict):
        return None
    for k in DATE_KEYS:
        if body.get(k):
            return _as_date(body[k])
    dates = [_as_date(d) for _, _, d in _leaves(body, "", None) if d]
    dates += [_as_date(v) for _, v, _ in _leaves(body, "", None) if isinstance(v, str) and _ISO.match(v)]
    dates = [d for d in dates if d and d <= today]
    return max(dates) if dates else None


def _sign(x):
    return 0 if not x else (1 if x > 0 else -1)


def data_audit(digest, today):
    """عمر كل مدخل رئيسي مقارنة بأفق 14 يومًا، والغائب، والتعارض بين المصادر (القواعد 1 و2 و14 في fable.md، بالكود).
    القاعدة معلنة ثابتة: «ضمن الأفق» إن كان العمر 14 يومًا أو أقل، وإلا «أقدم من الأفق» (سياق لا محرّك قصير الأجل)."""
    rows, missing, conflicts = [], [], []
    for sec in AUDIT_SECTIONS:
        body = (digest or {}).get(sec)
        if not body or (sec == "gld_options_gamma" and body.get("status") == "withheld"):
            missing.append(sec)
            continue
        d = _section_date(body, today)
        age = (today - d).days if d else None
        rows.append({"section": sec, "date": d.isoformat() if d else None, "age_days": age,
                     "status": "undated" if age is None else "within_horizon" if age <= HORIZON_DAYS else "older_than_horizon"})
    g = digest or {}
    gld = ((g.get("gold_etfs") or {}).get("GLD") or {})
    wgc = (g.get("global_gold_etfs_wgc_latest_month") or {})
    na = ((wgc.get("regions") or {}).get("north_america") or {}).get("flow_usd_bn")
    if gld.get("flow_20d_t") is not None and na is not None and _sign(gld["flow_20d_t"]) * _sign(na) < 0:
        conflicts.append({"kind": "gld_vs_wgc", "a": "gold_etfs.GLD.flow_20d_t",
                          "b": "global_gold_etfs_wgc_latest_month.regions.north_america.flow_usd_bn"})
    fp = g.get("futures_positioning") or {}
    w, reads = fp.get("oi_1w") or {}, fp.get("oi_daily_reads") or []
    daily = next((r for r in reads if r.get("sessions") == 5), None)
    if w.get("read") and daily and daily.get("read") and w["read"] != daily["read"]:
        i = reads.index(daily)
        conflicts.append({"kind": "cot_vs_daily_oi", "a": "futures_positioning.oi_1w.oi_change",
                          "b": f"futures_positioning.oi_daily_reads[{i}].oi_change"})
    return {"rows": rows, "missing": missing, "conflicts": conflicts}


def baseline_rate(daily, days=HORIZON_DAYS, band=BAND, warmup=200, since="2008-01-01"):
    """المعدل التاريخي غير المشروط لسؤال التوقع نفسه: إغلاق آخر جلسة في تاريخ الاستحقاق أو قبله (بعد 14 يومًا
    تقويميًا) مقارنة بإغلاق اليوم، ±2٪، منطق outlook_score نفسه. تُترك أول 200 جلسة كما في بقية الاختبارات.
    قياس 5 ديسمبر على prices.json: 29.1 / 50.4 / 20.5 (n=4,552)، والقسم 13 كتب 29.2 / 50.3 / 20.5 (4,553)."""
    rows = [r for r in (daily or []) if r[0] >= since]
    ds = [dt.date.fromisoformat(r[0]) for r in rows]
    c = {"up": 0, "flat": 0, "down": 0}
    for j in range(warmup, len(rows)):
        due = ds[j] + dt.timedelta(days=days)
        if due >= ds[-1]:
            break                                         # لم تُغلق جلسة بعد تاريخ الاستحقاق
        k = bisect.bisect_right(ds, due) - 1
        r = rows[k][1] / rows[j][1] - 1
        c["up" if r > band else "down" if r < -band else "flat"] += 1
    n = sum(c.values())
    if not n:
        return None
    return {**{k: round(v / n * 100, 1) for k, v in c.items()}, "n": n, "from": rows[warmup][0], "to": rows[-1][0]}


# ---------------------------------------------------------------- بوابة الحكم

_DIGITS = re.compile(r"[0-9٠-٩۰-۹]")
_AR_WORDS = ("واحد|واحدة|اثنان|اثنين|اثنتان|اثنتين|ثلاث|ثلاثة|أربع|أربعة|اربع|اربعة|خمس|خمسة|ست|ستة|سبع|سبعة|ثمان|"
             "ثماني|ثمانية|تسع|تسعة|عشر|عشرة|عشرون|عشرين|ثلاثون|ثلاثين|أربعون|أربعين|خمسون|خمسين|ستون|ستين|سبعون|"
             "سبعين|ثمانون|ثمانين|تسعون|تسعين|مئة|مائة|مئتان|مئتين|مئات|ألف|الف|آلاف|ألفان|مليون|ملايين|مليار|"
             "مليارات|نصف|ربع|ثلث|بالمئة|بالمائة")
_EN_WORDS = ("one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|twenty|thirty|forty|fifty|hundred|"
             "thousand|million|billion|percent|half|quarter|dozen")
# كلمات الأعداد: مع حرف عطف أو جر وأداة تعريف وعلامة تأنيث أو تثنية. قيد معلن: لا تلتقط كل صيغة (المركّب النادر والعامية)
NUMBER_WORDS = re.compile(rf"(?<!\w)(?:[وفبل])?(?:ال)?(?:{_AR_WORDS})(?:ة|ان|ين|ون|ا)?(?!\w)|(?<![A-Za-z])(?:{_EN_WORDS})s?(?![A-Za-z])",
                          re.IGNORECASE)
# ما أخرجه الدليل 2.1 من المنصة: لا يعود عبر نص التقرير (مرآة قائمة GONE في tests/platform_ui.js)
GONE_TEXT = re.compile(
    r"Aligned positive|Rented calm|Whip inside positive|Aligned negative|تخميد|تضخيم|مخمَّد|مضخَّم|Gamma موجبة|Gamma سالبة|"
    r"Call Wall مقاومة|Put Wall دعم|نظام GEX لم يُختبر|مناطق التجمّع|سلّم المراحل|وصف لا ميزة|"
    r"POC الجلسة السابقة|VAH الجلسة السابقة|VAL الجلسة السابقة|POC الأسبوع السابق|Single prints|"
    r"أعلى الجلسة السابقة|أدنى الجلسة السابقة|أعلى الأسبوع السابق|أدنى الأسبوع السابق|خريطة المستويات|"
    r"سجل أداء الانحياز|متوسط Brier|النوافذ المستقلة|التقييم اليومي|جلسة مقيَّمة|لُمست \S+ مرة|"
    r"الاحتمالات الثلاثة|السيناريوهات A وB وC|ما يقلب الانحياز|الانحياز:|ميل صعودي|ميل هبوطي|"
    r"لم يُختبر|قيد الاختبار|ليست ميزة مختبرة")
_HIDDEN_NAMES = re.compile(r"hidden_|nowcast|correlation pack", re.IGNORECASE)


# «ربع» اسمَ فترة لا عددًا («ربع سنوي»، «الربع الماضي»): يُستثنى من كلمات الأعداد (8 ديسمبر)
_PERIOD_QUARTER = re.compile(r"(?<!\w)(?:[وفبل])?(?:ال)?ربع(?=\s+(?:سنوي|سنوية|الحالي|الماضي|السابق|الأخير|المقبل|القادم|"
                             r"الأول|الثاني|الثالث|الرابع)(?!\w))")


def numberish(text):
    """أول رقم أو كلمة عدد في النص، أو None."""
    text = _PERIOD_QUARTER.sub("", text or "")
    m = _DIGITS.search(text) or NUMBER_WORDS.search(text)
    return m.group(0) if m else None


def judge_text(resp):
    """نص ردّ الحكم بعد فحص stop_reason: الـ JSON لا يُوثق به إن رُفض الطلب أو قُطع عند max_tokens."""
    stop = (resp or {}).get("stop_reason")
    if stop != "end_turn":
        return None, f"stop_reason={stop}"
    text = "".join(b.get("text", "") for b in resp.get("content") or [] if b.get("type") == "text")
    return text, None


def gate_judge(resp, table, sections, context=()):
    """فحص مخرج الحكم بالكود (القسم 5، المرحلة 2). يعيد (الكائن، قائمة الأخطاء). لا تعديل صامت: أي خطأ يرفض المخرج.
    context: أقسام «السياق» (context_sections): محرّك يسمّي أحدها أو يستشهد بمعرّف منه لا يحمل اتجاه up أو down."""
    text, err = judge_text(resp)
    if err:
        return None, [err]
    try:
        out = json.loads(text)
    except ValueError:
        return None, ["json"]
    errs = []
    p = out.get("probabilities") or {}
    vals = [p.get(k) for k in ("up", "flat", "down")]
    if not all(isinstance(v, int) and not isinstance(v, bool) and 0 <= v <= 100 for v in vals):
        errs.append("probabilities:range")
    elif sum(vals) != 100:
        errs.append(f"probabilities:sum={sum(vals)}")
    news = out.get("news") or []
    ok_ids = set(table) | {f"news[{i}]" for i in range(len(news))}
    for i, n in enumerate(news):
        if n.get("grade") not in (1, 2, 3):
            errs.append(f"news[{i}]:grade")
        if urlparse(n.get("url") or "").scheme not in ("http", "https"):
            errs.append(f"news[{i}]:url")
    for i, a in enumerate(out.get("data_audit") or []):
        aid = str(a.get("id") or "")                   # الحكم يرى الملخص لا الجدول: قد يدقق تاريخًا أو قسمًا كاملًا
        if aid not in ok_ids and re.split(r"[.\[]", aid)[0] not in sections:
            errs.append(f"data_audit[{i}]:id")
    drivers = out.get("drivers") or []
    if not drivers:
        errs.append("drivers:empty")
    for i, d in enumerate(drivers):
        if d.get("section") not in sections:
            errs.append(f"drivers[{i}]:section")
        bad = [e for e in d.get("evidence_ids") or [] if e not in ok_ids]
        if bad or not d.get("evidence_ids"):
            errs.append(f"drivers[{i}]:evidence")
        if d.get("direction") not in ("up", "down", "unclear"):
            errs.append(f"drivers[{i}]:direction")
        if d.get("direction") in ("up", "down") and (d.get("section") in context or any(
                re.split(r"[.\[]", str(e))[0] in context for e in d.get("evidence_ids") or [])):
            errs.append(f"drivers[{i}]:context_section_needs_direction_unclear")
    if drivers:
        ev = drivers[0].get("evidence_ids") or []
        strong = [e for e in ev if e in table or (e.startswith("news[") and e in ok_ids
                                                    and news[int(e[5:-1])].get("grade") in (1, 2))]
        if ev and not strong:
            errs.append("drivers[0]:grade3_only")
    free = [("prob_reason", out.get("prob_reason")), ("flip", out.get("flip"))]
    free += [(f"data_audit[{i}].note", a.get("note")) for i, a in enumerate(out.get("data_audit") or [])]
    free += [(f"drivers[{i}].why", d.get("why")) for i, d in enumerate(drivers)]
    for name, t in free:
        if numberish(t):
            errs.append(f"{name}:number")
        if _HIDDEN_NAMES.search(t or ""):
            errs.append(f"{name}:hidden_name")
    for i, n in enumerate(news):                       # الحقيقة من البحث قد تحمل رقمًا، لكنها لا تُعرض في نص الصفحة
        if _HIDDEN_NAMES.search(n.get("fact") or ""):
            errs.append(f"news[{i}].fact:hidden_name")
    return (out if not errs else None), errs


def _evidence_hint(resp, table):
    """لملاحظة الإعادة (8 ديسمبر، Kimi وضع أسماء أقسام): أدلة المحرّكات المرفوضة، ولكل منها معرّفات كاملة من الجدول.
    معرّفات فقط، لا قيم."""
    text, _ = judge_text(resp)
    try:
        out = json.loads(text or "")
    except ValueError:
        return ""
    bad = []
    for d in (out.get("drivers") or []) if isinstance(out, dict) else []:
        bad += [e for e in d.get("evidence_ids") or []
                if isinstance(e, str) and e not in table and not e.startswith("news[") and e not in bad]
    ex = [f"{b} -> " + (", ".join([k for k in table if k.startswith((b + ".", b + "["))][:3]) or "not in the data table")
          for b in bad[:6]]
    return (" Rejected evidence ids (a section key is not an id; copy full ids from the data table): " + "; ".join(ex) + "."
            if ex else "")


def run_judge(call, system, user, table, sections, rejected=None, context=()):
    """طلب الحكم، وإعادة واحدة فقط إن فشلت البوابة (طلب جديد بالإعداد نفسه وسطر يسمّي الفحص الفاشل والأدلة المرفوضة، لا إعادة لرد
    النموذج، فلا تُمرَّر كتل thinking). كل طلب يُحسب من سقف AI_RETRY_MAX اليومي عند المستدعي: يعيد عدد الطلبات.
    rejected (قائمة اختيارية): يُضاف إليها لكل محاولة مرفوضة فحوصها الفاشلة ومخرج الحكم، لسجل المختبر وحده."""
    errs, calls = [], 0
    for attempt in range(2):
        note = "" if attempt == 0 else ("\n\nYour previous output failed these checks: " + ", ".join(errs)
                                        + "." + hint + " Return a corrected JSON object.")
        resp = call(system, user + note)
        calls += 1
        out, errs = gate_judge(resp, table, sections, context)
        if out is not None:
            return out, [], calls
        hint = _evidence_hint(resp, table)
        if rejected is not None:     # مدفوع ومرفوض: يُحفظ ليُفحص التزامه بالتعليمات بعد التشغيل
            text = "".join(b.get("text", "") for b in (resp or {}).get("content") or [] if b.get("type") == "text")
            try:
                output = json.loads(text)
            except ValueError:
                output = text[:20000]   # نص مقطوع أو غير صالح: حدّ حتى لا يتضخم السجل (60 تشغيلًا، يُرفع مع كل تحديث)
            rejected.append({"attempt": attempt + 1, "stop_reason": (resp or {}).get("stop_reason"),
                             "errors": errs, "output": output})
    return None, errs, calls


# ---------------------------------------------------------------- الكاتب (القالب) والبوابة النهائية

_TOKEN = re.compile(r"\{([^{}]+)\}")


def _fmt(entry):
    v = entry["v"]
    if isinstance(v, bool) or entry.get("kind") == "text" or isinstance(v, str):
        return str(v)
    if isinstance(v, int):
        return f"{v:,}"
    s = f"{v:,.2f}".rstrip("0").rstrip(".")
    return s if s not in ("-0", "") else "0"


def extend_table(table, audit, base):
    """أرقام يحسبها الكود للنص نفسه: الثوابت، وخط الأساس، وعمر كل مدخل وتاريخه."""
    t = dict(table)
    t["const.horizon_days"] = {"v": HORIZON_DAYS, "date": None, "kind": "num"}
    t["const.band_pct"] = {"v": round(BAND * 100), "date": None, "kind": "num"}
    for k in ("up", "flat", "down", "n"):
        if base and base.get(k) is not None:
            t[f"baseline.{k}"] = {"v": base[k], "date": base.get("to"), "kind": "num"}
    for r in audit.get("rows") or []:
        if r["age_days"] is not None:
            t[f"audit.{r['section']}.age_days"] = {"v": r["age_days"], "date": r["date"], "kind": "num"}
    return t


def early_table(estimates):
    """التقدير المبكر في نص التقرير (البند 9، قرار Abdu في 8 ديسمبر): أرقام data.estimates نفسها التي تعرضها الصفحة، برموز
    يملؤها الكود مع خطئها ودقتها. المرحلة 0 (26 ديسمبر): ما سمحت بوابة الأهلية بعرضه فقط، ومن خارج حمولة الحكم، فيُعرض
    التقدير دون أن يراه النموذج."""
    nc = (estimates or {}).get("nowcasts") or {}
    shown = lambda k: nc[k] if (nc.get(k) or {}).get("status") in SHOWN else {}
    t = {}
    c = shown("cot_managed_money")
    n, tr = c.get("estimate") or {}, c.get("accuracy") or {}
    if isinstance(n.get("value"), (int, float)) and tr.get("n") and n.get("error_1sd") is not None:
        wk = n.get("as_of")
        t["early.cot.net"] = {"v": round(n["value"]), "date": wk, "kind": "num"}
        t["early.cot.change"] = {"v": f"{round(n.get('change') or 0):+,}", "date": wk, "kind": "text"}
        t["early.cot.err"] = {"v": round(n["error_1sd"]), "date": wk, "kind": "num"}
        t["early.cot.hit"] = {"v": round(100 * (tr.get("direction_hit_rate") or 0)), "date": None, "kind": "num"}
        t["early.cot.n"] = {"v": tr["n"], "date": None, "kind": "num"}
    w = shown("wgc_global_etf_flows")
    e = next((x for x in w.get("estimates") or [] if x.get("as_tested") and isinstance(x.get("value"), (int, float))), None)
    g = w.get("accuracy") or {}
    if e and e.get("error_1sd") is not None and g.get("n"):
        t["early.wgc.month"] = {"v": str(e.get("month") or ""), "date": None, "kind": "text"}
        bn = lambda x: _fmt({"v": float(x), "kind": "num"}) + " مليار دولار"   # الوحدة داخل الرمز: «مليار» كلمة عدد في البوابة
        t["early.wgc.flow"] = {"v": bn(e["value"]), "date": e.get("data_through"), "kind": "text"}
        t["early.wgc.err"] = {"v": bn(e["error_1sd"]), "date": None, "kind": "text"}
        t["early.wgc.agree"] = {"v": f"{round((g.get('direction_hit_rate') or 0) * g['n'])}/{g['n']}", "date": None, "kind": "text"}
        t["early.wgc.partial"] = {"v": "، والشهر لم يكتمل" if e.get("month_complete") is False else "", "date": None, "kind": "text"}
    return t


def _early(sec, table):
    """نص خانة التقدير المبكر لقسم، برموز فقط."""
    if sec == "cot_contracts" and "early.cot.net" in table:
        return ("صافي Managed Money المقدَّر لمراكز {date:early.cot.net}: {early.cot.net} عقدًا (التغيّر {early.cot.change}، "
                "الخطأ المعتاد ± {early.cot.err}، أصاب اتجاه التغيّر في {early.cot.hit}٪ من {early.cot.n} أسبوعًا)")
    if sec == "global_gold_etfs_wgc_latest_month" and "early.wgc.flow" in table:
        return ("تدفق صناديق الذهب العالمية المقدَّر لشهر {early.wgc.month} حتى {date:early.wgc.flow}: {early.wgc.flow} "
                "(الخطأ المعتاد ± {early.wgc.err}، وافق الاتجاه في {early.wgc.agree} شهرًا{early.wgc.partial})")
    return EARLY_NONE


def _first(table, prefix):
    """أول معرّف رقمي في قسم، لربط تاريخ القسم برمز."""
    return next((k for k, e in table.items() if k.startswith(prefix + ".") and e.get("date")), None)


def writer_template(judge, table, audit, base, prev=None):
    """القالب الثابت (AI_WRITER="template"): نص بالكود، كل رقم فيه رمز. وزن الكاتب صفر: لا يغيّر ترتيبًا ولا احتمالًا."""
    L = lambda s: LABELS.get(s, "قسم آخر")
    status = {r["section"]: r for r in audit.get("rows") or []}
    drivers = judge.get("drivers") or []
    top = L(drivers[0]["section"]) if drivers else "غير محدد"
    summary = ("الاحتمالات الرسمية لإغلاق الذهب بعد {const.horizon_days} يومًا تقويميًا (حركة أكبر من {const.band_pct}٪): "
               "صعود {baseline.up}٪، عرضي {baseline.flat}٪، هبوط {baseline.down}٪، وهي المعدل التاريخي "
               f"(n = {{baseline.n}}). أقوى محرك في ترتيب نموذج الحكم اليوم: {top}. قراءة النموذج لا تدخل هذه الاحتمالات.")
    lines, shared = [], shared_inputs(drivers)
    for d, same in zip(drivers, shared):
        sec = d["section"]
        r = status.get(sec)
        dated = _first(table, sec)
        when = (f"آخر قراءة {{date:{dated}}}" if dated else "بلا تاريخ")
        if r and r.get("age_days") is not None:
            when += f"، العمر بالأيام: {{audit.{sec}.age_days}}"
            if r["status"] == "older_than_horizon":
                when += "، أقدم من أفق التوقع (سياق)"
        early = _early(sec, table) if sec in NOWCAST_SECTIONS else "لا تقدير مبكر"
        basis = "رقم رسمي" if d.get("basis") == "official" else "تقدير"
        once = "" if same is None else (f"؛ يعتمد على المدخل نفسه الذي يعتمد عليه «{L(drivers[same]['section'])}»، " + (
            "فلا يُعدّ تأكيدًا مستقلًا" if drivers[same].get("direction") == d.get("direction") else "وهما متعاكسان في الاتجاه"))
        lines.append(f"{L(sec)} ({basis}؛ {when}؛ التقدير المبكر: {early}{once}): {d.get('why') or ''}".strip())
    audit_lines = []
    for r in audit.get("rows") or []:
        if r["status"] == "older_than_horizon":
            audit_lines.append(f"{L(r['section'])}: آخر قراءة {{date:audit.{r['section']}.age_days}}، العمر بالأيام: "
                               f"{{audit.{r['section']}.age_days}}، أقدم من أفق التوقع (سياق لا محرّك).")
    for s in audit.get("missing") or []:
        audit_lines.append(f"{L(s)}: غائب اليوم، ولا يُملأ بتخمين.")
    for c in audit.get("conflicts") or []:
        what = "تدفقات GLD مقابل WGC" if c["kind"] == "gld_vs_wgc" else "قراءة COT الأسبوعية مقابل الـ OI اليومي"
        audit_lines.append(f"تعارض: {what} في اتجاهين مختلفين ({{date:{c['a']}}} مقابل {{date:{c['b']}}}).")
    for a in judge.get("data_audit") or []:
        audit_lines.append(f"ملاحظة الحكم: {a.get('note') or ''}")
    changed = []
    if prev:
        old = [d.get("section") for d in (prev.get("drivers") or [])][:3]
        new = [d["section"] for d in drivers][:3]
        changed += [f"دخل المحركات الأولى: {L(s)}." for s in new if s not in old]
        changed += [f"خرج من المحركات الأولى: {L(s)}." for s in old if s not in new]
        pd = {r["section"]: r["date"] for r in (prev.get("audit") or {}).get("rows") or []}
        changed += [f"صدرت قراءة جديدة: {L(r['section'])}." for r in audit.get("rows") or []
                    if pd.get(r["section"]) and r["date"] and r["date"] > pd[r["section"]]]
    if not changed:
        changed = ["لا تقرير سابق للمقارنة." if not prev else "لا تغيّر في المحركات الأولى ولا قراءات جديدة."]
    events = []
    cal = [k for k in table if re.match(r"^economic_calendar\.upcoming_14d\[\d+\]\.title$", k)]
    for k in cal:
        base_k = k[:-len(".title")]
        fc, pv = f"{base_k}.forecast", f"{base_k}.previous"
        tail = []
        if fc in table:
            tail.append(f"المتوقع {{{fc}}}")
        if pv in table:
            tail.append(f"السابق {{{pv}}}")
        when = f"{base_k}.vienna"
        head = f"{{{k}}}" + (f"، {{{when}}} بتوقيت فيينا" if when in table else "")
        events.append(head + (f" ({'، '.join(tail)})" if tail else ""))
    if not events:
        events = ["لا أحداث مسجلة في التقويم خلال أفق التوقع."]
    tools = ["المعدل التاريخي لسؤال {const.horizon_days} يومًا: صعود {baseline.up}٪، عرضي {baseline.flat}٪، "
             "هبوط {baseline.down}٪ (n = {baseline.n})."]
    for i in range(3):
        b = f"statistical_direction_filter.bands[{i}]"
        if f"{b}.lo" in table and f"{b}.hi" in table:
            tools.append(f"نطاق σ × {{{b}.k}}: من {{{b}.lo}} إلى {{{b}.hi}}، غطّى تاريخيًا {{{b}.cover}}٪ من الجلسات.")
    tools.append("الميزة الإحصائية للجلسة التالية: " + ("قائمة اليوم." if _signal(table) == "long_edge" else "لا ميزة اليوم."))
    sources = []
    for n in judge.get("news") or []:
        host = urlparse(n.get("url") or "").hostname or ""
        sources.append({"date": n.get("date"), "host": host, "url": n.get("url"), "grade": n.get("grade")})
    return {"summary": summary, "changed": changed, "audit": audit_lines, "drivers": lines,
            "events": events, "tools": tools, "sources": sources}


def _signal(table):
    # الإشارة نصية في الملخص، فلا تدخل الجدول الرقمي؛ تُمرَّر عبر extend_table عند الحاجة
    e = table.get("statistical_direction_filter.signal")
    return e["v"] if e else None


TEXT_BLOCKS = ("summary", "changed", "audit", "drivers", "events", "tools")


def _texts(page):
    for k in TEXT_BLOCKS:
        v = page.get(k)
        for t in (v if isinstance(v, list) else [v]):
            yield k, t or ""


def gate_final(page, table):
    """البوابة النهائية (القسم 5، المرحلة 4) على النص قبل ملء الرموز: لا رقم ولا كلمة عدد خارج الرموز، وكل رمز يشير
    إلى معرّف في الجدول العام (فلا يصل رقم من الحزمة المخفية بالبناء)، ولا اسم قسم مخفي، ولا عبارة أخرجها الدليل 2.1،
    والطول ضمن الحد.
    المصادر (روابط) خارج فحص الأرقام لأنها عناوين URL لا نص."""
    errs, total = [], 0
    for k, t in _texts(page):
        total += len(t)
        bare = _TOKEN.sub(" ", t)
        hit = numberish(bare)
        if hit:
            errs.append(f"{k}:number:{hit}")
        if _HIDDEN_NAMES.search(t):
            errs.append(f"{k}:hidden_name")
        if GONE_TEXT.search(t):
            errs.append(f"{k}:removed_claim:{GONE_TEXT.search(t).group(0)}")
        for tok in _TOKEN.findall(t):
            ref = tok[5:] if tok.startswith("date:") else tok
            if ref not in table:
                errs.append(f"{k}:token:{tok}")
            elif tok.startswith("date:") and not table[ref].get("date"):
                errs.append(f"{k}:token_nodate:{tok}")
    if total > MAX_TEXT_CHARS:
        errs.append(f"length:{total}")
    for i, s in enumerate(page.get("sources") or []):
        if urlparse(s.get("url") or "").scheme not in ("http", "https"):
            errs.append(f"sources[{i}]:url")
    return errs


def fill(page, table):
    """يملأ الكود كل رمز بقيمته أو تاريخه. يُستدعى بعد نجاح gate_final فقط."""
    def one(t):
        def rep(m):
            tok = m.group(1)
            if tok.startswith("date:"):
                return str(table[tok[5:]]["date"])[:10]
            return _fmt(table[tok])
        return _TOKEN.sub(rep, t or "")
    out = dict(page)
    for k in TEXT_BLOCKS:
        v = page.get(k)
        out[k] = [one(t) for t in v] if isinstance(v, list) else one(v)
    return out


def judge_payload(system, user, model, effort, max_searches, max_tokens=64000):
    """شكل طلب الحكم كما يرسله fetch_gold.ai_pipeline_report (مهارة claude-api: Opus 5.5 تفكيره دائم ولا يقبل disabled ولا
    budget_tokens، والعمق بـ effort؛ structured outputs عبر output_config.format؛ البث عبر _claude_stream لأن max_tokens
    كبير). نسخة البحث هي نسخة الإنتاج اليوم؛ الانتقال إلى web_search_20260318 قرار لعبدو."""
    p = {"model": model, "max_tokens": max_tokens,
         "system": [{"type": "text", "text": system, "cache_control": {"type": "ephemeral"}}],
         "messages": [{"role": "user", "content": user}],
         "cache_control": {"type": "ephemeral"},         # التخزين التلقائي: الملخص يُقرأ من الذاكرة في محاولة الإعادة
         "output_config": {"effort": effort, "format": {"type": "json_schema", "schema": JUDGE_SCHEMA}},
         "fallbacks": "default"}
    if max_searches:                                     # صفر بقرار عبدو (8 ديسمبر): لا بحث ولا كلفته
        p["tools"] = [{"type": "web_search_20260209", "name": "web_search", "max_uses": max_searches}]
    return p


def openrouter_payload(system, user, model, effort, max_tokens=64000):
    """طلب الحكم نفسه بصيغة OpenRouter (Chat Completions) لنموذج يختاره عبدو (8 ديسمبر): المخطط نفسه عبر response_format،
    وrequire_parameters كي لا يُوجَّه الطلب إلى مزوّد يُسقط المخطط. بلا بحث. التفكير effort، ولا يُعاد نصه (exclude)."""
    return {"model": model, "max_tokens": max_tokens,
            "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
            "response_format": {"type": "json_schema", "json_schema": {"name": "judge", "strict": True, "schema": JUDGE_SCHEMA}},
            "reasoning": {"effort": effort, "exclude": True},
            "provider": {"require_parameters": True}}


def writer_model_payload(judge, table, max_tokens=16000):
    """شكل طلب الكاتب إن قرر عبدو كاتبًا من نموذج (مهارة claude-api: Sonnet 5.5 يرفض thinking disabled، فـ adaptive
    عند effort=low، بلا أدوات، مع fallbacks "default"). لا يُرسل في هذا الفرع."""
    public = {k: {"date": e["date"]} for k, e in table.items()}       # المعرّفات وتواريخها فقط: الكاتب لا يرى قيمة
    judge = {k: v for k, v in judge.items() if k not in ("probabilities", "prob_reason")}   # قراءة الحكم للمختبر وحده
    return {"model": WRITER_MODEL, "max_tokens": max_tokens, "system": WRITER_SYSTEM,
            "output_config": {"effort": "low", "format": {"type": "json_schema", "schema": WRITER_SCHEMA}},
            "messages": [{"role": "user", "content": json.dumps({"judge": judge, "ids": public}, ensure_ascii=False)}],
            "fallbacks": "default"}


def scored_attempts(rows):
    """قاعدة اليوم المكرر (المرحلة 1): لكل بصمة ويوم يُقيَّم أول تقرير نُشر ولم يُفرض يدويًا. المحاولات الفاشلة والمفروضة
    تبقى في السجل لتقييم التشغيل، لا لأداء التوقعات. rows بترتيب الزمن (سجل المختبر الدائم)."""
    out, taken = [], set()
    for r in rows:
        key = (r.get("fingerprint"), r.get("date"))
        if (r.get("status") or {}).get("ok") and not r.get("forced") and key not in taken:
            taken.add(key)
            out.append(r)
    return out


# ---------------------------------------------------------------- التشغيل الكامل

def run(digest, daily, today, call, model, owner_prompt="", prev=None, max_searches=5, now_utc=None, estimates=None):
    """يعيد (الصفحة بعد الملء أو None، سطر سجل المختبر، الحالة). call(system, user) يعيد ردًّا بشكل Messages API،
    ويمرّره المستدعي (طلبًا حقيقيًا من fetch_gold، أو ردًّا وهميًا في الاختبار). عند أي فشل: الصفحة None، ويبقى آخر تقرير سليم."""
    table = number_table(digest)
    sections = {s for s in (digest or {}) if s not in HIDDEN and s not in JUDGE_ONLY}
    audit = data_audit(digest, today)
    base = baseline_rate(daily)
    fp = pipeline_fingerprint(model, owner_prompt)
    system = JUDGE_SYSTEM.replace("{search_rule}", (
        f"Use web search (up to {max_searches} searches) only for today's gold-relevant events." if max_searches else
        "Web search is off today: return news as an empty array and rest every driver on table ids.")) + "\n\n--- owner's standing instructions ---\n" + owner_prompt
    context = context_sections(audit)
    user = json.dumps({"today": today.isoformat(), "data": digest, "base_rate_14d": base,
                       "code_audit": {**audit, "context_sections": sorted(context & sections),
                                      "depends_on": {s: sorted(_deps(s)) for s in sorted(sections)}}}, ensure_ascii=False)
    rejected = []
    input_sha = hashlib.sha256(user.encode("utf-8")).hexdigest()[:16]      # بصمة ما أُرسل فعلًا، تُطابَق مع اللقطة المحفوظة
    # الحكم يرى الملخص لا الجدول: دليل السبب أي مسار موجود في قسم عام، رقمًا أو نصًّا (قراءة oi_daily_reads[i].read مثلًا)؛
    # المعرّفات لا تُعرض في الصفحة، والحزمة المخفية خارج الأقسام (8 ديسمبر)
    leaves = {p: {} for sec in sections for p, _, _ in _leaves(digest[sec], sec, None)}
    # 8 ديسمبر: Kimi استشهد بمجموعات حقيقية (fed_and_inflation.cpi، oi_daily_reads، top_buyers) فرُفض التقريران أول مرة.
    # المجموعة في قسم عام دليل قائم يمكن التحقق منه؛ القسم وحده يبقى مرفوضًا، والحزمة المخفية خارج الأقسام
    leaves.update({p: {} for sec in sections for p in _nodes(digest[sec], sec)})
    judge, errs, calls = run_judge(call, system, user, {**leaves, **table}, sections, rejected, context)
    stamp = (now_utc or dt.datetime.now(dt.timezone.utc)).isoformat(timespec="seconds")
    lab = {"date": today.isoformat(), "generated_utc": stamp, "model": model, "fingerprint": fp, "writer": AI_WRITER,
           "judge_calls": calls, "input_sha256": input_sha, "baseline": base, "gate_judge": errs, "judge": judge, "rejected": rejected}
    if judge is None:
        return None, lab, {"ok": False, "stage": "gate_judge", "errors": errs, "calls": calls}
    ext = {**extend_table(table, audit, base), **early_table(estimates)}
    sig = (digest.get("statistical_direction_filter") or {}).get("signal")
    if sig:
        ext["statistical_direction_filter.signal"] = {"v": sig, "date": None, "kind": "text"}
    page = writer_template(judge, ext, audit, base, prev)
    ferrs = gate_final(page, ext)
    lab["gate_final"] = ferrs
    if ferrs:
        return None, lab, {"ok": False, "stage": "gate_final", "errors": ferrs, "calls": calls}
    filled = fill(page, ext)
    directional = [s for d, s in zip(judge["drivers"], shared_inputs(judge["drivers"])) if d.get("direction") in ("up", "down")]
    filled["status"] = {"date": today.isoformat(), "model": model, "fingerprint": fp, "writer": AI_WRITER,
                        "older_than_horizon": sum(r["status"] == "older_than_horizon" for r in audit["rows"]),
                        "missing": len(audit["missing"]), "conflicts": len(audit["conflicts"]),
                        "directional_drivers": len(directional), "independent_drivers": sum(s is None for s in directional),
                        "checks": "pass"}
    filled["_state"] = {"drivers": [{"section": d["section"]} for d in judge.get("drivers") or []], "audit": audit}
    return filled, lab, {"ok": True, "stage": "published", "errors": [], "calls": calls}
