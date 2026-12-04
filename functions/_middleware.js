// تسجيل الدخول أمام كل صفحة وملف في Cloudflare Pages (المرحلة 1، من 4 ديسمبر).
// الاسم وكلمة المرور من أسرار المشروع في Cloudflare فقط (BASIC_USER وBASIC_PASS): لا يُكتبان في أي ملف.
// إن غاب أحدهما يُغلق الموقع (503) بدل أن يُفتح بلا حماية.
const REALM = 'gold';
const enc = new TextEncoder();

async function digest(s) {
  return new Uint8Array(await crypto.subtle.digest('SHA-256', enc.encode(s)));
}

// مقارنة بزمن ثابت: يُقارن ملخّصا SHA-256 بايتًا بايتًا دون خروج مبكر، فلا يكشف الزمن طول التطابق
async function same(a, b) {
  const [x, y] = await Promise.all([digest(a), digest(b)]);
  let d = 0;
  for (let i = 0; i < x.length; i++) d |= x[i] ^ y[i];
  return d === 0;
}

function parse(header) {
  const m = /^Basic\s+([A-Za-z0-9+/=]+)$/i.exec(header || '');
  if (!m) return null;
  let raw;
  // atob يعطي بايتات؛ المتصفح يرسل UTF-8 (charset في التحدي)، فتُفك بايتاته كي تمر كلمة مرور فيها حروف عربية
  try { raw = new TextDecoder('utf-8', { fatal: true }).decode(Uint8Array.from(atob(m[1]), (c) => c.charCodeAt(0))); }
  catch { return null; }
  const i = raw.indexOf(':');
  return i < 0 ? null : [raw.slice(0, i), raw.slice(i + 1)];
}

const deny = () => new Response('Authentication required', {
  status: 401,
  headers: { 'WWW-Authenticate': `Basic realm="${REALM}", charset="UTF-8"`, 'Cache-Control': 'no-store' },
});

export async function onRequest(context) {
  const { BASIC_USER: user, BASIC_PASS: pass } = context.env || {};
  if (!user || !pass) {
    return new Response('Site locked: credentials are not configured', { status: 503, headers: { 'Cache-Control': 'no-store' } });
  }
  const cred = parse(context.request.headers.get('Authorization'));
  // كلا الفحصين يُحسبان دائمًا: الزمن لا يكشف أيهما أخطأ
  const ok = cred && (await same(cred[0], user)) & (await same(cred[1], pass));
  if (!ok) return deny();
  const res = await context.next();
  const out = new Response(res.body, res);
  out.headers.set('Cache-Control', 'private, no-store');   // لا تحفظ الصفحة ولا بياناتها في أي ذاكرة وسيطة مشتركة
  return out;
}
