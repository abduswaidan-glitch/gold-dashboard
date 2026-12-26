"""python gate_test.py [مجلد البيانات] — اختبار المتغيرات الثلاثة لبوابة التقرير الذكي (المرحلة 6 من خطة «الرصد المبكر»).

هل يسبق كل من تغير مراكز Managed Money في COT، وتغير العائد الحقيقي، وتغير الدولار اتجاهَ الذهب في الـ 14 يومًا التالية؟
يقرأ data.json وprices.json من المجلد (الافتراضي: المجلد الحالي) ويطبع جدول النتائج JSON. لا يكتب شيئًا ولا يتصل بالشبكة،
ولا يغيّر ما يصل التقرير: النتيجة تُسجَّل، وترقية أي متغير قرار صاحب المنصة (المادة 2 ثالثًا من الدستور).

المواصفة GATE_TEST كُتبت وأُودعت قبل تشغيله على البيانات الحقيقية، ولا تُغيَّر بعد رؤية النتيجة."""
import bisect
import datetime as dt
import json
import os
import sys

import fetch_gold as F

GATE_TEST = {
    "ahead_days": 14,     # النتيجة: اتجاه الذهب من إغلاق الدخول إلى أول إغلاق عند أو بعد 14 يومًا تقويميًا منه
    "alpha": 0.05,        # على مستوى العائلة، بتصحيح Holm على المتغيرات الثلاثة
    "min_n": 30,          # أقل من ذلك: لا حكم ولا رقم
    "sessions": 20,       # العائد الحقيقي والدولار: التغير في 20 جلسة، ومشاهدة واحدة لكل 20 جلسة
    "entry_lag": 1,       # الدخول إغلاق الجلسة التالية لليوم الذي عُرفت فيه المعلومة
    # تعديل معلن بعد التشغيل الأول (26 ديسمبر، ملاحظة «المبرمج GOLD»، قاعدة وقت التوفر ق8): مصدر المنصة للعائد الحقيقي (FRED)
    # يتأخر يوم عمل إلى يومين وينشر بعد إغلاق الذهب (fetch_gold.nowcast_real_yield)، فقيمة يوم t لم تكن معروفة للمنصة عند
    # إغلاق الجلسة التالية. افتراض متحفظ مكتوب، لا وقت نشر مقيس: تصل قبل إغلاق ثالث جلسة بعده، والدخول ذلك الإغلاق.
    # للعائد الحقيقي وحده (الدولار سعر سوق لحظي). قُرّر قبل رؤية نتيجته، ونتيجة التشغيل الأول مسجلة في docs/OPERATIONS.md.
    "real_yield_lag": 3,
    # الفترة واحدة للثلاثة: من أول يوم تتوفر فيه سلسلتا العائد الحقيقي والدولار معًا.
    # COT: الإشارة تغير صافي Managed Money (Long ناقص Short) عن التقرير السابق، للتقارير الأسبوعية فقط (مراكز قبل بدء
    #   الإصدارين الأسبوعيين). يوم المعرفة: تاريخ النشر في COT_RELEASE_EXCEPTIONS إن وُجد، وإلا الإثنين التالي لأسبوع
    #   المراكز (النشر العادي الجمعة 15:30 نيويورك بعد إغلاق الذهب، والإثنين يغطي تأخير عطلة). مراكز COT_RELEASE_UNKNOWN
    #   لا تدخل. تؤخذ المشاهدة فقط إن كان دخولها بعد دخول المشاهدة السابقة بـ 14 يومًا تقويميًا أو أكثر، فلا تتداخل نتيجتان.
    # الإحصاء (F.direction_test): الدقة المتوازنة = ½[نسبة صعود الذهب بعد إشارة موجبة + نسبة هبوطه بعد إشارة سالبة]؛ 50%
    #   حين لا علاقة أيًّا كان ميل الذهب. فوقها: الذهب يتبع جهة الإشارة (same)، تحتها: عكسها (opposite). الحكم يحتاج قيمة
    #   احتمالية دون alpha بعد Holm واتفاق نصفَي العيّنة؛ وإلا none. إشارة صفرية أو سعر لم يتغير لا تُحسب.
    # المتوقع من المعروف عن السوق، مسجَّلًا قبل النتيجة: COT same، العائد الحقيقي opposite، الدولار opposite. الاختبار ذو
    #   جهتين، فلا يفضّل المتوقع.
}
WEEKLY_BEFORE = "2026-12-14"   # أول مراكز في نظام الإصدارين الأسبوعيين (إصدار 16 ديسمبر 2026)
SIDE = {"continuation": "same", "reversal": "opposite", "none": "none"}


def cot_known(positions):
    """اليوم الذي عُرفت فيه مراكز COT للاختبار، أو None إن جُهل: توقف 2018–2019، أو تاريخ داخل فترة استثنائية ليس في
    جدول CFTC حرفيًا (لو أُخذ بالقاعدة العادية لاستُعملت مراكز قبل نشرها بأسابيع)."""
    ex = F.COT_RELEASE_EXCEPTIONS
    if positions in ex:
        return ex[positions]
    years = {k[:4] for k in ex}
    if F.COT_RELEASE_UNKNOWN[0] <= positions <= F.COT_RELEASE_UNKNOWN[1] or any(
            min(k for k in ex if k[:4] == y) <= positions <= max(k for k in ex if k[:4] == y) for y in years):
        return None
    p = dt.date.fromisoformat(positions)
    return (p + dt.timedelta(days=7 - p.weekday())).isoformat()


def observations(mm, real10, dxy, gold):
    """{اسم المتغير: [(إشارة موجبة؟، صعد الذهب؟، يوم الإشارة)]} بمواصفة GATE_TEST. mm = صفوف [تاريخ، Long، Short، ...]."""
    T, dates = GATE_TEST, sorted(gold)
    since = max(min(real10, default="9999"), min(dxy, default="9999"))      # سلسلة غائبة: لا مشاهدة، لا خطأ
    move = lambda day, lag=T["entry_lag"]: F.forward_move(dates, gold, day, lag, T["ahead_days"])
    cot, last_entry = [], None
    for prev, row in zip(mm, mm[1:]):
        known = cot_known(row[0]) if since <= row[0] < WEEKLY_BEFORE else None
        signal = (row[1] - row[2]) - (prev[1] - prev[2])
        e = bisect.bisect_right(dates, known) + T["entry_lag"] - 1 if known else len(dates)
        if e >= len(dates) or (last_entry and (dt.date.fromisoformat(dates[e]) - dt.date.fromisoformat(last_entry)).days < T["ahead_days"]):
            continue
        rose = move(known)
        if signal and rose is not None:
            cot.append((signal > 0, rose, row[0]))
            last_entry = dates[e]
    named = {"cot_managed_money": cot}
    for name, series, change, lag in (("real_yield_20d", real10, lambda a, b: b - a, T["real_yield_lag"]),
                                      ("dollar_20d", dxy, lambda a, b: b / a - 1, T["entry_lag"])):
        ds = [d for d in sorted(series) if d >= since]
        named[name] = obs = []
        for i in range(T["sessions"], len(ds), T["sessions"]):
            signal, rose = change(series[ds[i - T["sessions"]]], series[ds[i]]), move(ds[i], lag)
            if signal and rose is not None:
                obs.append((signal > 0, rose, ds[i]))
    return named


def run(data, prices):
    """جدول النتائج: لكل متغير العدد ونسبة صعود الذهب والدقة المتوازنة ونطاقها والنصفان والحكم."""
    mac = data.get("macro") or {}
    named = observations((data.get("cot_disagg") or {}).get("mm") or [], dict(mac.get("real10") or []), dict(mac.get("dxy") or []),
                         dict(prices.get("daily") or []))
    out = F.direction_test(named, GATE_TEST["alpha"], GATE_TEST["min_n"])
    for v in out.values():
        v["verdict"] = SIDE[v["verdict"]]
    return out


if __name__ == "__main__":
    folder = sys.argv[1] if len(sys.argv) > 1 else "."
    load = lambda name: json.load(open(os.path.join(folder, name), encoding="utf-8"))
    json.dump(run(load("data.json"), load("prices.json")), sys.stdout, ensure_ascii=False, indent=1)
    print()
