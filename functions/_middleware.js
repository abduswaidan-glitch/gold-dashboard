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

// البيانات لا تُنشر ملفاتٍ ثابتة (حد 500 نشر شهريًا في الخطة المجانية): بعد نجاح الدخول تُجلب من المستودع الخاص gold-data
// عبر GitHub API بتوكن قراءة فقط (DATA_READ_TOKEN). قائمة بيضاء حرفية: أربعة مسارات بالضبط، والمسار المطلوب من GitHub
// يؤخذ من هذه القائمة لا من الطلب. أي مسار آخر (ومنه data/ كلها) يذهب إلى الأصول الثابتة. جسم خطأ GitHub لا يمر إلى المتصفح.
const DATA_REPO = 'abduswaidan-glitch/gold-data';
const DATA_FILES = new Map([
  ['/data.json', 'data.json'],
  ['/prices.json', 'prices.json'],
  ['/status.json', 'status.json'],
  ['/news.json', 'news.json'],
]);
// عناوين منصة الاقتصاد الكلي: كانت على النطاق نفسه في GitHub Pages، فتُمرَّر من الخادم كما هي (بلا توكن).
const MACRO_PATH = '/macro-platform/news.json';
const MACRO_URL = 'https://abduswaidan-glitch.github.io/macro-platform/news.json';
const JSON_HEADERS = { 'Content-Type': 'application/json; charset=utf-8', 'Cache-Control': 'private, no-store' };
// وسيط GEX (7 ديسمبر، الخيار أ بقرار صاحب المنصة): Cboe ترفض خوادم GitHub (403 منذ 19 نوفمبر)، فيجلب التشغيل الآلي ملف
// GLD من هنا. يسبق تسجيل الدخول لأن التشغيل لا يحمل كلمة المرور؛ يحميه سر منفصل GEX_RELAY_TOKEN (في Cloudflare وGitHub فقط،
// 32 حرفًا على الأقل). عنوان Cboe ثابت هنا، والطلب لا يختار منه شيئًا. سر غائب أو قصير أو خاطئ، أو مسار آخر: 404.
const GEX_PATH = '/relay/cboe-gld';
const GEX_URL = 'https://cdn.cboe.com/api/global/delayed_quotes/options/GLD.json';
const unavailable = () => new Response('Data temporarily unavailable', { status: 503, headers: { 'Content-Type': 'text/plain; charset=utf-8', 'Cache-Control': 'no-store' } });

async function relay(url, headers) {
  let r;
  try { r = await fetch(url, { headers }); } catch { return unavailable(); }
  if (!r.ok) {   // رمز الحالة وحده يمر للتشخيص، لا جسم الخطأ
    const u = unavailable();
    u.headers.set('X-Upstream-Status', String(r.status));
    return u;
  }
  return new Response(r.body, { status: 200, headers: JSON_HEADERS });
}

async function gexRelay(request, env) {
  const token = request.headers.get('X-Relay-Token');
  if (token === null) return null;   // طلب عادي: يمر إلى تسجيل الدخول
  const want = (env && env.GEX_RELAY_TOKEN) || '';
  const ok = want.length >= 32 && request.method === 'GET' && new URL(request.url).pathname === GEX_PATH && (await same(token, want));
  if (!ok) return new Response('Not found', { status: 404, headers: { 'Cache-Control': 'no-store' } });
  return relay(GEX_URL, { 'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64)', Accept: 'application/json' });
}

function dataResponse(request, env) {
  if (request.method !== 'GET' && request.method !== 'HEAD') return null;
  const path = new URL(request.url).pathname;
  const file = DATA_FILES.get(path);
  if (file) {
    const token = env.DATA_READ_TOKEN;
    if (!token) return unavailable();
    return relay(`https://api.github.com/repos/${DATA_REPO}/contents/${file}`, {
      Authorization: `Bearer ${token}`,
      Accept: 'application/vnd.github.raw+json',
      'X-GitHub-Api-Version': '2022-11-28',
      'User-Agent': 'gold-dashboard-pages',
    });
  }
  if (path === MACRO_PATH) return relay(MACRO_URL, { 'User-Agent': 'gold-dashboard-pages' });
  return null;
}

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
  const gex = await gexRelay(context.request, context.env);
  if (gex) return gex;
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
  const data = dataResponse(context.request, context.env);
  if (data) return data;
  const res = await context.next();
  const out = new Response(res.body, res);
  out.headers.set('Cache-Control', 'private, no-store');   // لا تحفظ الصفحة ولا بياناتها في أي ذاكرة وسيطة مشتركة
  return out;
}
