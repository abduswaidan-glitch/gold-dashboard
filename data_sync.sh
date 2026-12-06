#!/usr/bin/env bash
# بيانات المنصة في المستودع الخاص gold-data (الدليل 1.4). الكود يبقى هنا، والبيانات هناك.
#   bash data_sync.sh pull          يستنسخ gold-data أو يحدّثه، وينسخ ملفات البيانات إلى شجرة العمل
#   bash data_sync.sh push "رسالة"  يعيدها إلى نسخة gold-data نفسها (ما زالت على الأساس الذي سُحب)، ثم commit وpush
# الدفع يتبع منطق run_loop.sh: إن رُفض، pull --rebase ثم إعادة (3 مرات)، وإن تعارض يبقى الـ commit محليًا للدورة التالية.
# فلا تُكتب بيانات أقدم فوق أحدث دون merge من git. التوكن يمر في ترويسة لكل أمر، ولا يُحفظ في عنوان المستودع.
# المتغيرات: DATA_REPO (owner/name)، DATA_REPO_TOKEN، DATA_DIR (خارج المستودع)، DATA_REMOTE (للاختبار فقط: مسار مستودع محلي).
set -u
DATA_PATHS="data.json status.json prices.json news.json data"
DATA_DIR="${DATA_DIR:-${RUNNER_TEMP:-/tmp}/gold-data}"
DATA_BRANCH="${DATA_BRANCH:-main}"

dgit() {
  if [ -n "${DATA_REPO_TOKEN:-}" ] && [ -z "${DATA_REMOTE:-}" ]; then
    local auth
    auth=$(printf 'x-access-token:%s' "$DATA_REPO_TOKEN" | base64 | tr -d '\n')
    git -c "http.https://github.com/.extraheader=AUTHORIZATION: basic $auth" "$@"
  else
    git "$@"
  fi
}

data_url() {
  if [ -n "${DATA_REMOTE:-}" ]; then echo "$DATA_REMOTE"; else echo "https://github.com/${DATA_REPO}.git"; fi
}

data_pull() {
  if [ -z "${DATA_REPO:-}${DATA_REMOTE:-}" ]; then echo "[data] DATA_REPO is not set"; return 1; fi
  if [ -d "$DATA_DIR/.git" ]; then
    dgit -C "$DATA_DIR" pull -q --rebase origin "$DATA_BRANCH" || {
      git -C "$DATA_DIR" rebase --abort 2>/dev/null
      echo "[data] gold-data pull failed; using the local copy"
    }
  else
    dgit clone -q --branch "$DATA_BRANCH" "$(data_url)" "$DATA_DIR" 2>/dev/null \
      || dgit clone -q "$(data_url)" "$DATA_DIR" || { echo "[data] gold-data clone failed"; return 1; }
    git -C "$DATA_DIR" config user.name "gold-data-bot"
    git -C "$DATA_DIR" config user.email "gold-data-bot@users.noreply.github.com"
  fi
  local p
  for p in $DATA_PATHS; do
    if [ -e "$DATA_DIR/$p" ]; then
      rm -rf "./$p"
      cp -a "$DATA_DIR/$p" "./$p"
    fi                                # غائب في gold-data: تبقى نسخة شجرة العمل (البذرة الأولى عند التحويل)
  done
  return 0
}

data_push() {
  local msg="${1:-تحديث بيانات الذهب}" p i
  [ -d "$DATA_DIR/.git" ] || { echo "[data] no gold-data copy; run pull first"; return 1; }
  for p in $DATA_PATHS; do
    if [ -e "./$p" ]; then
      rm -rf "${DATA_DIR:?}/$p"
      cp -a "./$p" "$DATA_DIR/$p"
    fi
  done
  git -C "$DATA_DIR" add -A
  git -C "$DATA_DIR" diff --cached --quiet && return 0
  git -C "$DATA_DIR" commit -qm "$msg"
  for i in 1 2 3; do
    dgit -C "$DATA_DIR" push -q origin "HEAD:$DATA_BRANCH" && return 0
    dgit -C "$DATA_DIR" pull -q --rebase origin "$DATA_BRANCH" || { git -C "$DATA_DIR" rebase --abort 2>/dev/null; break; }
  done
  echo "[data] gold-data push failed; the commit stays for the next update"
  return 1
}

if [ "${BASH_SOURCE[0]}" = "$0" ]; then
  case "${1:-}" in
    pull) data_pull ;;
    push) data_push "${2:-}" ;;
    *) echo "usage: data_sync.sh pull | push \"message\""; exit 2 ;;
  esac
fi
