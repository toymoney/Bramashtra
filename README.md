# option-gap-alert

Scans NSE/BSE index and stock option chains through the Upstox API, looks for ATM±2 options whose ask is
>= 7% below model fair value, and sends **only BUY alerts** to Telegram:

```
BUY NIFTY 24050 CE at 149.55
Target 175.55 , SL next alert
```
The stop-loss is not printed. You get an exit alert when it is hit:

```
SL ALERT: EXIT NIFTY 24050 CE at 140.20
Reason: price/time stop            (or: formula / IV / opposite leg ...)

TARGET HIT: EXIT NIFTY 24050 CE at 175.60
```
**Not investment advice. Paper-trade first.**

## Exit rules (checked on every poll, first one hit wins)
| exit | alert | rule |
|---|---|---|
| target | TARGET HIT | bid >= target (fair value), or the ask has caught up with re-priced fair (gap closed) |
| price/time SL | SL ALERT | bid <= entry - 0.5 x expected gain, and that stop rises to entry over 120 s; hard time stop at 120 s |
| formula SL | SL ALERT | re-priced fair value (live smile) falls below your entry price: the edge is gone |
| IV SL | SL ALERT | the option's bid IV falls 10% (relative) below its entry IV |
| opposite leg | SL ALERT | the other leg at the same strike (BUY 24050 CE -> watch 24050 PE) reaches its fair value, or hits its own SL |

**Opposite leg:** for every BUY the opposite leg is recorded (never alerted) as a shadow short: entry = its bid,
fair value, SL. It is "armed" only if it was >2% above its fair at signal time (example: PE at 156, fair 135). When it
falls to fair (the gap closed through the PE, not through your CE) or rises to its SL, your BUY gets an exit alert.
Both legs are written to the CSV so you can compare them afterwards.

## Data feed and Upstox rate limits
Upstox allows 50 calls/s, 500/min and **2,000 per 30 minutes** per API. The first version called the option chain
once per name (about 240 calls/min), burned the 30-minute budget in ~8 minutes, and then got `429 Too Many
Requests` on almost every call (10,121 of 10,158 log lines in the first live log). Alerts were late and the
"stale quote" checks compared snapshots that were minutes apart.

Now (`DATA_MODE=quotes`):
* The instrument master gives every strike's instrument key, so **one batched Full Market Quotes request covers
  ~14 underlyings** (about 21 keys each, 300 keys per request). All liquid names are refreshed every ~10 s with
  about 6 calls per cycle (~36/min, ~1,100 per 30 min). Illiquid names are refreshed every 6th cycle.
* A sliding-window **rate limiter** keeps calls under 8/s, 300/min and 1,700 per 30 min, and a 429 triggers an
  automatic back-off instead of hammering the API.
* Quotes carry a timestamp, so each alert is recorded with `quote_age_s` and `spot_age_s` (data staleness) and
  `fetch_ms` (how long the batch took). Check these columns first if an alert ever looks late.
* `DATA_MODE=chain` keeps the old per-name option-chain path (limited to 40 names).

## Fewer, better alerts
An alert now needs all of:
1. gap >= 7% **and** (two independent signal types agree **or** one type shows >= 10%);
2. gap >= 3x the option's bid-ask spread, spread <= 3%, premium >= Rs 6, open interest >= 1,000;
3. a **live re-quote** of the option and the underlying just before sending: the gap must still be >= ~6% at the
   live ask, otherwise nothing is sent (and the alert shows the live ask, not the snapshot ask);
4. at most 8 alerts per day (`MAX_ALERTS_PER_DAY`), at least 45 s apart, best score first when several appear in
   the same cycle.
Knobs: `STRONG_GAP`, `THRESHOLD`, `MAX_ALERTS_PER_DAY`, `CONFIRM` in `scanner.yml`. Loosen them if you get none.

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
* Rows in `data/signals_YYYY-MM-DD.csv`: `BUY` / `EXIT` for your trade, `SHADOW_OPEN` / `SHADOW_EXIT` for the opposite leg
  (its P/L is as a short: sold at bid, bought back at ask). `pair` links the two.
* After each shift the files are appended to a branch called **`records`** in your repo:
  ```
  git fetch origin records && git checkout origin/records -- data
  python -m gap_scanner.report data      # win rate / avg P/L by signal type, exit reason, symbol
  ```
  Load the CSVs in pandas/Excel for anything else. Each run also uploads a 30-day backup artifact.
* P/L is at the bid on exit, before brokerage, STT, charges and slippage.
* At 15:15 you get a Telegram day summary. Set `OPS_MESSAGES=0` in `scanner.yml` if you want BUY and SL alerts only.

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
* A ~10 s cycle still misses gaps that close in a few seconds. The real fix is Upstox's WebSocket market feed
  (push, milliseconds); this repo does not use it yet. Treat it as a screener.
* The first and last minutes of the session are noisy; the research code originally skipped 5 min at each end.
  Change `SESSION_START` / `SESSION_END` in `scanner.yml` if you want that back.

## Run locally
```
pip install -r requirements-dev.txt
pytest
cp .env.example .env   # fill in, keep DRY_RUN=1
export $(grep -v '^#' .env | xargs) && python -m gap_scanner.scanner
```
