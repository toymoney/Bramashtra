#!/usr/bin/env bash
# Post the fingerprint of the website's chart rule (docs/replay.js) to the public seal channel and
# record it in data/rule_seals.txt on the `records` branch. Runs whenever docs/replay.js changes.
set -euo pipefail
[ -n "${SEAL_CHAT_ID:-}" ] || { echo "SEAL_CHAT_ID not set: rule not sealed"; exit 0; }
SHA=$(sha256sum docs/replay.js | cut -d' ' -f1)
URL="${RECORDS_REMOTE:-https://x-access-token:${GITHUB_TOKEN}@github.com/${GITHUB_REPOSITORY}.git}"
rm -rf /tmp/rs
if git ls-remote --exit-code --heads "$URL" records >/dev/null 2>&1; then
  git clone --quiet --depth 1 --branch records "$URL" /tmp/rs
else
  mkdir /tmp/rs && git -C /tmp/rs init --quiet -b records && git -C /tmp/rs remote add origin "$URL"
fi
mkdir -p /tmp/rs/data
grep -q " ${SHA} " /tmp/rs/data/rule_seals.txt 2>/dev/null && { echo "rule already sealed"; exit 0; }
NOW=$(TZ=Asia/Kolkata date +%FT%T+05:30)
MSG=$(curl -s "https://api.telegram.org/bot${TG}/sendMessage" -d chat_id="${SEAL_CHAT_ID}" \
  --data-urlencode text="Bramashtra chart rule sealed
${NOW}
replay.js sha256 ${SHA}
commit ${GITHUB_SHA}" | python3 -c "import sys,json;print(json.load(sys.stdin).get('result',{}).get('message_id','-'))")
echo "${NOW} ${SHA} ${MSG} ${GITHUB_SHA}" >> /tmp/rs/data/rule_seals.txt
cd /tmp/rs
git config user.name "scanner-bot"; git config user.email "scanner-bot@users.noreply.github.com"
git add data && git commit --quiet -m "seal rule ${SHA:0:12}" && git push --quiet origin records
