// تسجيل الدخول أمام كل صفحة وملف في Cloudflare Pages (المرحلة 1، من 4 ديسمبر).
// الاسم وكلمة المرور من أسرار المشروع في Cloudflare فقط (BASIC_USER وBASIC_PASS): لا يُكتبان في أي ملف.
// إن غاب أحدهما يُغلق الموقع (503) بدل أن يُفتح بلا حماية.
const REALM = 'gold';
// حد المحاولات (قرار صاحب المنصة 4 ديسمبر: 5): بعد 5 محاولات خاطئة من العنوان نفسه يُقفل الدخول منه LOCK_SECONDS،
// حتى بكلمة المرور الصحيحة. العدّاد في Workers KV (ربط AUTH_KV) لأن قواعد WAF المجانية لا تغطي *.pages.dev
// ولا تعدّ الردود الفاشلة وحدها. KV متسق في النهاية (نحو 60 ثانية بين المواقع)، فالحد تقريبي لا دقيق.
// فتح القفل يدويًا: حذف المفتاح fail:<IP> من AUTH_KV (لا يحتاج كلمة المرور).
const MAX_FAILS = 5;
const LOCK_SECONDS = 900;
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
  const kv = context.env.AUTH_KV;
  if (!kv) {   // بلا عدّاد يصير التخمين بلا حد: يُغلق الموقع كما يُغلق حين تغيب كلمة المرور
    return new Response('Site locked: attempt counter is not configured', { status: 503, headers: { 'Cache-Control': 'no-store' } });
  }
  const header = context.request.headers.get('Authorization');
  if (!header) return deny();   // أول طلب من المتصفح بلا اعتماد: تحدٍّ فقط، لا يُحسب ولا يقرأ العدّاد
  const ip = context.request.headers.get('CF-Connecting-IP');
  // طلبات الحافة تحمل العنوان دائمًا؛ طلب بلا عنوان يُرفض بلا عدّ بدل عدّاد مشترك للجميع
  if (!ip) return new Response('Bad request', { status: 400, headers: { 'Cache-Control': 'no-store' } });
  const key = 'fail:' + ip;
  const fails = parseInt((await kv.get(key)) || '0', 10) || 0;
  if (fails >= MAX_FAILS) {
    return new Response('Too many failed attempts. Try again later.', {
      status: 429, headers: { 'Retry-After': String(LOCK_SECONDS), 'Cache-Control': 'no-store' },
    });
  }
  const cred = parse(header);
  // كلا الفحصين يُحسبان دائمًا: الزمن لا يكشف أيهما أخطأ
  const ok = cred && (await same(cred[0], user)) & (await same(cred[1], pass));
  if (!ok) {
    await kv.put(key, String(fails + 1), { expirationTtl: LOCK_SECONDS });
    return deny();
  }
  if (fails) await kv.delete(key);   // دخول ناجح يصفّر العدّاد
  const res = await context.next();
  const out = new Response(res.body, res);
  out.headers.set('Cache-Control', 'private, no-store');   // لا تحفظ الصفحة ولا بياناتها في أي ذاكرة وسيطة مشتركة
  return out;
}
