// node tests/middleware_test.mjs — يختبر functions/_middleware.js بلا Cloudflare (Node 18+ فيه crypto.subtle وResponse)
import { onRequest } from '../functions/_middleware.js';
import { readFileSync } from 'node:fs';
let fails = 0;
const check = (name, cond) => { if (!cond) { fails++; console.log('FAIL', name); } };
const U = 'tester', P = 'not-a-real-password:with:colons';
const req = (auth) => ({ headers: new Headers(auth ? { Authorization: auth } : {}) });
const basic = (u, p) => 'Basic ' + Buffer.from(`${u}:${p}`).toString('base64');
let reached = 0;
const ctx = (auth, env = { BASIC_USER: U, BASIC_PASS: P }) => ({
  env, request: req(auth),
  next: async () => { reached++; return new Response('page', { headers: { 'Content-Type': 'text/html' } }); },
});

let r = await onRequest(ctx(basic(U, P)));
check('correct credentials pass', r.status === 200 && (await r.text()) === 'page' && reached === 1);
check('private cache header', r.headers.get('Cache-Control') === 'private, no-store');
check('content type kept', r.headers.get('Content-Type') === 'text/html');

r = await onRequest(ctx('basic ' + btoa(`${U}:${P}`)));   // RFC 7617: اسم المخطط لا يحسّ بحالة الأحرف
check('lowercase scheme passes', r.status === 200);
const A = 'ذهب-٢٠٢٦';   // كلمة مرور فيها حروف عربية: المتصفح يرسلها UTF-8
r = await onRequest(ctx(basic(U, A), { BASIC_USER: U, BASIC_PASS: A }));
check('non-ASCII password passes', r.status === 200);
r = await onRequest(ctx('Basic ' + Buffer.from([0x74, 0x3a, 0xff, 0xfe]).toString('base64')));
check('invalid UTF-8 -> 401', r.status === 401);

for (const [name, auth] of [['no header', null], ['wrong password', basic(U, 'x')], ['wrong user', basic('x', P)],
    ['empty', basic('', '')], ['bearer', 'Bearer abc'], ['bad base64', 'Basic !!!'], ['no colon', 'Basic ' + btoa('abc')],
    ['password prefix', basic(U, P.slice(0, -1))], ['Basic alone', 'Basic '], ['atob throws', 'Basic a']]) {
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
// _routes.json: تسجيل الدخول أمام كل مسار. أي exclude يفتح ملفات (مثل /data/*) بلا كلمة مرور، فيفشل الاختبار
const routes = JSON.parse(readFileSync(new URL('../_routes.json', import.meta.url), 'utf-8'));
check('_routes.json version 1', routes.version === 1);
check('_routes.json includes every path', JSON.stringify(routes.include) === '["/*"]');
check('_routes.json excludes nothing', Array.isArray(routes.exclude) && routes.exclude.length === 0);
check('_routes.json has no other keys', Object.keys(routes).sort().join() === 'exclude,include,version');

console.log(`${fails} failure(s)`);
process.exit(fails ? 1 : 0);
