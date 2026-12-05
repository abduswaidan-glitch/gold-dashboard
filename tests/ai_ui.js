// اختبار واجهة التقرير الذكي بالصيغة الجديدة (الدليل 3.2) ببيانات وهمية من ai_pipeline، بلا شبكة وبلا طلب مدفوع.
// يُشغَّل محليًا (يحتاج Node وPlaywright):
//   python tests/test_ai_pipeline.py --fixtures /tmp/afx && node tests/ai_ui.js /tmp/afx
// عند 390 و1280 بكسل:
// 1) new: الكتل الثمانية بترتيب الدليل (الحالة، الخلاصة، ما تغيّر، التدقيق، المحركات مرتبة، الأحداث، الأدوات، المصادر)،
//    ونص كل كتلة كما ملأه الكود حرفيًا، ولا عبارة أخرجها الدليل 2.1 في الصفحة كلها، ولا أخطاء JS ولا تمرير أفقي.
// 2) kept: آخر تشغيل فشل في الفحوص ← إشارة في الصفحة، ويبقى آخر تقرير سليم معروضًا.
// 3) hostile: نص ورابط عدائيان لا ينفّذان شيئًا (الهروب وsafeUrl).
// 4) mixed: التقارير القديمة تُعرض بطريقتها بلا قسم انحياز أو احتمالات (4e88c89)، والجديدة بالصيغة الجديدة.
// لا يكتب في المستودع شيئًا.
const {chromium} = require('playwright');
const {spawn} = require('child_process');
const path = require('path');
const fs = require('fs');

const ROOT = path.resolve(__dirname, '..');
const FX = path.resolve(process.argv[2] || '');
const PORT = 8773;
const fails = [];
const check = (ok, msg) => { console.log((ok ? 'PASS ' : 'FAIL ') + msg); if (!ok) fails.push(msg); };
// مرآة GONE في tests/platform_ui.js وGONE_TEXT في ai_pipeline.py
const GONE = /Aligned positive|Rented calm|Whip inside positive|Aligned negative|تخميد|تضخيم|مخمَّد|مضخَّم|Gamma موجبة|Gamma سالبة|Call Wall مقاومة|Put Wall دعم|نظام GEX لم يُختبر|مناطق التجمّع|سلّم المراحل|وصف لا ميزة|POC الجلسة السابقة|VAH الجلسة السابقة|VAL الجلسة السابقة|POC الأسبوع السابق|Single prints|أعلى الجلسة السابقة|أدنى الجلسة السابقة|أعلى الأسبوع السابق|أدنى الأسبوع السابق|خريطة المستويات|سجل أداء الانحياز|متوسط Brier|النوافذ المستقلة|التقييم اليومي|جلسة مقيَّمة|لُمست \d+ مرة|الاحتمالات الثلاثة|السيناريوهات A وB وC|ما يقلب الانحياز|الانحياز:|ميل صعودي|ميل هبوطي|لم يُختبر|قيد الاختبار|ليست ميزة مختبرة/;
const ORDER = ['ai-status', 'ai-line', 'ai-changed', 'ai-audit', 'ai-drivers', 'ai-events', 'ai-tools', 'ai-sources'];

async function open(b, name, width) {
  const p = await b.newPage({viewport: {width, height: 900}});
  const errs = []; p.on('pageerror', e => errs.push(e.message));
  await p.route('**/data.json*', r => r.fulfill({path: path.join(FX, `data_ai_${name}.json`), contentType: 'application/json'}));
  await p.goto(`http://127.0.0.1:${PORT}/index.html?weekend=0#ai`);
  await p.waitForSelector('#tabs [data-v="ai"]', {timeout: 10000});
  await p.click('#tabs [data-v="ai"]'); await p.waitForTimeout(200);
  return {p, errs};
}

(async () => {
  if (!fs.existsSync(path.join(FX, 'page_new.json'))) { console.error('run: python tests/test_ai_pipeline.py --fixtures DIR first'); process.exit(2); }
  const page = JSON.parse(fs.readFileSync(path.join(FX, 'page_new.json'), 'utf8'));
  const srv = spawn('python3', ['-m', 'http.server', String(PORT), '--bind', '127.0.0.1', '--directory', ROOT], {stdio: 'ignore'});
  await new Promise(r => setTimeout(r, 800));
  const b = await chromium.launch();
  try {
    for (const width of [390, 1280]) {
      // 1) new
      let {p, errs} = await open(b, 'new', width);
      let tag = `new @${width}`;
      const r = await p.evaluate(ORDER => {
        const s = document.querySelector('section.ai-page');
        const txt = sel => [...document.querySelectorAll(sel)].map(x => x.textContent.trim());
        return {has: !!s, text: document.body.innerText, over: document.documentElement.scrollWidth - innerWidth,
          order: s ? [...s.querySelectorAll(ORDER.map(c => '.' + c).join(','))].map(x => ORDER.find(c => x.classList.contains(c))) : [],
          line: txt('section.ai-page .ai-line')[0] || '', changed: txt('.ai-changed li'), audit: txt('.ai-audit li'),
          drivers: txt('.ai-drivers ol > li'), events: txt('.ai-events li'), tools: txt('.ai-tools li'),
          sources: [...document.querySelectorAll('.ai-sources li a')].map(a => a.href), grades: txt('.ai-sources .ev-tier'),
          status: txt('.ai-status')[0] || '', old: document.querySelectorAll('article.ai-report').length};
      }, ORDER);
      check(errs.length === 0, `${tag}: no JS errors ${errs.length ? errs[0] : ''}`);
      check(r.over <= 0, `${tag}: no horizontal overflow (${r.over})`);
      check(r.has && r.old === 0, `${tag}: new report rendered by the new view, not the old one`);
      check(JSON.stringify(r.order) === JSON.stringify(ORDER), `${tag}: the eight blocks in runbook 3.2 order (${r.order.join(' > ')})`);
      check(r.line === page.summary, `${tag}: summary line exactly as filled by the code`);
      for (const k of ['changed', 'audit', 'drivers', 'events', 'tools'])
        check(JSON.stringify(r[k]) === JSON.stringify(page[k]), `${tag}: ${k} exactly as filled by the code (${r[k].length})`);
      check(JSON.stringify(r.sources) === JSON.stringify(page.sources.map(s => s.url)), `${tag}: sources links (${r.sources.length})`);
      check(r.grades.length === page.sources.length, `${tag}: each source shows its grade`);
      check(/اجتاز فحوص الكود/.test(r.status) && /Claude Opus 5\.5/.test(r.status), `${tag}: status bar has model and checks`);
      check(!GONE.test(r.text), `${tag}: no claim removed by runbook 2.1 anywhere on the page ${(r.text.match(GONE) || [''])[0]}`);
      check(!r.text.includes(page.status.fingerprint), `${tag}: internal fingerprint not shown`);
      check(/MA200/.test(r.text) && /σ/.test(r.text), `${tag}: direction filter kept under the report`);
      await p.close();

      // 2) kept
      ({p, errs} = await open(b, 'kept', width)); tag = `kept @${width}`;
      const k = await p.evaluate(() => ({warn: [...document.querySelectorAll('p.warn')].map(x => x.textContent).join(' '),
        has: !!document.querySelector('section.ai-page')}));
      check(errs.length === 0 && /لم يجتز الفحوص/.test(k.warn) && /آخر تقرير سليم/.test(k.warn) && k.has,
        `${tag}: failed run flagged and the last good report stays`);
      await p.close();

      // 3) hostile
      ({p, errs} = await open(b, 'hostile', width)); tag = `hostile @${width}`;
      const h = await p.evaluate(() => ({xss: window.__xss, scripts: document.querySelectorAll('section.ai-page script, section.ai-page img').length,
        js: [...document.querySelectorAll('a[href]')].filter(a => /^javascript:/i.test(a.getAttribute('href'))).length}));
      check(errs.length === 0 && h.xss === undefined && h.scripts === 0 && h.js === 0, `${tag}: text and links escaped (xss=${h.xss}, tags=${h.scripts}, js links=${h.js})`);
      await p.close();

      // 4) mixed
      ({p, errs} = await open(b, 'mixed', width)); tag = `mixed @${width}`;
      const first = await p.evaluate(() => !!document.querySelector('section.ai-page'));
      const chips = await p.$$('.ai-dates [data-act="aidate"]');
      await chips[chips.length - 1].click(); await p.waitForTimeout(150);
      const oldv = await p.evaluate(() => ({old: !!document.querySelector('article.ai-report'), neu: !!document.querySelector('section.ai-page'),
        left: document.querySelectorAll('section.ai-outlook, section.track, .ol-scn, .abc').length}));
      check(errs.length === 0 && first && oldv.old && !oldv.neu, `${tag}: latest uses the new view, an older report keeps the old view`);
      // كما في 4e88c89: لا قسم انحياز ولا احتمالات ولا سيناريوهات في عرض التقرير القديم. نص التقارير القديمة نفسه ينتظر قرار عبدو (F22)
      check(oldv.left === 0, `${tag}: old view has no bias, probability or scenario section (${oldv.left})`);
      await p.close();
    }
  } finally {
    await b.close();
    srv.kill();
  }
  console.log(`\n${fails.length} failure(s)`);
  process.exit(fails.length ? 1 : 0);
})();
