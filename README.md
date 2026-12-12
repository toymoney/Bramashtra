# option-gap-alert

Scans NSE/BSE index and stock option chains through the Upstox API, looks for ATM±2 options whose ask is
>= 7% below model fair value, and sends Telegram alerts:

```
BUY NIFTY 24050 CE at 149.55
Target 175.55 , SL 136.50
Signal PARITY+SMILE | Fair 175.59 | Gap 17.4% | ...
```
Follow-ups use the same format (`UPDATE ...`, `EXIT TARGET HIT / SL HIT / TIME SL / GAP CLOSED ...`).
Every signal and exit is recorded to `data/signals.csv`. **Not investment advice. Paper-trade first.**

## Signals (see `gap_scanner/scanner.py` header)
SMILE (Black-76 and Bachelier both agree, leave-one-out smile) · STALE (option did not follow a spot move) ·
PARITY (confirmer only). Realised-vol regime check suppresses SMILE signals when ATM IV / RV is extreme.

## Setup
1. **Telegram:** talk to @BotFather -> `/newbot` -> copy the token. Send any message to your bot, then open
   `https://api.telegram.org/bot<TOKEN>/getUpdates` and copy `chat.id`.
2. **Upstox token:** the normal access token expires daily at 3:30 AM IST and needs a manual login, which breaks
   automation. Generate an **Analytics Token** (read-only, 1-year validity) from your app page at
   account.upstox.com/developer/apps. Confirm it can read the option chain by running once with `DRY_RUN=1`.
3. **GitHub:** push this repo, then Settings -> Secrets and variables -> Actions -> add
   `UPSTOX_ACCESS_TOKEN`, `TELEGRAM_BOT_TOKEN`, `TELEGRAM_CHAT_ID`.
4. Actions tab -> **scanner** -> *Run workflow* with `dry_run` = true to test, then false. After that the
   schedule starts it automatically on weekdays.

## Workflows
| file | when | what |
|---|---|---|
| `tests.yml` | every push / PR | runs the pytest suite (pricing maths, every signal type, exits, recording) |
| `scanner.yml` | 09:10 and 14:35 IST, Mon-Fri, or manual | runs the scanner, uploads `data/` as an artifact, Telegram message if the run crashes |

## Records
`data/signals.csv` has one `BUY` row per alert and one `EXIT` row per close. Download it from the run's
Artifacts, then `python -m gap_scanner.report data/signals.csv` shows win rate and average P/L per signal type.
P/L is at the bid, before brokerage, STT and slippage.

## Limits of GitHub Actions (read this)
* Scheduled runs can start several minutes late, and GitHub may skip them under load.
* One job can run at most 6 hours, so the day is split into two shifts. Open signals are not carried across the
  handover.
* ~6 h/day x 22 days is ~7,900 minutes/month. Free private repos get 2,000, so this fits free only in a
  **public** repo (your code and workflow logs will be public; secrets are not). Otherwise use a small VPS:
  `docker compose up -d` (set `DAEMON=1`, already in the Dockerfile) and it starts itself every weekday.
* Scheduled workflows in a public repo are paused after 60 days without repo activity.
* Exchange holidays are not detected; the scanner just finds no data and stops at 15:30.
* Polling every 10-30 s will miss gaps that last a few seconds. Treat it as a screener, not a trader.

## Run locally
```
pip install -r requirements-dev.txt
pytest
cp .env.example .env   # fill in, keep DRY_RUN=1
export $(grep -v '^#' .env | xargs) && python -m gap_scanner.scanner
```
