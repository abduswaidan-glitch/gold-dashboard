// node tests/middleware_test.mjs — يختبر functions/_middleware.js بلا Cloudflare (Node 18+ فيه crypto.subtle وResponse)
import { onRequest } from '../functions/_middleware.js';
import { readFileSync } from 'node:fs';
let fails = 0;
const check = (name, cond) => { if (!cond) { fails++; console.log('FAIL', name); } };
const U = 'tester', P = 'not-a-real-password:with:colons';
const req = (auth) => ({ headers: new Headers(auth ? { Authorization: auth } : {}) });
const basic = (u, p) => 'Basic ' + Buffer.from(`${u}:${p}`).toString('base64');
let reached = 0;
let clock = 0;   // ثوانٍ وهمية لاختبار انتهاء القفل
const fakeKV = () => {
  const m = new Map();
  return {
    m,
    async get(k) { const e = m.get(k); if (!e) return null; if (e.until <= clock) { m.delete(k); return null; } return e.v; },
    async put(k, v, o = {}) { if (!(o.expirationTtl >= 60)) throw new Error('expirationTtl < 60'); m.set(k, { v, until: clock + o.expirationTtl }); },
    async delete(k) { m.delete(k); },
  };
};
let KV = fakeKV();
const ctx = (auth, env = { BASIC_USER: U, BASIC_PASS: P, AUTH_KV: KV }, ip = '203.0.113.7') => ({
  env, request: { headers: new Headers({ ...(auth ? { Authorization: auth } : {}), 'CF-Connecting-IP': ip }) },
  next: async () => { reached++; return new Response('page', { headers: { 'Content-Type': 'text/html' } }); },
});

let r = await onRequest(ctx(basic(U, P)));
check('correct credentials pass', r.status === 200 && (await r.text()) === 'page' && reached === 1);
check('private cache header', r.headers.get('Cache-Control') === 'private, no-store');
check('content type kept', r.headers.get('Content-Type') === 'text/html');

r = await onRequest(ctx('basic ' + btoa(`${U}:${P}`)));   // RFC 7617: اسم المخطط لا يحسّ بحالة الأحرف
check('lowercase scheme passes', r.status === 200);
const A = 'ذهب-٢٠٢٦';   // كلمة مرور فيها حروف عربية: المتصفح يرسلها UTF-8
r = await onRequest(ctx(basic(U, A), { BASIC_USER: U, BASIC_PASS: A, AUTH_KV: KV }));
check('non-ASCII password passes', r.status === 200);
r = await onRequest(ctx('Basic ' + Buffer.from([0x74, 0x3a, 0xff, 0xfe]).toString('base64')));
check('invalid UTF-8 -> 401', r.status === 401);

for (const [name, auth] of [['no header', null], ['wrong password', basic(U, 'x')], ['wrong user', basic('x', P)],
    ['empty', basic('', '')], ['bearer', 'Bearer abc'], ['bad base64', 'Basic !!!'], ['no colon', 'Basic ' + btoa('abc')],
    ['password prefix', basic(U, P.slice(0, -1))], ['Basic alone', 'Basic '], ['atob throws', 'Basic a']]) {
  KV = fakeKV();
  const n = reached;
  r = await onRequest(ctx(auth));
  check(`${name} -> 401`, r.status === 401 && reached === n);
  check(`${name} -> challenge`, (r.headers.get('WWW-Authenticate') || '').startsWith('Basic realm='));
  check(`${name} -> body has no secret`, !(await r.text()).includes(P));
}
for (const env of [{}, { BASIC_USER: U }, { BASIC_PASS: P }, { BASIC_USER: '', BASIC_PASS: '' }, null]) {
  const n = reached;
  r = await onRequest(ctx(basic(U, P), env));
  check(`missing secrets ${JSON.stringify(env)} -> 503 closed`, r.status === 503 && reached === n);
}
// حد المحاولات: 5 أخطاء من العنوان نفسه تقفل الدخول منه 900 ثانية، حتى بكلمة المرور الصحيحة
KV = fakeKV(); clock = 0;
for (let k = 1; k <= 5; k++) { r = await onRequest(ctx(basic(U, 'wrong' + k))); check(`fail ${k} -> 401`, r.status === 401); }
check('counter at 5', KV.m.get('fail:203.0.113.7')?.v === '5');
let n0 = reached;
r = await onRequest(ctx(basic(U, P)));
check('6th try locked even with right password -> 429', r.status === 429 && reached === n0);
check('429 has Retry-After', r.headers.get('Retry-After') === '900');
check('429 body has no secret', !(await r.text()).includes(P));
r = await onRequest(ctx(basic(U, P), undefined, '198.51.100.9'));
check('other IP not locked', r.status === 200);
clock = 901;
r = await onRequest(ctx(basic(U, P)));
check('lock expires after 900 s', r.status === 200);
// نجاح يصفّر العدّاد
KV = fakeKV(); clock = 0;
for (let k = 1; k <= 4; k++) await onRequest(ctx(basic(U, 'x')));
r = await onRequest(ctx(basic(U, P)));
check('success after 4 fails passes', r.status === 200);
check('success clears counter', !KV.m.has('fail:203.0.113.7'));
for (let k = 1; k <= 4; k++) await onRequest(ctx(basic(U, 'x')));
r = await onRequest(ctx(basic(U, P)));
check('4 more fails after reset still pass', r.status === 200);
// طلب بلا اعتماد (أول تحميل في المتصفح) لا يُحسب محاولة
KV = fakeKV();
for (let k = 1; k <= 8; k++) await onRequest(ctx(null));
check('challenges without credentials do not count', !KV.m.has('fail:203.0.113.7'));
// فتح القفل يدويًا = حذف المفتاح
KV = fakeKV(); clock = 0;
for (let k = 1; k <= 5; k++) await onRequest(ctx(basic(U, 'x')));
await KV.delete('fail:203.0.113.7');
r = await onRequest(ctx(basic(U, P)));
check('manual unlock by deleting the key', r.status === 200);
// طلب بلا عنوان IP يُرفض بلا عدّ، وطلب بلا اعتماد لا يقرأ العدّاد
KV = fakeKV(); let reads = 0; const g = KV.get.bind(KV); KV.get = async (k) => { reads++; return g(k); };
r = await onRequest(ctx(null));
check('no credentials -> no KV read', r.status === 401 && reads === 0);
n0 = reached;
r = await onRequest({ env: { BASIC_USER: U, BASIC_PASS: P, AUTH_KV: KV }, request: { headers: new Headers({ Authorization: basic(U, P) }) }, next: async () => { reached++; return new Response('x'); } });
check('no CF-Connecting-IP -> 400, not counted', r.status === 400 && reached === n0 && KV.m.size === 0);
// بلا ربط KV يُغلق الموقع
n0 = reached;
r = await onRequest(ctx(basic(U, P), { BASIC_USER: U, BASIC_PASS: P }));
check('missing AUTH_KV -> 503 closed', r.status === 503 && reached === n0);

// البيانات من gold-data (الدليل 1.4): قائمة بيضاء حرفية بعد نجاح الدخول، والتوكن لا يظهر في أي رد
const TOKEN = 'github_pat_TEST_TOKEN_must_not_leak';
const realFetch = globalThis.fetch;
let calls = [];
let ghReply = () => new Response('{"ok":1}', { status: 200, headers: { 'Content-Type': 'application/vnd.github.raw', 'X-GitHub-Request-Id': 'abc' } });
globalThis.fetch = async (url, init = {}) => { calls.push({ url: String(url), headers: init.headers || {} }); return ghReply(String(url)); };
const dctx = (path, { method = 'GET', env = { BASIC_USER: U, BASIC_PASS: P, AUTH_KV: fakeKV(), DATA_READ_TOKEN: TOKEN }, auth = basic(U, P) } = {}) => ({
  env, request: { method, url: 'https://gold.pages.dev' + path, headers: new Headers({ ...(auth ? { Authorization: auth } : {}), 'CF-Connecting-IP': '198.51.100.9' }) },
  next: async () => { reached++; return new Response('static', { headers: { 'Content-Type': 'text/html' } }); },
});
const GH = 'https://api.github.com/repos/abduswaidan-glitch/gold-data/contents/';
for (const f of ['data.json', 'prices.json', 'status.json', 'news.json']) {
  calls = []; n0 = reached;
  r = await onRequest(dctx('/' + f + '?t=1733390000000'));
  const body = await r.text();
  check(`${f}: served from gold-data`, r.status === 200 && body === '{"ok":1}' && reached === n0);
  check(`${f}: exact GitHub URL`, calls.length === 1 && calls[0].url === GH + f);
  check(`${f}: raw media type and token header`, calls[0].headers.Accept === 'application/vnd.github.raw+json' && calls[0].headers.Authorization === `Bearer ${TOKEN}`);
  check(`${f}: JSON content type, no-store`, r.headers.get('Content-Type') === 'application/json; charset=utf-8' && r.headers.get('Cache-Control') === 'private, no-store');
  check(`${f}: GitHub headers not passed on`, r.headers.get('X-GitHub-Request-Id') === null);
}
// مسارات خارج القائمة: لا طلب إلى GitHub، وتذهب إلى الأصول الثابتة. «/../data.json» و«/%2e%2e/data.json» يطبّعهما URL إلى /data.json
for (const p of ['/data/state.json', '/data/scorecard.json', '/data/', '/data.json/', '/DATA.JSON', '/data.json.bak', '/x/data.json',
    '/data%2Fstate.json', '/index.html', '/', '/macro-platform/other.json']) {
  calls = []; n0 = reached;
  r = await onRequest(dctx(p));
  check(`${p}: not fetched from GitHub`, calls.length === 0 && reached === n0 + 1 && (await r.text()) === 'static');
}
for (const p of ['/../data.json', '/%2e%2e/data.json', '/./data.json']) {
  calls = [];
  r = await onRequest(dctx(p));
  check(`${p}: normalised to /data.json only`, calls.length === 1 && calls[0].url === GH + 'data.json');
}
// بلا دخول ناجح: لا طلب إلى GitHub
calls = [];
r = await onRequest(dctx('/data.json', { auth: basic(U, 'wrong') }));
check('wrong password: data not fetched', r.status === 401 && calls.length === 0);
r = await onRequest(dctx('/data.json', { auth: null }));
check('no credentials: data not fetched', r.status === 401 && calls.length === 0);
// غير GET/HEAD لا يجلب البيانات
calls = [];
r = await onRequest(dctx('/data.json', { method: 'POST' }));
check('POST: not fetched', calls.length === 0);
// غياب التوكن، أو فشل GitHub، أو انقطاع الشبكة: 503 بنص ثابت، بلا جسم الخطأ ولا التوكن
calls = [];
r = await onRequest(dctx('/data.json', { env: { BASIC_USER: U, BASIC_PASS: P, AUTH_KV: fakeKV() } }));
check('missing DATA_READ_TOKEN -> 503, no request', r.status === 503 && calls.length === 0);
for (const [name, reply] of [['401', () => new Response(`{"message":"Bad credentials ${TOKEN}"}`, { status: 401 })],
    ['404', () => new Response('{"message":"Not Found"}', { status: 404 })],
    ['network', () => { throw new Error('boom ' + TOKEN); }]]) {
  ghReply = reply;
  r = await onRequest(dctx('/status.json'));
  const t = await r.text();
  check(`GitHub ${name} -> 503 fixed text`, r.status === 503 && t === 'Data temporarily unavailable' && r.headers.get('Cache-Control') === 'no-store');
  check(`GitHub ${name} -> token not in reply`, !t.includes(TOKEN) && ![...r.headers.values()].some((v) => v.includes(TOKEN)));
}
ghReply = () => new Response('{"items":[]}', { status: 200 });
// عناوين منصة الاقتصاد الكلي: من github.io، بلا توكن
calls = [];
r = await onRequest(dctx('/macro-platform/news.json?t=5'));
check('macro news relayed', r.status === 200 && calls.length === 1 && calls[0].url === 'https://abduswaidan-glitch.github.io/macro-platform/news.json');
check('macro news: no token sent', !JSON.stringify(calls[0].headers).includes(TOKEN));
// وسيط GEX (7 ديسمبر): بسر X-Relay-Token وحده، بلا كلمة مرور، لعنوان Cboe الثابت فقط
const RT = 'relay-token-for-tests-0123456789abcdef';
const gctx = (path, token, { env = { BASIC_USER: U, BASIC_PASS: P, AUTH_KV: fakeKV(), GEX_RELAY_TOKEN: RT }, method = 'GET' } = {}) => ({
  env, request: { method, url: 'https://gold.pages.dev' + path, headers: new Headers({ ...(token !== null ? { 'X-Relay-Token': token } : {}), 'CF-Connecting-IP': '198.51.100.9' }) },
  next: async () => { reached++; return new Response('static'); },
});
calls = []; ghReply = () => new Response('{"data":{}}', { status: 200 });
r = await onRequest(gctx('/relay/cboe-gld', RT));
check('relay: right token, no password -> 200', r.status === 200 && (await r.text()) === '{"data":{}}' && r.headers.get('Cache-Control') === 'private, no-store');
check('relay: fixed Cboe URL', calls.length === 1 && calls[0].url === 'https://cdn.cboe.com/api/global/delayed_quotes/options/GLD.json');
check('relay: token not forwarded', !JSON.stringify(calls[0].headers).includes(RT));
for (const [name, path, token, opt] of [['wrong token', '/relay/cboe-gld', RT + 'x', {}], ['empty token', '/relay/cboe-gld', '', {}],
    ['other path', '/data.json', RT, {}], ['path with query trick', '/relay/cboe-gld/../data.json', RT, {}], ['POST', '/relay/cboe-gld', RT, { method: 'POST' }],
    ['secret missing', '/relay/cboe-gld', RT, { env: { BASIC_USER: U, BASIC_PASS: P, AUTH_KV: fakeKV() } }],
    ['secret too short', '/relay/cboe-gld', 'short', { env: { BASIC_USER: U, BASIC_PASS: P, AUTH_KV: fakeKV(), GEX_RELAY_TOKEN: 'short' } }]]) {
  calls = []; const n = reached;
  r = await onRequest(gctx(path, token, opt));
  check(`relay ${name} -> 404, nothing fetched`, r.status === 404 && calls.length === 0 && reached === n);
}
r = await onRequest(gctx('/relay/cboe-gld', null));
check('relay path without token -> login challenge', r.status === 401);
ghReply = () => new Response('<html>blocked</html>', { status: 403 });
r = await onRequest(gctx('/relay/cboe-gld', RT));
const gt = await r.text();
check('relay: Cboe 403 -> 503 with status only', r.status === 503 && r.headers.get('X-Upstream-Status') === '403' && !gt.includes('blocked'));
globalThis.fetch = realFetch;

// _routes.json: تسجيل الدخول أمام كل مسار. أي exclude يفتح ملفات (مثل /data/*) بلا كلمة مرور، فيفشل الاختبار
const routes = JSON.parse(readFileSync(new URL('../_routes.json', import.meta.url), 'utf-8'));
check('_routes.json version 1', routes.version === 1);
check('_routes.json includes every path', JSON.stringify(routes.include) === '["/*"]');
check('_routes.json excludes nothing', Array.isArray(routes.exclude) && routes.exclude.length === 0);
check('_routes.json has no other keys', Object.keys(routes).sort().join() === 'exclude,include,version');

console.log(`${fails} failure(s)`);
process.exit(fails ? 1 : 0);
