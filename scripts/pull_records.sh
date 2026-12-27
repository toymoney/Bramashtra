#!/usr/bin/env bash
# Start of a shift: bring back today's records from the `records` branch, so this shift appends to
# them instead of starting an empty file, and the seal chain continues where the last shift stopped.
set -euo pipefail
mkdir -p data
URL="${RECORDS_REMOTE:-https://x-access-token:${GITHUB_TOKEN}@github.com/${GITHUB_REPOSITORY}.git}"
git ls-remote --exit-code --heads "$URL" records >/dev/null 2>&1 || { echo "no records branch yet"; exit 0; }
rm -rf /tmp/rec && git clone --quiet --depth 1 --branch records "$URL" /tmp/rec
[ -f /tmp/rec/data/chain.txt ] && cp /tmp/rec/data/chain.txt data/chain.txt
DAY=$(TZ=Asia/Kolkata date +%F)
for f in signals_${DAY}.csv seals_${DAY}.jsonl; do
  if [ -f "/tmp/rec/data/locked/${f}.enc" ] && [ -n "${RECORDS_KEY:-}" ]; then
    openssl enc -d -aes-256-cbc -pbkdf2 -iter 200000 -pass env:RECORDS_KEY \
      -in "/tmp/rec/data/locked/${f}.enc" -out "data/${f}"
    echo "restored ${f}"
  elif [ -f "/tmp/rec/data/${f}" ]; then
    cp "/tmp/rec/data/${f}" "data/${f}"          # older plain records (before RECORDS_KEY was set)
    echo "restored ${f} (plain)"
  fi
done
