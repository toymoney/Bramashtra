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
| target | TARGET HIT | bid >= target (the lowest fair value among the triggered models) |
| gap closed | GAP CLOSED / SL ALERT | the ask has caught up with re-priced fair value: GAP CLOSED if the bid is at or above your entry, otherwise SL ALERT |
| price/time SL | SL ALERT | bid <= entry - 0.5 x expected gain, and that stop rises to entry over 120 s; hard time stop at 120 s |
| formula SL | SL ALERT | re-priced fair value (live smile) falls below your entry price: the edge is gone |
| IV SL | SL ALERT | the option's bid IV falls 10% (relative) below its entry IV |
| opposite leg | SL ALERT | the other leg at the same strike (BUY 24050 CE -> watch 24050 PE) reaches its fair value, or hits its own SL |

**Opposite leg:** for every BUY the opposite leg is recorded (never alerted) as a shadow short: entry = its bid,
fair value, SL. It is "armed" only if it was >2% above its fair at signal time (example: PE at 156, fair 135). When it
falls to fair (the gap closed through the PE, not through your CE) or rises to its SL, your BUY gets an exit alert.
Both legs are written to the CSV so you can compare them afterwards.

## Data feed and Upstox rate limits
The first version called the option chain once per name and hit `429` on almost every call. The second version
(batched quotes) still hit it about every 30 minutes (12:59, 13:29, 13:58 in the screenshots): the quotes API is
reported by Upstox staff as **1,000 calls per 30 minutes** (the docs page says 2,000), and 36 calls/min is ~1,080.

Now (`DATA_MODE=quotes`):
* The instrument master gives every strike's instrument key, so one request covers ~14 underlyings
  (~21 keys each, 300 keys per request).
* Only the **60 most liquid names** (ranked by ATM top-of-book size in lots) plus NIFTY / BANKNIFTY / SENSEX and
  names with an open trade are polled every cycle; everything else every 30th cycle. That is ~5 calls per cycle.
* The limiter allows **5/s, 150/min, 800 per 30 min** and the loop paces itself: a cycle never repeats faster than
  `calls_in_cycle x 1800 / 800` seconds, so the budget cannot be exhausted. The limiter's window is saved with the
  state, so a shift handover does not reset the count. If a 429 still happens: >= 20 s back-off, one notice per 30 min.
* Every alert is recorded with `quote_age_s`, `spot_age_s`, `fetch_ms` and `chain_ask`.

## Alert filters
**Removed (switches kept, all OFF by default):** "two signal types must agree or gap >= 10%" (`STRONG_GAP=0`),
"gap >= 3x spread" (`MIN_GAP_SPREAD_MULT=0`), the live re-quote before alerting (`CONFIRM=0`), and the daily cap /
45 s spacing / best-first ordering (`MAX_ALERTS_PER_DAY=0`, `MIN_ALERT_GAP_SEC=0`).

**Kept (liquidity and data sanity, no price filter):**
* gap >= 7% from SMILE or STALE (PARITY only confirms), the realised-vol regime check;
* best bid AND best ask each >= 3 lots (`MIN_LOTS`), spread <= 3%, open interest >= 1,000;
* last traded price within 4% of the bid/ask (`LTP_BAND`), quote and spot timestamps < 20 s old;
* exit price needs >= 1 lot on the bid; honest exit labels (TARGET HIT / GAP CLOSED / SL ALERT).

## Astrology overlay (`gap_scanner/astro.py`)
**No evidence supports it.** Nothing links planetary positions to whether a mispriced option converges; the 7% gap
signal does not depend on it. It is built as a transparent rule set that you can switch off, and it records enough to
let your own results decide.

Score = panchang + planets + time of day + the stock's own chart, computed with the Swiss Ephemeris (sidereal, Lahiri)
for the NSE location (Exchange Plaza, BKC, Mumbai):
* **Panchang:** tithi (Rikta / Amavasya negative), Moon nakshatra class (Kshipra/Mridu/Chara good, Tikshna bad),
  yoga (Vyatipata, Vaidhriti etc. negative), karana (Vishti/Bhadra negative), Sarvartha Siddhi (+), Panchak (-).
* **Planets:** Mercury retrograde, Moon with Saturn or Rahu/Ketu (-), Moon with Jupiter (+), Moon sign dignity.
* **Time of day:** Rahu Kaal -2, Yamaganda -1, Gulika -1, Abhijit +1.5, Choghadiya (Amrit +1.5 ... Kaal -1.5),
  planetary Hora (Jupiter/Venus +1 ... Saturn -1). All derived from that day's sunrise/sunset at NSE.
* **Stock:** from the company's listing date (`astro_data/company_profiles.csv`): Tara Bala and Chandra Bala of
  today's Moon against the listing Moon, and Disha Shool (the HQ city's direction from NSE vs. the weekday's
  forbidden direction; HQ coordinates in `astro_data/cities.csv`). Names without a row get 0.

`ASTRO_MODE`: `off` | `tag` (record only) | **`gate`** (default). In gate mode a signal whose total score is
<= `ASTRO_BLOCK` (-2) is **not sent**. It is still followed as a silent paper trade and recorded with
`astro_state=blocked`, so `python -m gap_scanner.report data` compares `astro:allowed` against `astro:blocked`.
The day summary also shows the blocked paper result. If the ephemeris fails, alerts are sent normally.
Before the market opens you get one **ASTRO PLAN** message: best windows, blocked windows, favourable/avoid stocks.
Try it any time: `python -m gap_scanner.astro 2026-12-14 TCS SWIGGY`.
Over 30 sessions the market-level part alone blocked about 25% of the 09:15-15:15 window on average, from 0% to
94% on individual days.

**Add your own companies:** append rows to `company_profiles.csv` (`symbol,listing_date,listing_time,hq_city`).
The sample rows are dates I am confident about; verify them. I do not have a reliable source for every F&O stock.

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
