#!/usr/bin/env bash
# Publish, in plain text, every locked day that is at least RELEASE_DAYS (30) days old.
set -euo pipefail
URL="${RECORDS_REMOTE:-https://x-access-token:${GITHUB_TOKEN}@github.com/${GITHUB_REPOSITORY}.git}"
git ls-remote --exit-code --heads "$URL" records >/dev/null 2>&1 || { echo "no records branch"; exit 0; }
rm -rf /tmp/rel && git clone --quiet --depth 1 --branch records "$URL" /tmp/rel && cd /tmp/rel
CUT=$(TZ=Asia/Kolkata date -d "-${RELEASE_DAYS:-30} days" +%F)
n=0; released=()
for enc in data/locked/*.enc; do
  [ -f "$enc" ] || continue
  name=$(basename "$enc" .enc); day=$(echo "$name" | grep -oE '[0-9]{4}-[0-9]{2}-[0-9]{2}')
  [[ "$day" > "$CUT" ]] && continue
  openssl enc -d -aes-256-cbc -pbkdf2 -iter 200000 -pass env:RECORDS_KEY -in "$enc" -out "data/${name}"
  git rm --quiet "$enc"; n=$((n+1))
  [[ "$name" == seals_* ]] && released+=("/tmp/rel/data/${name}")
done
[ "$n" -eq 0 ] && { echo "nothing to release"; exit 0; }
git config user.name "scanner-bot"; git config user.email "scanner-bot@users.noreply.github.com"
git add data && git commit --quiet -m "release ${n} file(s) up to ${CUT}" && git push --quiet origin records
echo "released ${n} file(s)"
# the "capsule opened" cards in the public seal channel
if [ ${#released[@]} -gt 0 ] && [ -f data/chain.txt ]; then
  python3 "${GITHUB_WORKSPACE:-$OLDPWD}/scripts/post_reveals.py" data/chain.txt "${released[@]}" || echo "reveal posts failed"
fi
