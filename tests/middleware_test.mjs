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

// _routes.json: تسجيل الدخول أمام كل مسار. أي exclude يفتح ملفات (مثل /data/*) بلا كلمة مرور، فيفشل الاختبار
const routes = JSON.parse(readFileSync(new URL('../_routes.json', import.meta.url), 'utf-8'));
check('_routes.json version 1', routes.version === 1);
check('_routes.json includes every path', JSON.stringify(routes.include) === '["/*"]');
check('_routes.json excludes nothing', Array.isArray(routes.exclude) && routes.exclude.length === 0);
check('_routes.json has no other keys', Object.keys(routes).sort().join() === 'exclude,include,version');

console.log(`${fails} failure(s)`);
process.exit(fails ? 1 : 0);
