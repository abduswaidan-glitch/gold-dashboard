// اختبار واجهة «حقيقة تبقى، ادعاء يخرج» (الدليل 2.1) عند 390 و1280 بكسل. يُشغَّل محليًا (Node وPlaywright):
//   node tests/platform_ui.js [data.json]
// يخدم المستودع على منفذ محلي، ويفتح كل تبويب، ويثبت: لا أخطاء JS، ولا تمرير أفقي، والأرقام تبقى، والادعاءات غير
// المختبرة لا تظهر في أي تبويب. لا يكتب في المستودع شيئًا.
const {chromium} = require('playwright');
const {spawn} = require('child_process');
const path = require('path');

const ROOT = path.resolve(__dirname, '..');
const DATA = path.resolve(process.argv[2] || path.join(ROOT, 'data.json'));
const PORT = 8772;
const fails = [];
const check = (ok, msg) => { console.log((ok ? 'PASS ' : 'FAIL ') + msg); if (!ok) fails.push(msg); };

// ما يخرج من المنصة (الدليل 2.1): نص لا يجوز أن يظهر في أي تبويب
const GONE = [
  [/Aligned positive|Rented calm|Whip inside positive|Aligned negative/, 'GEX quadrant (Gamma regime)'],
  [/تخميد|تضخيم|مخمَّد|مضخَّم|Gamma موجبة|Gamma سالبة/, 'Gamma regime wording'],
  [/Call Wall مقاومة|Put Wall دعم/, 'GEX walls as support/resistance'],
  [/نظام GEX لم يُختبر/, 'untested GEX regime line'],
  [/مناطق التجمّع/, 'confluence zones'],
  [/سلّم المراحل|وصف لا ميزة/, 'MA stage ladder'],
  [/POC الجلسة السابقة|VAH الجلسة السابقة|VAL الجلسة السابقة|POC الأسبوع السابق|Single prints/, 'Volume Profile levels'],
  [/أعلى الجلسة السابقة|أدنى الجلسة السابقة|أعلى الأسبوع السابق|أدنى الأسبوع السابق/, 'prior highs/lows as levels'],
  [/خريطة المستويات/, 'level map'],
  [/سجل أداء الانحياز|متوسط Brier|النوافذ المستقلة/, 'bias track record'],
  [/التقييم اليومي|جلسة مقيَّمة|لُمست \d+ مرة/, 'daily filter scoring panel'],
  [/الاحتمالات الثلاثة|السيناريوهات A وB وC|ما يقلب الانحياز|الانحياز:|ميل صعودي|ميل هبوطي/, 'model bias, probabilities and scenarios'],
  [/لم يُختبر|قيد الاختبار|ليست ميزة مختبرة/, 'status tags for untested items'],
  [/إشارة إيجابية تاريخيًا|إشارة تحذيرية تاريخيًا|خطر التصحيح|احتمال ارتداد|يُقرأ عكسيًا|ينعكس السعر/, 'COT directional labels (7 Dec)'],
  [/(^|[^A-Za-z])Z[1-6]([^0-9A-Za-z]|$)/m, 'old AI report zone IDs (7 Dec)'],
];

(async () => {
  const srv = spawn('python3', ['-m', 'http.server', String(PORT), '--bind', '127.0.0.1', '--directory', ROOT], {stdio: 'ignore'});
  await new Promise(r => setTimeout(r, 800));
  const b = await chromium.launch();
  try {
    for (const width of [390, 1280]) {
      const p = await b.newPage({viewport: {width, height: 900}});
      const errs = []; p.on('pageerror', e => errs.push(e.message));
      await p.route('**/data.json*', r => r.fulfill({path: DATA, contentType: 'application/json'}));
      await p.goto(`http://127.0.0.1:${PORT}/index.html?weekend=0#ai`);
      await p.waitForSelector('#tabs [data-v]', {timeout: 10000});
      const tabs = await p.$$eval('#tabs [data-v]', xs => xs.map(x => x.dataset.v));
      const text = {};
      for (const t of tabs) {
        await p.click(`#tabs [data-v="${t}"]`);
        await p.waitForTimeout(150);
        // نص التقرير الذي يكتبه النموذج بيانات، وتعالجه المرحلة 3 (إعادة بناء التقرير)؛ هنا يُفحص ما تكتبه الصفحة نفسها
        text[t] = await p.evaluate(() => { const c = document.body.cloneNode(true);
          c.querySelectorAll('script, style, article.ai-report, details.ai-full, .ai-grid').forEach(x => x.remove()); return c.textContent; });
        const over = await p.evaluate(() => document.documentElement.scrollWidth - innerWidth);
        check(over <= 0, `@${width} ${t}: no horizontal overflow (${over})`);
      }
      const tag = `@${width}`;
      check(errs.length === 0, `${tag}: no JS errors ${errs.length ? errs[0] : ''}`);
      for (const [re, what] of GONE) {
        const hit = Object.entries(text).filter(([, v]) => re.test(v)).map(([k]) => k);
        check(!hit.length, `${tag}: no ${what}${hit.length ? ' (in ' + hit.join(', ') + ')' : ''}`);
      }
      // الحقائق تبقى: أرقام GEX
      const g = text.gex || '';
      check(/Call Wall/.test(g) && /Put Wall/.test(g) && /Zero Gamma/.test(g) && /Net GEX/.test(g), `${tag}: GEX numbers kept (Call/Put Wall, Zero Gamma, Net GEX)`);
      const a = text.ai || '';
      check(/MA200/.test(a) && /MA50/.test(a) && /σ/.test(a), `${tag}: MA200, MA50 and σ bands kept as numbers`);
      // البند 8: الميزة تُقارن بنسبة الصعود في كل الجلسات من العيّنة نفسها، مع n، لا بـ 50%
      await p.click('#tabs [data-v="ai"]'); await p.waitForTimeout(150);
      // البند 10: أقسام الانحياز وتقييمه غائبة من DOM (قسم الاحتمالات كان داخل مقال التقرير، فلا يكفيه فحص النص)
      const left = await p.$$eval('section.ai-outlook, section.track, .ol-scn, .abc', xs => xs.length);
      check(left === 0, `${tag}: no bias/probability/scenario or track-record section in the DOM (${left})`);
      const df = await p.evaluate(() => { const x = document.querySelector('section.dfilter'); return x ? x.textContent : ''; });
      if (/ميزة Long:/.test(df)) check(/ميزة Long: الجلسة التالية صعدت \d+٪ \(\d[\d,]*\) مقابل \d+٪ \(\d[\d,]*\) في كل الجلسات/.test(df), `${tag}: edge badge X% (n) vs base Y% (n)`);
      const st = (JSON.parse(require('fs').readFileSync(DATA, 'utf8')).direction_filter || {}).stats || {};
      if ((st.edge_eras || []).every(e => e.base_n)) check((df.match(/مقابل \d+% \(\d[\d,]*\) في كل جلسات الحقبة/g) || []).length === 2 * st.edge_eras.length, `${tag}: each era: rule vs all sessions of that era, both with n`);
      await p.close();
    }
  } finally {
    await b.close();
    srv.kill();
  }
  console.log(`\n${fails.length} failure(s)`);
  process.exit(fails.length ? 1 : 0);
})();
