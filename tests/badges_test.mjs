// node tests/badges_test.mjs — شارات الحداثة وعدّاد الموعد ورأس الصفحة في index.html، بلا متصفح (المرحلة 1 من «الرصد المبكر»).
// يقتطع الدوال من الصفحة نفسها ويشغّلها بساعة وهمية: عمر بيانات IMF من آخر الشهر، وحد 13F، والعدّ بالعربية،
// وتوقف العطلة الأسبوعية كما في run_loop.sh (السبت 06:00 بتوقيت فيينا حتى منتصف ليل الأحد).
import { readFileSync } from 'node:fs';
import vm from 'node:vm';
const html = readFileSync(new URL('../index.html', import.meta.url), 'utf8');
function grab(name) {
  let i = html.indexOf(`function ${name}(`);
  if (i >= 0) {                                    // دالة: حتى القوس الذي يغلق جسمها
    let d = 0, j = html.indexOf('{', html.indexOf(')', i));
    for (; j < html.length; j++) { if (html[j] === '{') d++; else if (html[j] === '}' && --d === 0) break; }
    return html.slice(i, j + 1);
  }
  i = html.indexOf(`const ${name} = `);
  if (i < 0) throw new Error('not found in index.html: ' + name);
  return html.slice(i, html.indexOf('\n', i)).replace(/^const /, 'var ');
}
let fails = 0;
const check = (name, cond, got) => { if (!cond) { fails++; console.log('FAIL', name, got === undefined ? '' : JSON.stringify(got)); } };
const ctx = vm.createContext({ location: { search: '' }, URLSearchParams, Intl });
vm.runInContext(['toDate', 'daysAr', 'monthEnd', 'fresh', 'hoursAr', 'untilText', 'weekendPause', 'HOL_MKT', 'holidayNotice'].map(grab).join('\n'), ctx);
const at = iso => vm.runInContext(`Date.now = () => ${Date.parse(iso)}`, ctx);
const run = code => vm.runInContext(code, ctx);

// عمر البيانات الشهرية من آخر يوم في الشهر
check('monthEnd', JSON.stringify(run(`['2026-09-01','2026-02-01','2024-02-01','2026-12-01'].map(monthEnd)`)) === '["2026-09-30","2026-02-28","2024-02-29","2026-12-31"]');
at('2026-12-26T12:00:00Z');
check('IMF: October data on 26 Dec is on time when aged from month end', run(`fresh(monthEnd('2026-10-01'), 80)`).includes('fresh ok'));
check('IMF: the same month aged from its first day was the false alarm', run(`fresh('2026-10-01', 80)`).includes('fresh stale'));
check('IMF: a month really late is flagged', run(`fresh(monthEnd('2026-08-01'), 80)`).includes('fresh stale'));
at('2026-12-12T12:00:00Z');
check('13F: the June quarter is on time in mid December (limit 185 days)', run(`fresh('2026-06-30', 185)`).includes('fresh ok'));
at('2027-01-05T12:00:00Z');
check('13F: flagged once past 185 days', run(`fresh('2026-06-30', 185)`).includes('fresh stale'));
check('fresh: no date, no badge', run(`fresh('', 6)`) === '');

// العدّ بالعربية
check('hoursAr', run(`[1,2,3,10,11,23].map(hoursAr).join('|')`) === 'ساعة|ساعتين|3 ساعات|10 ساعات|11 ساعة|23 ساعة', run(`[1,2,3,10,11,23].map(hoursAr)`));
at('2026-12-26T12:00:00Z');
const until = ms => run(`untilText(Date.now() + ${ms})`);
check('countdown: under an hour is not "in an hour"', until(20 * 6e4) === 'بعد أقل من ساعة', until(20 * 6e4));
check('countdown: 2 hours', until(2 * 36e5 + 6e4) === 'بعد ساعتين', until(2 * 36e5 + 6e4));
check('countdown: 6 days 10 hours', until((6 * 24 + 10) * 36e5 + 6e4) === 'بعد 6 أيام و10 ساعات', until((6 * 24 + 10) * 36e5 + 6e4));
check('countdown: exactly 2 days has no zero hours', until(48 * 36e5 + 6e4) === 'بعد يومين', until(48 * 36e5 + 6e4));
check('countdown: due now', until(-1).startsWith('متوقع الآن'));

// توقف العطلة: فيينا = UTC+1 شتاءً وUTC+2 صيفًا
const paused = (chk, now) => run(`weekendPause('${chk}', ${Date.parse(now)})`);
const LAST = '2026-12-26T04:37:00Z';                                             // السبت 05:37 فيينا: آخر فحص قبل التوقف
check('weekend: Saturday noon after the 05:37 check is a planned pause', paused(LAST, '2026-12-26T11:00:00Z') === true);
check('weekend: Sunday night still paused', paused(LAST, '2026-12-27T22:00:00Z') === true);
check('weekend: Monday 00:30 Vienna, grace until the first check', paused(LAST, '2026-12-27T23:30:00Z') === true);
check('weekend: Monday 01:30 Vienna with no check is a real stop', paused(LAST, '2026-12-28T00:30:00Z') === false);
check('weekend: Saturday 01:00 Vienna the loop still runs, no pause yet', paused('2026-12-25T23:37:00Z', '2026-12-26T00:00:00Z') === false);
check('weekend: a loop that died before the pause is not hidden', paused('2026-12-26T02:37:00Z', '2026-12-26T11:00:00Z') === false);
const DST = '2026-10-24T03:37:00Z';                                              // السبت 05:37 فيينا (UTC+2)، والتوقيت يتغير فجر الأحد
check('weekend: the autumn clock change does not show a false stop', ['2026-10-25T01:30:00Z', '2026-10-25T12:00:00Z', '2026-10-25T22:30:00Z'].every(t => paused(DST, t) === true));
check('weekend: the spring clock change does not show a false stop', ['2027-03-28T02:30:00Z', '2027-03-28T20:00:00Z'].every(t => paused('2027-03-27T04:37:00Z', t) === true));
check('weekend: last check on Thursday is a real stop', paused('2026-12-24T12:00:00Z', '2026-12-26T11:00:00Z') === false);
check('weekend: a weekday is never a pause', paused('2026-12-23T04:37:00Z', '2026-12-23T11:00:00Z') === false);
check('weekend: summer time (UTC+2)', paused('2026-07-11T03:37:00Z', '2026-07-11T10:00:00Z') === true && paused('2026-07-11T03:37:00Z', '2026-07-12T23:30:00Z') === false);
ctx.location.search = '?weekend=0';
check('weekend: ?weekend=0 switches it off', paused(LAST, '2026-12-26T11:00:00Z') === false);
ctx.location.search = '?weekend=1';
check('weekend: ?weekend=1 forces it', paused(LAST, '2026-12-23T11:00:00Z') === true);

// الصين من SAFE: الأشهر الأحدث من آخر شهر في IMF فقط، وسلسلة IMF نفسها لا تُمس
vm.runInContext('var last = a => a[a.length - 1]; var DATA;\n' + grab('chinaSafe'), ctx);
const safe = (imf, s) => run(`DATA = {countries: {CHN: ${JSON.stringify(imf)}}, china_safe: {series: ${JSON.stringify(s)}}}; JSON.stringify([chinaSafe(), DATA.countries.CHN.length])`);
const S3 = [['2026-09-01', 2409], ['2026-10-01', 2435], ['2026-11-01', 2455]];
check('SAFE: only the month IMF does not have yet is returned, and IMF\'s series is left as it is', safe(S3.slice(0, 2), S3) === JSON.stringify([[S3[2]], 2]), safe(S3.slice(0, 2), S3));
check('SAFE: once IMF has the month, nothing is added', safe([['2026-10-01', 2435], ['2026-11-01', 2456]], S3) === '[[],2]');
check('SAFE: no SAFE data or no Chinese series gives nothing', run(`DATA = {countries: {}}; JSON.stringify(chinaSafe())`) === '[]' && run(`DATA = {countries: {CHN: [['2026-10-01', 1]]}}; JSON.stringify(chinaSafe())`) === '[]');

// تبويب «الرصد المبكر» (المرحلة 2): عمر آخر فترة والعدّ التنازلي في ساعة المصادر
vm.runInContext(['clkAge', 'clkLeft'].map(grab).join('\n'), ctx);
at('2026-12-26T12:00:00Z');
check('clock: a month is aged from its last day, whether written 2026-11 or 2026-11-01 in a monthly source',
  run(`[clkAge('2026-11', 'monthly'), clkAge('2026-11-01', 'monthly'), clkAge('2026-11-01', 'daily'), clkAge('2026-12-24', 'daily'), clkAge(null, 'daily')]`).join() === '26,26,55,2,',
  run(`[clkAge('2026-11', 'monthly'), clkAge('2026-11-01', 'monthly'), clkAge('2026-11-01', 'daily'), clkAge('2026-12-24', 'daily'), clkAge(null, 'daily')]`));
check('clock: a source with a release schedule counts down to the release', run(`clkLeft({next_expected: '2026-12-30T20:30:00+00:00', max_age_days: null}, 5)`) === 'الإصدار القادم بعد 4 أيام و8 ساعات',
  run(`clkLeft({next_expected: '2026-12-30T20:30:00+00:00', max_age_days: null}, 5)`));
check('clock: otherwise it counts down to the age limit', run(`clkLeft({max_age_days: 6}, 2)`) === 'بقي 4 أيام على حد التأخر' && run(`clkLeft({max_age_days: 6}, 6)`) === 'بقي أقل من يوم على حد التأخر',
  run(`clkLeft({max_age_days: 6}, 2)`));
check('clock: past the limit says by how much', run(`clkLeft({max_age_days: 6}, 8)`) === 'تجاوز حد التأخر بـيومين', run(`clkLeft({max_age_days: 6}, 8)`));
check('clock: no schedule and no limit, no countdown', run(`clkLeft({max_age_days: null}, 3)`) === '—' && run(`clkLeft({max_age_days: 6}, null)`) === '—');
// المعيار م2-1 وم2-2 على نص الصفحة: التبويب الجديد لا يطلب شيئًا ولا يقرأ رقم التقدير إلا عبر بطاقات البوابة
const early = html.slice(html.indexOf('early-signals tab (phase 2'), html.indexOf('const TABS = () => ['));
check('early tab: found', early.length > 2000);
check('early tab: makes no request and reads no status file', !/fetch\(|XMLHttpRequest|STATUS\b|PRICES\b/.test(early));
check('early tab: never reads an estimate value itself; only the gated cards do', !/\.estimate\b|\.estimates\b(?!\s*\|\|)|\.value\b/.test(early.replace(/DATA\.estimates/g, '')));
check('clock: a period that is not a date has no age instead of crashing the tab', run(`[clkAge('2026-Q3', 'quarterly'), clkAge('n/a', 'daily')]`).join() === ',');
// يشغّل السجل الحي وسجل الإصابة أنفسهما بسلسلة محجوبة: لا رقم يكشف التقدير (التقدير 2.07، الخطأ 3.0 bp، المفاجأة 0.6σ)
const block = html.slice(html.indexOf('const EST_SER = {'), html.indexOf('/* the central-bank card is a base rate')).replace(/^const /gm, 'var ');
vm.runInContext(`var bd = x => String(x), esc = x => String(x), estDay = d => String(d), nf0 = new Intl.NumberFormat('en'), nf1 = new Intl.NumberFormat('en', {minimumFractionDigits: 1, maximumFractionDigits: 1}),
  nf2 = new Intl.NumberFormat('en', {minimumFractionDigits: 2, maximumFractionDigits: 2});\n` + ['sg', 'EST', 'estShown'].map(grab).join('\n') + '\n' + block, ctx);
const rec = `{real_yield: {'2s': {n: 1, mae: 0.03, mae_no_change: 0.05, direction_hits: 1, direction_n: 1, last: [{target: '2026-12-22', actual: 2.10, error: 0.03, baseline_error: 0.05, surprise: 0.6, direction_ok: true}]}},
  wgc_global_etf_flows: {'1m': {n: 1, mae: 0.4, mae_no_change: 0.9, direction_hits: 0, direction_n: 1, last: [{target: '2026-11', actual: -1.2, error: -0.4, baseline_error: -0.9, surprise: -1.1, direction_ok: false}]}}}`;
const shown = st => run(`DATA = {estimate_record: ${rec}, estimates: {nowcasts: {real_yield: {status: '${st}'}, wgc_global_etf_flows: {status: 'display_only'}}}}; estRec('real_yield') + earlyHits()`);
const held = shown('research'), open = shown('display_only');
const ryRows = t => t.split('<tr>').filter(r => r.includes('العائد الحقيقي')).join('') + t.slice(0, t.indexOf('<div'));
check('withheld: no error, average error, estimate or surprise of the series anywhere', !/3\.0 bp|5\.0 bp|2\.07|0\.6σ/.test(ryRows(held)) && (ryRows(held).match(/محجوب/g) || []).length >= 4, ryRows(held));
check('withheld: the official figure, the count and the direction stay', ryRows(held).includes('2.10%') && ryRows(held).includes('عدد التقييمات 1') && ryRows(held).includes('أصاب'));
check('shown: the same series shows its estimate, error, surprise and average error', ['2.07%', '+3.0 bp', '+0.6σ', '3.0 bp', '5.0 bp'].every(s => ryRows(open).includes(s)), ryRows(open));
check('hit log: a negative flow reads −$1.2bn, and an estimate above the official figure has a negative error', held.includes('−$1.2bn') && held.includes('−$0.4bn') && held.includes('−$0.8bn') && held.includes('−1.1σ'), held.slice(-900));
check('hit log: newest target first across series', held.indexOf('2026-12-22') < held.indexOf('2026-11') && held.indexOf('2026-12-22') > 0);
// متانة مستويات GEX (المرحلة 7): العدد «12 من 13»، وعبارة «ليست احتمالًا»، والحكم الثلاثي
vm.runInContext('var nf2 = new Intl.NumberFormat("en", {maximumFractionDigits: 2});\n' + ['esc', 'GX_TEST', 'GX_ST', 'gxRobust'].map(grab).join('\n'), ctx);
const gx = run(`gxRobust({tol: 0.01, top5: 0.4217, missing_oi: 7100, lost_oi: 0,
  call: {level: 356, held: 12, of: 13, failed: ['top1'], status: 'fragile'}, put: {level: 344, held: 13, of: 13, failed: [], status: 'stable'},
  zero: {level: 349.61, held: 5, of: 7, failed: ['iv+20', '<b>x'], status: 'unknown'}})`);
const gxRow = name => gx.split('<tr>').find(r => r.includes(name)) || '';
check('gex robustness: the count reads «12 من 13» and says it is not a probability', gxRow('Call Wall').includes('12 من 13') && gx.includes('ليست احتمالًا'), gxRow('Call Wall'));
check('gex robustness: fragile, stable and unknown each read as such', gxRow('Call Wall').includes('هش') && gxRow('Call Wall').includes('إسقاط أكبر Strike') && gxRow('Put Wall').includes('ثابت') && gxRow('Zero Gamma').includes('غير معروف'));
check('gex robustness: an unknown test key is escaped, concentration and missing interest show', gx.includes('&lt;b&gt;x') && !gx.includes('<b>x') && gx.includes('42.17%') && gx.includes('7,100'));
check('gex robustness: a level only the unpriced contracts could hold reads unknown with no count', (() => { const t = run(`gxRobust({tol: 0.01, call: {level: null, held: 0, of: 0, failed: [], status: 'unknown'}, put: null, zero: null})`).split('<tr>').find(r => r.includes('Call Wall')) || ''; return t.includes('غير معروف') && !t.includes('0 من 0') && !t.includes('NaN'); })());
check('gex robustness: no robustness data, no block; a missing level, no row', run(`gxRobust(null)`) === '' && !run(`gxRobust({tol: 0.01, call: null, put: null, zero: null})`).includes('<tr><td>'));
check('record: nothing scored yet says so with the series name', run(`DATA = {}; estRec('cot_managed_money')`).includes('Managed Money') && run(`DATA = {}; earlyHits()`).includes('لا تقييمات بعد'));

// القوة المتبقية للذهب (المرحلة 5): موسومة «مؤشر»، وR² بجانب الرقم، ونتيجة الاختبار بعددها ونطاقها ونصفيها، وبلا إسناد لجهة
vm.runInContext('var nf0 = new Intl.NumberFormat("en", {maximumFractionDigits: 0}), fDay = new Intl.DateTimeFormat("en-CA", {timeZone: "UTC"}), bd = s => String(s), sg = v => v > 0 ? "+" : v < 0 ? "-" : "";\n'
  + ['EST_TAG', 'estTag', 'sPCT', 'RESID_VERDICT', 'residHTML'].map(grab).join('\n'), ctx);
const rs = run(`DATA = {residual_strength: {kind: 'indicator', as_of: '2026-12-24', fit_sessions: 120, r2: 0.31, r2_range_60d: [0.22, 0.41],
  sums: {'5': {gold_pct: 1.2, explained_pct: 0.4, residual_pct: 0.8}, '20': {gold_pct: 3.1, explained_pct: 1.0, residual_pct: 2.1}, '60': {gold_pct: 9, explained_pct: 2.5, residual_pct: 6.5}},
  betas: {real_yield: -7.9, dollar: -0.52}, betas_range_60d: {real_yield: [-9.1, -6.2], dollar: [-0.7, -0.4]},
  test: {ahead_days: 14, alpha: 0.05, windows: {'20': {n: 190, since: '2018-09-20', until: '2026-11-25', verdict: 'none', gold_up_rate: 0.61, balanced_accuracy: 0.52, ci95: [0.45, 0.59], halves: [0.5, 0.54], p: 0.6, p_holm: 1},
    '60': {n: 3, verdict: 'none', why: 'too_few'}}}}}; residHTML()`);
check('residual: tagged as an indicator, not an estimate', rs.includes('data-kind="indicator">مؤشر<') && !rs.includes('>تقدير<'), rs.slice(0, 200));
check('residual: R2 and its range beside the numbers, three windows', rs.includes('R² = 0.31') && rs.includes('0.22 – 0.41') && rs.includes('+0.8%') && rs.includes('+2.1%') && rs.includes('+6.5%'));
check('residual: the test shows verdict, count, interval and both halves', rs.includes('لم يثبت شيء') && rs.includes('>190<') && rs.includes('<td>61%</td><td>52%</td>') && rs.includes('45% إلى 59%') && rs.includes('50% · 54%'));
check('residual: a window with too few observations shows its count and no number', /60 جلسة<\/td><td><b>لم يثبت شيء<\/b><\/td>\s*<td>3<\/td><td>—<\/td><td>—<\/td><td>—<\/td><td>—<\/td>/.test(rs), rs.split('<tbody>')[2]);
check('residual: the sample period, the drift inside the unexplained part, and that the verdict is recomputed', rs.includes('2018-09-20') && rs.includes('2026-11-25') && rs.includes('ميل الذهب الثابت') && rs.includes('قد يتغير'));
check('residual: states its limits and names no actor', rs.includes('لا ينسبه إلى أي جهة') && !/البنوك|الصين|مركزي|ملاذ|آسيو/.test(rs));
check('residual: no data, no card; an unknown verdict is escaped', run(`DATA = {}; residHTML()`) === '' &&
  run(`DATA = {residual_strength: {kind: 'indicator', as_of: '2026-12-24', r2: 0.1, sums: {}, test: {windows: {'20': {n: 1, verdict: '<b>'}}}}}; residHTML()`).includes('&lt;b&gt;'));

// شريط العطلة الرسمية: لكل سوق تاريخ اليوم في منطقته الزمنية؛ عطلة اليوم، أو عطلة في يوم العمل التالي
const HOL = {nyse: ['2026-12-25', '2027-01-01', '2027-01-18'], us_bank: ['2026-12-25', '2027-01-01', '2027-01-18'], uk_bank: ['2026-12-25', '2026-12-28', '2027-01-01']};
const notice = (now, hol = HOL) => JSON.stringify(run(`holidayNotice(${JSON.stringify(hol)}, ${Date.parse(now)})`));
check('holiday: the day before, all three markets are announced for the 25th', notice('2026-12-24T15:00:00Z') === '{"today":[],"next":[["2026-12-25",["nyse","us_bank","uk_bank"]]]}', notice('2026-12-24T15:00:00Z'));
check('holiday: on the day all three are closed, and London is closed again on Monday', notice('2026-12-25T15:00:00Z') === '{"today":["nyse","us_bank","uk_bank"],"next":[["2026-12-28",["uk_bank"]]]}', notice('2026-12-25T15:00:00Z'));
check('holiday: the weekend before a Monday holiday still announces it', notice('2026-12-27T12:00:00Z') === '{"today":[],"next":[["2026-12-28",["uk_bank"]]]}', notice('2026-12-27T12:00:00Z'));
check('holiday: London closed, New York open', notice('2026-12-28T15:00:00Z') === '{"today":["uk_bank"],"next":[]}', notice('2026-12-28T15:00:00Z'));
check('holiday: an ordinary day shows nothing', notice('2026-12-29T15:00:00Z') === '{"today":[],"next":[]}', notice('2026-12-29T15:00:00Z'));
check('holiday: each market by its own clock (03:00 UTC on 1 January is still 31 December in New York)', notice('2027-01-01T03:00:00Z') === '{"today":["uk_bank"],"next":[["2027-01-01",["nyse","us_bank"]]]}', notice('2027-01-01T03:00:00Z'));
check('holiday: the Friday before a Monday holiday', notice('2027-01-15T15:00:00Z') === '{"today":[],"next":[["2027-01-18",["nyse","us_bank"]]]}', notice('2027-01-15T15:00:00Z'));
check('holiday: no list in the data, no strip', run(`JSON.stringify(holidayNotice(undefined, ${Date.parse('2026-12-25T15:00:00Z')}))`) === '{"today":[],"next":[]}');

console.log(`\n${fails} failure(s)`);
process.exit(fails ? 1 : 0);
