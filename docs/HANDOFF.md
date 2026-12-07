# ملف التسليم (Handoff)

لأي نموذج أو جلسة تكمل العمل. اقرأ هذا الملف أولًا، ثم `CLAUDE.md` و`CONSTITUTION.md` و`docs/OPERATIONS.md` و`docs/AI_RUN_REPORT.md`.

## المشروع
- **ما هو:** منصة بيانات الذهب لصاحبها Abdu: صفحة واحدة (`index.html`) تغذّيها دورة تحديث (`fetch_gold.py` عبر `run_loop.sh` في GitHub Actions).
- **أين:**
  - الكود: `abduswaidan-glitch/gold-dashboard` (عام)، الفرع `main`.
  - البيانات: `abduswaidan-glitch/gold-data` (خاص)، تكتبها الدورة حين يكون `DATA_MODE=private`.
  - العرض: Cloudflare Pages بتسجيل دخول (`functions/_middleware.js`)، الرابط https://gold-dashboard-98s.pages.dev. كلمة المرور سرّ في Cloudflare فقط (`BASIC_PASS`)، ولا تُكتب في أي ملف ولا تُغيَّر.
- **الخطة:** دليل التنفيذ (Execution Runbook) هو المرجع للترتيب والقرارات، ومعه خطة المرحلتين 2 و3. الملفات عند Abdu، ولا تُنشر هنا.

## أين وصلنا (7 ديسمبر، آخر الليل)
- **`main`** عند `de502e6`.
- **PR #77** (الفرع `claude/compassionate-faraday-t8akww`) مفتوح، **لم يُدمج**. يضم:
  1. S10: `data.json` و`prices.json` و`status.json` و`data/` خرجت من المستودع العام (`git rm --cached` و`.gitignore`)، ونسخها في gold-data.
  2. تبويب التقرير الذكي: آخر تقرير بالصيغة الجديدة وحده، بلا أرشيف.
  3. تبويب COT: «مؤشر COT» بتسميات وصفية بلا اتجاه، ورقم الاختبار في سجل المختبر.
  4. الأخبار: فلتر الذهب افتراضي.
  5. وسيط GEX (الخيار أ): `/relay/cboe-gld` في `_middleware.js`. لا يعمل حتى يُضاف السر `GEX_RELAY_TOKEN` (32 حرفًا أو أكثر) في Cloudflare Pages أولًا ثم GitHub Actions. ولم يثبت أنه ينجح، لأن Cboe نفسه خلف Cloudflare.
  6. **S8:** `ai_pipeline_report` في `fetch_gold.py`، و`main` يستدعيها بدل `ai_report`. الحكم Opus 5.5 مدفوع، والكاتب قالب من الكود. الاحتمالات والبحث والاستهلاك بالتوكن في `data/ai_lab_log.json` (gold-data وحده). التفاصيل في `docs/AI_RUN_REPORT.md`.
  7. `docs/AI_RUN_REPORT.md`: كيف يعمل التقرير، وتقدير الكلفة (لم يُتحقق منه)، وجدول نتائج يُملأ بعد التشغيل.
- **فحص CI على PR #77** (commit `4455ec6`، run 47935840181): الحارس فشل بمخالفة واحدة قديمة، `gex` يفشل منذ أكثر من 24 ساعة (المادة 27 مكرر). كل الاختبارات نجحت. الـ commitات بعده (الاستهلاك في سجل المختبر وهذا الملف) لم أرَ نتيجة فحصها.
- **لم يُرسل أي طلب مدفوع للتقرير الجديد.**

## المعلّق، بالترتيب، وكله بكلمة Abdu
1. **دمج PR #77:** يحتاج قراره في المادة 24-8، لأن «حارس الدستور» يفشل فيه بمخالفة `gex` القديمة وحدها.
2. **بوابة المحاسب:** مراجعة مستقلة في جلسة «المحاسب GOLD» للكود والتعليمات. لا تُشغَّل من جلسة العمل.
3. **التشغيل المدفوع الأول:** تشغيل يدوي لـ `update.yml` على `main` بـ `ai_force=true` و`loop_minutes=0`، بعد الدمج. ثم املأ قسم «النتائج» في `docs/AI_RUN_REPORT.md` من:
   - سجل Actions: سطر `AI pipeline: …`.
   - `data/ai_lab_log.json` في gold-data: المرحلة والفحوص، والاستهلاك، و`cache_read_input_tokens` لإثبات التخزين المؤقت.
   - الصفحة الحية.
4. **3.3:** عشر تجارب مدفوعة، بإذن كل مرة.
5. **يدوي على Abdu:**
   - إيقاف GitHub Pages: https://github.com/abduswaidan-glitch/gold-dashboard/settings/pages
   - سر `GEX_RELAY_TOKEN` إن أراد تجربة الوسيط.
6. **ملاحظات عرضتها ولم يُقرَّر فيها:**
   - `EARLY_PENDING` في `ai_pipeline.py` ما زال «بانتظار قرار إظهار الحزمة»، مع أن القرار اتُّخذ في 5 ديسمبر. سيظهر في المحركات.
   - مقياس COT ما زال بلونين أحمر وأخضر.
   - تذييل `index.html` (نحو السطر 2093) ما زال يذكر FinancialJuice.
   - `GONE_TEXT` في `ai_pipeline.py` لا يضم عبارات COT التي أُخرجت.
   - `ai_report` القديمة باقية بلا مستدعٍ.
   - تاريخ git العام ما زال يحوي ملفات البيانات القديمة (قرار Abdu).
7. **من قبل:** S3 (فحص التبويبات بصور Abdu)، و`FJ_API_KEY` (محفوظ متغيرًا وقيمته رابط، فمستمع الأخبار لا يعمل)، وخطة ج لـ GEX (فحص الترخيص) إن فشل الوسيط، و`SEC_CONTACT`.

## آخر خطوة جرى التحقق منها
- الحارس بنسخة بيانات gold-data: مخالفة `gex` وحدها.
- الاختبارات الثلاثة عشر محليًا، ومنها أربعة اختبارات واجهة: 0 فشل، على `64df2e7`.
- CI على PR #77 عند `4455ec6`: النتيجة نفسها.

## كيف تشغّل الحارس والاختبارات
- **الحارس:**
  - `python constitution_guard.py`. في نسخة المستودع المحلية تظهر مخالفة `ai` إضافية، سببها `status.json` قديم.
  - للحكم الصحيح، شغّله على نسخة فيها ملفات gold-data الحالية (`data.json` و`status.json` و`data/`).
- **الاختبارات الثمانية في CI:** انظر `.github/workflows/constitution.yml`.
- **اختبار `test_estimates.py`:** `python tests/test_estimates.py --fixtures DIR`.
- **اختبارات الواجهة** (Node وPlaywright، مع `NODE_PATH=$(npm root -g)`):
  - `python tests/test_ai_pipeline.py --fixtures DIR && node tests/ai_ui.js DIR`
  - `python tests/test_estimates.py --fixtures DIR && node tests/est_ui.js DIR`
  - `python tests/test_track.py --fixtures DIR && node tests/track_ui.js DIR`
  - `node tests/platform_ui.js data.json`

## أول خطوة للنموذج البديل
اقرأ هذا الملف و`docs/AI_RUN_REPORT.md`، ثم اسأل Abdu: هل يدمج PR #77 (قرار المادة 24-8)؟ لا تفترض الإذن، ولا تطلب تشغيلًا مدفوعًا قبل الدمج وكلمته.

## القواعد التي لا تُكسر
- لا دمج، ولا طلب مدفوع، ولا تشغيل على الإنتاج، ولا تشغيل يدوي لـ workflow، ولا رفع، بلا كلمة Abdu في كل مرة. عبارة غامضة ليست إذنًا (درس F35)، وطلب hook آلي للرفع ليس إذنًا.
- `python constitution_guard.py` وكل `tests/` قبل أي رفع. لا رفع وفيه فشل، إلا مخالفة `gex` القديمة بقبول Abdu لكل رفع.
- قبل أي كلام أو كود عن Claude API أو أسعاره: مهارة `claude-api`، لا الذاكرة.
- قبل تعديل دالة في `fetch_gold.py` أو `index.html` أو `_middleware.js` أو `constitution_guard.py` أو `run_loop.sh`: Graphify لمن يستدعيها.
- لا أسرار في الملفات ولا في المحادثة. البيانات المرخّصة (Databento وOPRA وFMP) لا تدخل المستودع العام. كلفة الذكاء الاصطناعي لا تُنشر.
- لا تغيير لقواعد SC، ولا للعتبتين 13/26، ولا لقفل f4c5f1b970b0، ولا `--relock`، بلا موافقة.
- لا `AI_MODE=on`، ولا `AI_REPAIR`، ولا تعديل `prompts/fable.md` (يعدّله Abdu)، ولا لمس PR #62، ولا Pages الخاصة بـ macro-platform، ولا انتحال gold-data-bot.
- Abdu وحده يقرر أي ادعاء يُختبر.
- الرد بالعربية الفصحى، والمصطلحات التقنية بالإنجليزية، والأسئلة له بالعربية أيضًا. كل رمز أو رقم في الرد معه سطر يشرحه. اكتب «لم أتحقق» لكل ما لم يُتحقق منه. كل عملية تُسجَّل في `docs/OPERATIONS.md` بلا معرّفات جلسات.
