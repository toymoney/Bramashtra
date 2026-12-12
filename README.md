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

## Setup (one time)
1. **Telegram:** @BotFather -> `/newbot` -> copy the token. Send any message to your bot, open
   `https://api.telegram.org/bot<TOKEN>/getUpdates`, copy `chat.id`.
2. **Upstox token:** the normal access token expires daily (3:30 AM IST) and needs a manual login, which breaks
   automation. Use an **Analytics Token** (read-only, 1-year validity) from account.upstox.com/developer/apps.
   Confirm it can read option chains: run once manually with `dry_run` = true.
3. **GitHub secrets:** Settings -> Secrets and variables -> Actions: `UPSTOX_ACCESS_TOKEN`,
   `TELEGRAM_BOT_TOKEN`, `TELEGRAM_CHAT_ID`.
4. Done. From the next Mon-Sat at 09:15 IST it starts by itself and alerts you live. No dry run on schedule.
   (Optional: Actions -> scanner -> *Run workflow* to start it immediately.)

## How the day runs (Mon-Sat, 09:15-15:15 IST)
```
09:15 shift 1 (110 min) -> hands over -> shift 2 -> shift 3 -> shift 4 -> 15:15 stop + day summary
```
* Each shift saves its state (open signals, cooldowns, last snapshots) to the Actions cache; the next shift restores it,
  so open trades keep being followed across the handover. You only get the "started" message once a day.
* Each shift starts the next one itself (`gh workflow run`) so there is no wait for cron. Backup crons at 11:45 and
  13:45 IST restart the chain if a shift ever crashed.
* GitHub's hard limit is 6 h per job; shifts of ~110 min stay far below it.
* If prices do not move for 10 minutes (holiday, or a Saturday with no session) alerts are paused and you get one
  message saying so. NSE equity derivatives normally do not trade on Saturdays, so expect silence then.

## Records for your own analysis
* Every alert is a `BUY` row and every close an `EXIT` row in `data/signals_YYYY-MM-DD.csv`.
* After each shift the files are appended to a branch called **`records`** in your repo:
  ```
  git fetch origin records && git checkout origin/records -- data
  python -m gap_scanner.report data      # win rate / avg P/L by signal type, exit reason, symbol
  ```
  Load the CSVs in pandas/Excel for anything else. Each run also uploads a 30-day backup artifact.
* P/L is at the bid on exit, before brokerage, STT, charges and slippage.
* At 15:15 you get a Telegram day summary.

## Workflows
| file | when | what |
|---|---|---|
| `tests.yml` | every push / PR | pytest: pricing maths, each signal type, exits, recording, session window, shift handover |
| `scanner.yml` | 09:15 IST Mon-Sat (+ backups), chained shifts | live scanner, state handover, records, crash alert |

## Limits (read this)
* **Minutes:** ~6 h x 26 days = ~9,400 min/month. Public repos get free Actions minutes; private free plans get
  2,000. Public also means your `records` branch and logs are public (secrets are not). Otherwise use a VPS:
  `docker compose up -d` (DAEMON mode, starts itself every session).
* Scheduled runs can start late; GitHub pauses schedules in repos with no activity for 60 days.
* Exchange holidays are not looked up; the frozen-price guard simply keeps alerts off.
* 10-30 s polling misses gaps that close in a few seconds. Treat it as a screener.
* The first and last minutes of the session are noisy; the research code originally skipped 5 min at each end.
  Change `SESSION_START` / `SESSION_END` in `scanner.yml` if you want that back.

## Run locally
```
pip install -r requirements-dev.txt
pytest
cp .env.example .env   # fill in, keep DRY_RUN=1
export $(grep -v '^#' .env | xargs) && python -m gap_scanner.scanner
```
