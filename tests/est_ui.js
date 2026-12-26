// اختبار واجهة الحزمة الظاهرة (الدليل 2.1 البند 9، المادة 11) ببيانات اصطناعية من tests/test_estimates.py، بلا شبكة.
// يُشغَّل محليًا (يحتاج Node وPlaywright):
//   python tests/test_estimates.py --fixtures /tmp/efx && node tests/est_ui.js /tmp/efx
// عند 390 و1280 بكسل:
// 1) كل تقدير بجانب رقمه الرسمي في تبويبه (العائد الحقيقي في «العوائد والدولار»، وCOT في «إشارات COT»، وWGC في
//    «صناديق ETF» ← عالميًا، والبنوك المركزية في تبويبها): شارة نوعه، وآخر رقم رسمي وتاريخه وعمره، ودقة الاتجاه مع n.
// 2) الارتباطات: جدول 20/60/250 جلسة، وعتبة الدلالة، و«الارتباط ليس سببية»، بلا قراءة «الطبيعي» أو «الملاذ».
// 3) بلا data.estimates: التبويبات تعمل بلا أخطاء ولا بطاقة تقدير.
// 4) لا أخطاء JS ولا تمرير أفقي، ولا اسم لحزمتي النموذج في الصفحة.
const {chromium} = require('playwright');
const {spawn} = require('child_process');
const path = require('path');
const fs = require('fs');

const ROOT = path.resolve(__dirname, '..');
const FX = path.resolve(process.argv[2] || '');
const PORT = 8774;
const fails = [];
const check = (ok, msg) => { console.log((ok ? 'PASS ' : 'FAIL ') + msg); if (!ok) fails.push(msg); };
const TABS = [['macro', ['real_yield', 'correlations', 'explained_20d', 'metals_breadth']], ['signals', ['cot_managed_money']],
  ['etf', ['wgc_global_etf_flows']], ['cb', ['central_banks']]];
const TAG = {estimate: 'تقدير', base_rate: 'معدل تاريخي، لا تقدير', measurement: 'قياس'};

async function open(b, file, width, tab){
  const p = await b.newPage({viewport: {width, height: 900}});
  const errs = []; p.on('pageerror', e => errs.push(e.message));
  await p.route('**/data.json*', r => r.fulfill({path: path.join(FX, file), contentType: 'application/json'}));
  await p.goto(`http://127.0.0.1:${PORT}/index.html?weekend=0`);
  await p.waitForSelector(`#tabs [data-v="${tab}"]`, {timeout: 10000});
  await p.click(`#tabs [data-v="${tab}"]`); await p.waitForTimeout(150);
  if (tab === 'etf'){ const w = await p.$('[data-act="etffund"][data-v="WGC"]'); if (w){ await w.click(); await p.waitForTimeout(150); } }
  return {p, errs};
}

(async () => {
  if (!fs.existsSync(path.join(FX, 'est.json'))) { console.error('run: python tests/test_estimates.py --fixtures DIR first'); process.exit(2); }
  const est = JSON.parse(fs.readFileSync(path.join(FX, 'est.json'), 'utf8'));
  const srv = spawn('python3', ['-m', 'http.server', String(PORT), '--bind', '127.0.0.1', '--directory', ROOT], {stdio: 'ignore'});
  await new Promise(r => setTimeout(r, 800));
  const b = await chromium.launch();
  try {
    for (const width of [390, 1280]) {
      for (const [tab, keys] of TABS) {
        let {p, errs} = await open(b, 'data_est.json', width, tab), tag = `${tab} @${width}`;
        const r = await p.evaluate(keys => ({over: document.documentElement.scrollWidth - innerWidth, text: document.body.innerText,
          cards: keys.map(k => { const c = document.querySelector(`.est[data-est="${k}"]`);
            return c ? {k, text: c.innerText, tags: [...c.querySelectorAll('.est-tag')].map(t => t.dataset.kind),
              acc: (c.querySelector('.est-acc') || {}).innerText || ''} : {k, missing: true}; })}), keys);
        check(errs.length === 0, `${tag}: no JS errors ${errs[0] || ''}`);
        check(r.over <= 0, `${tag}: no horizontal overflow (${r.over})`);
        check(!/hidden_correlations|hidden_nowcasts|PRIVATE/.test(r.text), `${tag}: no model pack name or instruction on the page`);
        for (const c of r.cards) {
          const src = c.k in (est.nowcasts || {}) ? est.nowcasts[c.k] : est[c.k];
          check(!c.missing, `${tag}: ${c.k} shown in its tab`);
          if (c.missing) continue;
          if (src.kind !== 'estimate' || src.status === 'display_only') check(c.tags.includes(src.kind) && c.text.includes(TAG[src.kind]), `${tag}: ${c.k} carries its label «${TAG[src.kind]}»`);
          if (src.kind === 'estimate') {
            if (src.status !== 'display_only' && src.status !== 'judge_eligible') {   // بوابة الأهلية (المرحلة 0): لا رقم ولا دقة، بل السبب
              check(/الرقم المقدَّر لا يُعرض/.test(c.text) && !c.acc && !c.tags.includes('estimate'), `${tag}: ${c.k} withheld with its reason, no number and no accuracy`);
              check(/عمره/.test(c.text), `${tag}: ${c.k} still shows the official figure and its age`);
              continue;
            }
            check(new RegExp(`n=${src.accuracy.n}\\b`).test(c.acc) && /دقة الاتجاه المقيسة/.test(c.acc)
              && (src.accuracy.out_of_sample ? /خارج العينة/ : /داخل العينة/).test(c.acc),
              `${tag}: ${c.k} shows its measured accuracy with n=${src.accuracy.n} and sample type`);
            check(/عمره/.test(c.text), `${tag}: ${c.k} shows the age of the last official figure`);
            check(!/(^|[^\d])([3-9]|10) يومًا/.test(c.text), `${tag}: ${c.k} counts days in correct Arabic (3-10 أيام)`);
            check(/يحل محله/.test(c.text), `${tag}: ${c.k} says the official figure replaces it`);
          }
        }
        if (tab === 'macro' && width === 390) {
          const got = await p.evaluate(() => [0, 1, 2, 3, 10, 11, 99, 100, 102, 103, 110, 111, 200].map(n => daysAr(n)).concat([1, 2].map(n => daysAr(n, true))));
          const want = ['أقل من يوم', 'يوم واحد', 'يومان', '3 أيام', '10 أيام', '11 يومًا', '99 يومًا', '100 يوم', '102 يوم', '103 أيام', '110 أيام', '111 يومًا', '200 يوم', 'يوم', 'يومين'];
          check(JSON.stringify(got) === JSON.stringify(want), `daysAr counts days in correct Arabic (${got.join('، ')})`);
        }
        if (tab === 'macro') {
          check(/الارتباط ليس سببية/.test(r.text) && /عتبة الدلالة/.test(r.text), `${tag}: correlations with threshold and «correlation is not causation»`);
          check(!/\(الطبيعي\)|سلوك الملاذ|بيعًا للسيولة|انفصال: يتحركان/.test(r.text), `${tag}: old causal readings of the correlation are gone`);
          check(!/القيمة العادلة/.test(r.text), `${tag}: the explained share is not called fair value`);
        }
        await p.close();
        ({p, errs} = await open(b, 'data_noest.json', width, tab)); tag = `${tab} no estimates @${width}`;
        const n = await p.evaluate(() => document.querySelectorAll('.est').length);
        check(errs.length === 0 && n === 0, `${tag}: tab works without data.estimates (${n} cards) ${errs[0] || ''}`);
        await p.close();
      }
    }
    // صورة للمراجعة (2.3)
    for (const [tab, w] of [['macro', 390], ['signals', 1280]]) {
      const {p} = await open(b, 'data_est.json', w, tab);
      const el = await p.$('.est'); if (el) await el.screenshot({path: path.join(FX, `est_${tab}_${w}.png`)});
      await p.close();
    }
  } finally {
    await b.close();
    srv.kill();
  }
  console.log(`\n${fails.length} failure(s)`);
  process.exit(fails.length ? 1 : 0);
})();
