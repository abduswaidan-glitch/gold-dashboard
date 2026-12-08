#!/usr/bin/env bash
# bash tests/test_data_sync.sh — يختبر data_sync.sh ووضع gold-data في run_loop.sh بمستودعات git محلية، بلا شبكة ولا توكن.
set -u
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
T="$(mktemp -d)"
trap 'rm -rf "$T"' EXIT
FAILS=0
check() { if eval "$2"; then :; else FAILS=$((FAILS + 1)); echo "FAIL $1"; fi; }
export GIT_AUTHOR_NAME=t GIT_AUTHOR_EMAIL=t@t GIT_COMMITTER_NAME=t GIT_COMMITTER_EMAIL=t@t
unset DATA_REPO DATA_REPO_TOKEN

# مستودع gold-data «بعيد» عارٍ، فيه بيانات أولية
git init -q --bare -b main "$T/remote.git"
git clone -q "$T/remote.git" "$T/seed" 2>/dev/null
mkdir -p "$T/seed/data"
echo '{"v":1}' > "$T/seed/data.json"; echo '{"s":1}' > "$T/seed/status.json"; echo '{"p":1}' > "$T/seed/prices.json"
echo '{"a":1}' > "$T/seed/data/state.json"
git -C "$T/seed" add -A && git -C "$T/seed" commit -qm seed && git -C "$T/seed" push -q origin HEAD:main

# شجرة عمل الكود (المستودع العام) فيها نسخ قديمة
mkdir -p "$T/work/data" && cd "$T/work"
echo '{"v":0}' > data.json; echo 'old' > data/state.json; echo 'code' > fetch_gold.py
export DATA_REMOTE="$T/remote.git" DATA_DIR="$T/clone"
. "$ROOT/data_sync.sh"

data_pull >/dev/null
check "pull overlays data.json" '[ "$(cat data.json)" = "{\"v\":1}" ]'
check "pull overlays data/" '[ "$(cat data/state.json)" = "{\"a\":1}" ]'
check "pull brings status.json" '[ -f status.json ]'
check "pull leaves code alone" '[ "$(cat fetch_gold.py)" = "code" ]'
check "news.json absent stays absent" '[ ! -e news.json ]'

# تحديث عادي: يُدفع إلى gold-data
echo '{"v":2}' > data.json; echo '{"n":1}' > news.json
data_push "u1" >/dev/null
check "push reaches remote" '[ "$(git --git-dir="$T/remote.git" show main:data.json)" = "{\"v\":2}" ]'
check "new file reaches remote" '[ "$(git --git-dir="$T/remote.git" show main:news.json)" = "{\"n\":1}" ]'
n=$(git --git-dir="$T/remote.git" rev-list --count main)
data_push "nothing" >/dev/null
check "no change -> no commit" '[ "$(git --git-dir="$T/remote.git" rev-list --count main)" = "$n" ]'

# تشغيلان متداخلان: الآخر كتب ملفًا آخر بعد سحبنا. دفعنا لا يمحو تغييره
git clone -q "$T/remote.git" "$T/other"
data_pull >/dev/null
echo '{"a":9}' > "$T/other/data/state.json"
git -C "$T/other" commit -qam other && git -C "$T/other" push -q origin HEAD:main
echo '{"v":3}' > data.json
data_push "u2" >/dev/null
check "concurrent: our change pushed" '[ "$(git --git-dir="$T/remote.git" show main:data.json)" = "{\"v\":3}" ]'
check "concurrent: other run kept" '[ "$(git --git-dir="$T/remote.git" show main:data/state.json)" = "{\"a\":9}" ]'

# تعارض في الملف نفسه: لا كتابة فوق الأحدث، والـ commit يبقى محليًا بلا فقد
data_pull >/dev/null
git -C "$T/other" pull -q
echo '{"v":"theirs"}' > "$T/other/data.json"
git -C "$T/other" commit -qam theirs && git -C "$T/other" push -q origin HEAD:main
echo '{"v":"ours"}' > data.json
out=$(data_push "u3" 2>&1); rc=$?
check "conflict: push reports failure" '[ "$rc" -ne 0 ] && echo "$out" | grep -q "stays for the next update"'
check "conflict: remote keeps the newer write" '[ "$(git --git-dir="$T/remote.git" show main:data.json)" = "{\"v\":\"theirs\"}" ]'
check "conflict: our commit kept locally" '[ "$(git -C "$T/clone" log -1 --format=%s)" = "u3" ]'
check "conflict: no rebase left open" '[ ! -d "$T/clone/.git/rebase-merge" ] && [ ! -d "$T/clone/.git/rebase-apply" ]'

# بلا DATA_REPO ولا DATA_REMOTE: pull يفشل صراحة
( unset DATA_REMOTE; data_pull >/dev/null ); rc=$?
check "no DATA_REPO -> pull fails" '[ "$rc" -ne 0 ]'

# التوكن لا يدخل عنوان المستودع ولا إعدادات النسخة
check "token never stored in clone config" '! grep -q "x-access-token" "$T/clone/.git/config"'

# التحويل الأول: gold-data مستودع فارغ بلا أي commit. السحب يُبقي ملفات شجرة العمل (البذرة)، والدفع ينشئ الفرع main
git init -q --bare -b main "$T/empty.git"
mkdir -p "$T/seedwork/data" && cd "$T/seedwork"
echo '{"seed":1}' > data.json; echo '{"st":1}' > data/state.json
( DATA_REMOTE="$T/empty.git" DATA_DIR="$T/emptyclone"; data_pull >/dev/null 2>&1 ); rc=$?
check "empty gold-data: pull succeeds" '[ "$rc" -eq 0 ]'
check "empty gold-data: working tree kept as seed" '[ "$(cat data.json)" = "{\"seed\":1}" ]'
( DATA_REMOTE="$T/empty.git" DATA_DIR="$T/emptyclone"; data_push "seed" >/dev/null 2>&1 ); rc=$?
check "empty gold-data: first push creates main" '[ "$rc" -eq 0 ] && [ "$(git --git-dir="$T/empty.git" show main:data.json)" = "{\"seed\":1}" ]'
check "empty gold-data: data/ seeded too" '[ "$(git --git-dir="$T/empty.git" show main:data/state.json)" = "{\"st\":1}" ]'
( DATA_REMOTE="$T/empty.git" DATA_DIR="$T/emptyclone"; data_pull >/dev/null 2>&1 ); rc=$?
check "empty gold-data: next pull works" '[ "$rc" -eq 0 ]'
cd "$T/work"

# run_loop.sh في وضع gold-data: تحديث واحد يدفع إلى gold-data ولا يدفع إلى المستودع العام
git init -q --bare -b main "$T/public.git"
git clone -q "$T/public.git" "$T/pub" 2>/dev/null
cp "$ROOT/run_loop.sh" "$ROOT/data_sync.sh" "$T/pub/"
mkdir -p "$T/pub/data"
cat > "$T/pub/fetch_gold.py" <<'PY'
import json, sys
if "--news" in sys.argv:
    json.dump({"n": "tick"}, open("news.json", "w")); sys.exit(0)
d = json.load(open("data.json")); d["loop"] = d.get("loop", 0) + 1
json.dump(d, open("data.json", "w"))
PY
echo 'import sys' > "$T/pub/constitution_guard.py"
echo '{"v":0}' > "$T/pub/data.json"
git -C "$T/pub" add -A && git -C "$T/pub" commit -qm code && git -C "$T/pub" push -q origin HEAD:main
pub_before=$(git --git-dir="$T/public.git" rev-parse main)
rm -rf "$T/clone2"
( cd "$T/pub" && DATA_DIR="$T/clone2" LOOP_MINUTES=0 IGNORE_WEEKEND=true GITHUB_REF_NAME=main bash run_loop.sh >/dev/null 2>&1 )
check "loop: data pushed to gold-data" '[ "$(git --git-dir="$T/remote.git" show main:data.json | python3 -c "import json,sys;print(json.load(sys.stdin).get(\"loop\"))")" = "1" ]'
check "loop: public repo untouched" '[ "$(git --git-dir="$T/public.git" rev-parse main)" = "$pub_before" ]'
check "loop: working tree reset to code" '[ -z "$(git -C "$T/pub" status --porcelain -- fetch_gold.py run_loop.sh)" ]'

# وضع البيانات مطفأ (بلا DATA_REPO): السلوك القديم، الدفع إلى المستودع العام
( cd "$T/pub" && unset DATA_REMOTE DATA_DIR && LOOP_MINUTES=0 IGNORE_WEEKEND=true GITHUB_REF_NAME=main bash run_loop.sh >/dev/null 2>&1 )
check "legacy mode: pushes to the public repo" '[ "$(git --git-dir="$T/public.git" rev-parse main)" != "$pub_before" ]'

# 8 ديسمبر: التحديث اليدوي الواحد (loop_minutes=0) يطلق حلقة حية بعده، إلا في الاختبار الجاف (DRY_RUN)
mkdir -p "$T/bin"
printf '#!/bin/sh\necho "$*" >> "%s/gh.log"\n' "$T" > "$T/bin/gh"; chmod +x "$T/bin/gh"
( cd "$T/pub" && unset DATA_REMOTE DATA_DIR && PATH="$T/bin:$PATH" EVENT=workflow_dispatch LOOP_MINUTES=0 IGNORE_WEEKEND=true GITHUB_REF_NAME=main bash run_loop.sh >/dev/null 2>&1 )
check "manual single update: dispatches the live loop" 'grep -q "workflow run update.yml --ref main -f loop_minutes=325" "$T/gh.log"'
rm -f "$T/gh.log"
( cd "$T/pub" && unset DATA_REMOTE DATA_DIR && PATH="$T/bin:$PATH" EVENT=workflow_dispatch DRY_RUN=true LOOP_MINUTES=0 IGNORE_WEEKEND=true GITHUB_REF_NAME=main bash run_loop.sh >/dev/null 2>&1 )
check "dry run: no dispatch" '[ ! -s "$T/gh.log" ]'

echo "$FAILS failure(s)"
exit $((FAILS > 0))
