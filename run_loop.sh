#!/usr/bin/env bash
# تشغيل حي: جدولة GitHub تُسقط أغلب التشغيلات (4-7 يوميًا بدل 48)، فكل تشغيل يبقى حيًا ويحدّث المنصة بنفسه
# عند الدقيقة 07 و37 من كل ساعة حتى LOOP_MINUTES، ثم يأتي التشغيل المجدول التالي فيكمل.
# متوقف من السبت 06:00 حتى الإثنين 00:00 بتوقيت فيينا (بعد التقاط إغلاق الجمعة وحيازات صناديقها).
# التشغيل اليدوي (Run workflow) لا يوقف الآلي: التشغيل الحي يلاحظه خلال دقيقة ويسلّمه الدور بعد آخر تحديث مكتمل،
# فيحدّث اليدوي فورًا ثم يستمر هو آليًا. AI_FORCE وFULL_REFRESH للتحديث الأول فقط.
# وضع البيانات الخاصة (الدليل 1.4): إن ضُبط DATA_REPO تُقرأ البيانات وتُحفظ في gold-data عبر data_sync.sh، ولا يُدفع شيء
# إلى هذا المستودع العام. بلا DATA_REPO يبقى السلوك القديم كما هو (الدفع إلى هذا المستودع).
set -u
SYNC="${SYNC:-$(dirname "$0")/data_sync.sh}"
[ -f "$SYNC" ] || SYNC="$PWD/data_sync.sh"
if [ -n "${DATA_REPO:-}${DATA_REMOTE:-}" ]; then
  # shellcheck source=data_sync.sh
  . "$SYNC"
  DATA_MODE=1
else
  DATA_MODE=0
fi
git config user.name "gold-data-bot"
git config user.email "gold-data-bot@users.noreply.github.com"
BRANCH="${GITHUB_REF_NAME:-main}"
LIMIT=$(( ${LOOP_MINUTES:-0} * 60 ))
START=$(date +%s)
FIRST=1

manual_waiting() {
  [ "${EVENT:-}" = "" ] && return 1
  local n
  n=$(gh run list --workflow update.yml --branch "$BRANCH" --event workflow_dispatch --limit 10 \
        --json status -q '[.[] | select(.status=="pending" or .status=="queued" or .status=="waiting")] | length' 2>/dev/null)
  [ "${n:-0}" -gt 0 ]
}

weekend() {
  [ "${IGNORE_WEEKEND:-false}" = "true" ] && return 1
  local dow hour
  dow=$(TZ=Europe/Vienna date +%u)
  hour=$(TZ=Europe/Vienna date +%-H)
  [ "$dow" -eq 7 ] || { [ "$dow" -eq 6 ] && [ "$hour" -ge 6 ]; }
}

iteration() {
  if [ "$DATA_MODE" = 1 ]; then
    # شجرة العمل للكود فقط: تُعاد إلى حالة المستودع، ثم يُسحب الكود، ثم تُوضع فوقه بيانات gold-data
    git checkout -q -- . 2>/dev/null; git clean -fdq -e __pycache__
    git pull -q --rebase origin "$BRANCH" || git rebase --abort 2>/dev/null
    data_pull || { echo "[loop] gold-data unavailable: update skipped"; return; }
  else
    git pull -q --rebase origin "$BRANCH" || git rebase --abort 2>/dev/null
  fi
  python fetch_gold.py || echo "fetch_gold.py exited with an error"
  # حارس الدستور: يحدّث أرقام البيانات في الدستور، ويكتب أي مخالفة في status.json فتظهر في الصفحة
  python constitution_guard.py --fix-data --status || echo "[loop] constitution guard: violations (see status.json)"
  if [ "${DRY_RUN:-false}" = "true" ]; then
    git checkout -q -- . && git clean -fdq -e __pycache__
    return
  fi
  if [ "$DATA_MODE" = 1 ]; then
    data_push "تحديث بيانات الذهب $(date -u +%F)"
    return
  fi
  git add -A
  git diff --cached --quiet && return
  git commit -qm "تحديث بيانات الذهب $(date -u +%F)"
  for i in 1 2 3; do
    git push -q origin "HEAD:$BRANCH" && return
    git pull -q --rebase origin "$BRANCH" || { git rebase --abort 2>/dev/null; break; }
  done
  echo "push failed; changes stay for the next iteration"
}

# مستمع FinancialJuice في الخلفية طوال التشغيل: يكتب في ملف مؤقت خارج المستودع (لا يُرفع)، ويقرؤه كل تحديث
if [ -n "${FJ_API_KEY:-}" ] && ! weekend; then
  export FJ_BUFFER="${RUNNER_TEMP:-/tmp}/fj_stream.jsonl"
  python fj_listen.py &
  FJ_PID=$!
  trap 'kill "$FJ_PID" 2>/dev/null' EXIT
fi

# الأخبار وحدها كل 10 دقائق بين التحديثات الكاملة (الدقائق 17 و27 و47 و57): news.json فقط
news_tick() {
  if [ "$DATA_MODE" = 1 ]; then
    data_pull || return
    python fetch_gold.py --news || return
    [ "${DRY_RUN:-false}" = "true" ] && return
    data_push "أخبار لحظية $(date -u +%H:%M) UTC"
    return
  fi
  python fetch_gold.py --news || return
  [ "${DRY_RUN:-false}" = "true" ] && { git checkout -q -- . ; git clean -fdq -e __pycache__; return; }
  git add news.json 2>/dev/null
  git diff --cached --quiet && return
  git commit -qm "أخبار لحظية $(date -u +%H:%M) UTC"
  for i in 1 2 3; do
    git push -q origin "HEAD:$BRANCH" && return
    git pull -q --rebase origin "$BRANCH" || { git rebase --abort 2>/dev/null; break; }
  done
  echo "news push failed; it goes out with the next update"
}

while :; do
  if weekend && ! { [ "$FIRST" = 1 ] && [ "${EVENT:-}" = "workflow_dispatch" ]; }; then
    echo "[loop] weekend (Vienna): platform paused"
    break
  fi
  echo "[loop] iteration at $(date -u +%H:%M:%S) UTC"
  iteration
  FIRST=0
  export AI_FORCE=false FULL_REFRESH=false EXPERIMENT_MODEL=    # الطلب اليدوي للتحديث الأول فقط
  if [ "$LIMIT" -le 0 ]; then
    # 8 ديسمبر: التشغيل اليدوي بتحديث واحد (loop_minutes=0) يستلم الدور من الحلقة الحية فتنتهي هي، فإن انتهى هو أيضًا
    # بلا خلف بقيت المنصة بلا تحديث حتى تأتي جدولة GitHub (فجوة 12:47–15:25 UTC في 8 ديسمبر). فيطلق حلقة جديدة قبل أن ينتهي.
    if [ "${EVENT:-}" = "workflow_dispatch" ] && [ "${DRY_RUN:-false}" != "true" ] && ! weekend; then
      gh workflow run update.yml --ref "$BRANCH" -f loop_minutes=325 && echo "[loop] single manual update done: live loop dispatched" \
        || echo "[loop] could not dispatch the live loop"
    fi
    break
  fi
  NOW=$(date +%s)
  NEXT=$(( NOW / 1800 * 1800 + 420 ))            # الدقيقة 07 أو 37
  [ "$NEXT" -le $(( NOW + 60 )) ] && NEXT=$(( NEXT + 1800 ))
  NEWS_AT=$(( NOW / 600 * 600 + 420 ))           # الدقيقة 07 و17 و27...
  while [ "$NEWS_AT" -le $(( NOW + 30 )) ]; do NEWS_AT=$(( NEWS_AT + 600 )); done
  if [ $(( NEXT - START )) -gt "$LIMIT" ]; then
    echo "[loop] time limit reached"
    # جدولة GitHub قد تتأخر ساعة أو أكثر، فيسلّم التشغيل الدور لتشغيل جديد فورًا بدل انتظارها (لا في عطلة نهاية الأسبوع)
    if [ -n "${EVENT:-}" ] && [ "${DRY_RUN:-false}" != "true" ] && ! weekend; then
      gh workflow run update.yml --ref "$BRANCH" -f loop_minutes=325 && echo "[loop] next run dispatched" || echo "[loop] could not dispatch the next run"
    fi
    break
  fi
  while [ "$(date +%s)" -lt "$NEXT" ]; do
    if manual_waiting; then
      echo "[loop] manual run waiting: handing over"
      exit 0
    fi
    if [ "$(date +%s)" -ge "$NEWS_AT" ]; then      # أخبار RSS كل 10 دقائق، بمستمع FJ أو بدونه
      [ "$NEWS_AT" -lt $(( NEXT - 120 )) ] && news_tick
      NEWS_AT=$(( NEWS_AT + 600 ))
    fi
    sleep $(( NEXT - $(date +%s) < 60 ? NEXT - $(date +%s) : 60 ))
  done
done
