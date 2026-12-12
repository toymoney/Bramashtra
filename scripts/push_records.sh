#!/usr/bin/env bash
# Append this shift's records (data/signals_YYYY-MM-DD.csv) to the `records` branch so they accumulate
# day after day. Pull them with:  git fetch origin records && git checkout origin/records -- data
set -euo pipefail
[ -d data ] && ls data/*.csv >/dev/null 2>&1 || { echo "no records to push"; exit 0; }
URL="https://x-access-token:${GITHUB_TOKEN}@github.com/${GITHUB_REPOSITORY}.git"
rm -rf /tmp/rec
if git ls-remote --exit-code --heads "$URL" records >/dev/null 2>&1; then
  git clone --quiet --depth 1 --branch records "$URL" /tmp/rec
else
  mkdir /tmp/rec && git -C /tmp/rec init --quiet -b records && git -C /tmp/rec remote add origin "$URL"
fi
mkdir -p /tmp/rec/data && cp data/*.csv /tmp/rec/data/
cd /tmp/rec
git config user.name "scanner-bot"; git config user.email "scanner-bot@users.noreply.github.com"
git add data
git diff --cached --quiet && { echo "records unchanged"; exit 0; }
git commit --quiet -m "records $(date -u +%F\ %H:%M) UTC"
git push --quiet origin records
