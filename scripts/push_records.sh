#!/usr/bin/env bash
# End of a shift: save this day's records to the `records` branch.
#   data/chain.txt                      public at once (seal hashes only, nothing about the trades)
#   data/locked/signals_DAY.csv.enc     encrypted with RECORDS_KEY; published in plain text 30 days later
#   data/locked/seals_DAY.jsonl.enc     by the `release-records` workflow
# Without RECORDS_KEY the records are pushed in plain text as before, and you get a Telegram warning.
set -euo pipefail
ls data/signals_*.csv >/dev/null 2>&1 || { echo "no records to push"; exit 0; }
URL="${RECORDS_REMOTE:-https://x-access-token:${GITHUB_TOKEN}@github.com/${GITHUB_REPOSITORY}.git}"
rm -rf /tmp/rec
if git ls-remote --exit-code --heads "$URL" records >/dev/null 2>&1; then
  git clone --quiet --depth 1 --branch records "$URL" /tmp/rec
else
  mkdir /tmp/rec && git -C /tmp/rec init --quiet -b records && git -C /tmp/rec remote add origin "$URL"
fi
mkdir -p /tmp/rec/data/locked
[ -f data/chain.txt ] && cp data/chain.txt /tmp/rec/data/chain.txt
for f in data/signals_*.csv data/seals_*.jsonl; do
  [ -f "$f" ] || continue
  name=$(basename "$f")
  if [ -n "${RECORDS_KEY:-}" ]; then
    openssl enc -aes-256-cbc -pbkdf2 -iter 200000 -salt -pass env:RECORDS_KEY -in "$f" -out "/tmp/rec/data/locked/${name}.enc"
  else
    cp "$f" "/tmp/rec/data/${name}"
  fi
done
if [ -z "${RECORDS_KEY:-}" ] && [ -n "${TG:-}" ]; then
  curl -s "https://api.telegram.org/bot${TG}/sendMessage" -d chat_id="${CHAT}" \
    -d text="RECORDS_KEY secret is missing: today's records were saved in plain text (public at once)." >/dev/null || true
fi
cd /tmp/rec
git config user.name "scanner-bot"; git config user.email "scanner-bot@users.noreply.github.com"
git add data
git diff --cached --quiet && { echo "records unchanged"; exit 0; }
git commit --quiet -m "records $(date -u +%F\ %H:%M) UTC"
for i in 1 2 3; do git push --quiet origin records && exit 0; git pull --quiet --rebase origin records || true; done
exit 1
