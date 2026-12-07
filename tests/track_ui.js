// اختبار «سجل أداء الانحياز» بعد الدليل 2.1: التقييم انتقل من العرض إلى المختبر، وحسابه وبياناته باقيان ليقرأهما.
// يُشغَّل محليًا (يحتاج Node وPlaywright):
//   python tests/test_track.py --fixtures /tmp/fx && node tests/track_ui.js /tmp/fx
// لكل ملف من ملفات الاختبار (سجلات حقيقية وصناعية قبل 13 نافذة وبعدها وبعد 26، وبمعدل تاريخي وبدونه وبالشكل القديم):
// 1) الواجهة عند 390 و1280 بكسل: لا أخطاء JS، ولا تمرير أفقي، ولا قسم للتقييم أو للانحياز أو للاحتمالات في الصفحة.
// 2) البيانات التي سيقرؤها المختبر سليمة في data.json: ملخص outlook_track بقواعد المادة 20 (لا متوسطات قبل 13 نافذة،
//    والمقارنة بالمعدل التاريخي فقط بنوافذ لها معدل تاريخي)، وتقييم فلتر الاتجاه (direction_filter.track) بحقوله.
// لا يكتب في المستودع شيئًا.
const {chromium} = require('playwright');
const {spawn} = require('child_process');
const path = require('path');
const fs = require('fs');

const ROOT = path.resolve(__dirname, '..');
const FX = path.resolve(process.argv[2] || '');
const PORT = 8771;
const CASES = ['real', 'n10', 'old', 'prelim', 'final', 'nobase', 'fewbase'];
const AVG = ['hit', 'brier', 'p_outcome'];
const fails = [];
const check = (ok, msg) => { console.log((ok ? 'PASS ' : 'FAIL ') + msg); if (!ok) fails.push(msg); };

function dataChecks(name, d) {
  const t = d.outlook_track, s = (t || {}).summary || {};
  check(!!t && Array.isArray(t.rows) && t.days === 14, `${name}: outlook_track kept for the lab (rows, 14-day horizon)`);
  if (name !== 'old') {
    const w = s.windows || 0, need = s.windows_prelim, fin = s.windows_final;
    check(need === 13 && fin === 26, `${name}: thresholds 13/26 unchanged (${need}/${fin})`);
    if (w < need) check(AVG.every(k => s[k] == null) && s.metrics_withheld === true, `${name}: no averages below 13 windows (${w})`);
    else check(AVG.every(k => s[k] != null), `${name}: descriptive averages present at ${w} windows`);
    if ((s.windows_base || 0) < need) check(s.brier_paired == null, `${name}: no base-rate comparison below 13 windows with a base rate (${s.windows_base})`);
    else check(s.brier_base != null && s.brier_paired != null, `${name}: base-rate comparison present at ${s.windows_base} windows`);
  }
  const ft = (d.direction_filter || {}).track || {};
  check(['since', 'scored', 'cover', 'levels'].every(k => k in ft), `${name}: direction_filter.track kept for the lab`);
}

(async () => {
  if (!fs.existsSync(path.join(FX, 'data_real.json'))) { console.error('run: python tests/test_track.py --fixtures DIR first'); process.exit(2); }
  for (const name of CASES) dataChecks(name, JSON.parse(fs.readFileSync(path.join(FX, `data_${name}.json`), 'utf8')));
  const srv = spawn('python3', ['-m', 'http.server', String(PORT), '--bind', '127.0.0.1', '--directory', ROOT], {stdio: 'ignore'});
  await new Promise(r => setTimeout(r, 800));
  const b = await chromium.launch();
  try {
    for (const name of CASES) {
      for (const width of [390, 1280]) {
        const p = await b.newPage({viewport: {width, height: 900}});
        const errs = []; p.on('pageerror', e => errs.push(e.message));
        await p.route('**/data.json*', r => r.fulfill({path: path.join(FX, `data_${name}.json`), contentType: 'application/json'}));
        await p.goto(`http://127.0.0.1:${PORT}/index.html?weekend=0#ai`);
        await p.waitForSelector('section.dfilter, .ai-intro', {timeout: 10000}).catch(() => {});
        const r = await p.evaluate(() => ({
          left: document.querySelectorAll('section.track, section.ai-outlook, .ol-scn, .abc').length,
          text: document.body.innerText,
          over: document.documentElement.scrollWidth - innerWidth}));
        const tag = `${name} @${width}`;
        check(errs.length === 0, `${tag}: no JS errors ${errs.length ? errs[0] : ''}`);
        check(r.over <= 0, `${tag}: no horizontal overflow (${r.over})`);
        check(r.left === 0, `${tag}: no track-record, bias or scenario section (${r.left})`);
        check(!/سجل أداء الانحياز|متوسط Brier|النوافذ المستقلة|التقييم اليومي/.test(r.text), `${tag}: no scoring text on the page`);
        await p.close();
      }
    }
  } finally {
    await b.close();
    srv.kill();
  }
  console.log(`\n${fails.length} failure(s)`);
  process.exit(fails.length ? 1 : 0);
})();
