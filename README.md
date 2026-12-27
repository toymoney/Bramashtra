# option-gap-alert (Bramashtra)

## Setup after the Dec 2026 update: add these secrets once

**Settings → Secrets and variables → Actions → New repository secret**

| Secret | Value | What it does |
| --- | --- | --- |
| `BIRTH_DATE` | `1989-09-13` | your birth date, for alerts filtered by your own chart |
| `BIRTH_TIME` | `10:50` | your birth time (IST) |
| `RECORDS_KEY` | any long random text, kept safe | encrypts today's records in this public repo until they are 30 days old |
| `SEAL_CHAT_ID` | `@your_public_channel` | public Telegram channel for the seals; add your scanner bot to it as an admin |

Birth details stay in secrets, never in the code, because this repository is public.

## What the update changed

* **Far fewer alerts.** The quality filters are on again: at least 3 lots at the best bid and ask, spread at most 3%,
  last trade within 4% of the quote, gap at least 3x the spread, two signal types agreeing or a gap of at least 10%,
  premium at least Rs 5, and one signal per stock per day.
* **Your own chart.** `ASTRO_PERSONAL=select`: an alert is sent only when, at that moment, both Tara Bala and Chandra
  Bala from your birth Moon (Dhanishta nakshatra, Makara rashi) are favourable. Every alert shows the reading. The
  company-level astrology now only adds words (`ASTRO_MODE=tag`). No study shows either predicts prices.
* **Risk rules on sent alerts.** One trade at a time. A target ends the day. After two stop-losses in a day, alerts pause
  for 0 to 2 days (random length) with a message saying so. Signals that are not sent are still recorded as paper trades.
* **Records fixed.** Each shift now continues the day's file instead of overwriting it.
* **Seals and quiet logs.** Every recorded BUY / EXIT is sealed in the public channel at once; records are published
  30 days later (`release-records` workflow). The public Actions log no longer shows trades (`LOG_LEVEL=WARNING`).
* **Website** in `docs/` (free chart replay, sign-up through Telegram, seal checks). Setup: [docs/SETUP.md](docs/SETUP.md).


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

## Time to enter (entry hold + exit hold)
Live results showed gaps closing within the same minute as the BUY alert (PRESTIGE bought and TARGET HIT both at
12:53), which no human can trade. Two holds fix that:
* **Entry hold:** a gap must persist for `ENTRY_HOLD_SEC=20` seconds and be seen in at least `ENTRY_MIN_OBS=2` cycles
  before the BUY alert is sent. A quote that flickers for a few seconds never alerts. Names with a gap being confirmed
  are polled every cycle. The CSV column `seen_s` shows how long each gap had persisted.
* **Exit hold:** no exit alert for `MIN_HOLD_SEC=60` seconds after the BUY, so you have time to enter. The one
  exception is an emergency stop if the bid falls `EMERGENCY_SL_PCT=15%` below the entry. After the hold the usual
  exit rules apply, and the time stop is now `TIME_STOP_SEC=300` (was 120).
* A time stop that closes **at a profit** is now `TIME EXIT: EXIT ...` (before it was printed as an SL ALERT).
Set `ENTRY_HOLD_SEC=0 ENTRY_MIN_OBS=1 MIN_HOLD_SEC=0` to get the old instant behaviour.
Trade-off: the alert arrives 20-30 s later and gaps that close faster than that are no longer alerted.

## Alert filter
**The only entry filter is the 7% gap** (fair value vs ask, from a SMILE or STALE signal; PARITY only confirms).
Everything else is OFF by default and can be switched back on in `scanner.yml`:
`MIN_LOTS` (3-lot bid/ask size), `MAX_SPREAD_PCT`, `MIN_OI`, `LTP_BAND`, `MAX_QUOTE_AGE_SEC`, `RV_FILTER`,
`STRONG_GAP`, `MIN_GAP_SPREAD_MULT`, `CONFIRM`, `MAX_ALERTS_PER_DAY`, `MIN_ALERT_GAP_SEC`, `MAX_OPEN`.
Still in place: a quote needs a bid and an ask to be priced at all, one alert per underlying at a time, a 5-minute
cooldown per option after an exit, and the honest exit labels. `MAX_HOT=80` only decides how often a name is polled
(API budget); it never blocks an alert. With the size/last-price protections off, an orphan one-lot quote can again
produce an alert at a price you cannot get.

## Astrology (`gap_scanner/astro.py`) - every option analysed, shown in words
**No evidence supports it.** The 7% gap does not depend on it. It is a transparent, switchable rule set; blocked
signals are still followed as silent paper trades so your records show whether it helps.

Each option that passes the 7% gap is analysed **as a call or a put**, at the moment of the signal:
* **Direction:** a reading of bullish / bearish / mixed for *that company today*, from the market mood (waxing or
  waning Moon, Moon nakshatra, benefic or malefic hora, Mercury retrograde, Panchak), the sector's planet (a strong
  karaka leans bullish, a weak one bearish) and the company's own Moon balas (listing chart and name star).
  A **call must be supported by a bullish reading and a put by a bearish one.** An option that goes against the
  reading can never be Favourable. Each part is marked "leans bullish / bearish / neutral" so you can see the pull.
* **Time and place:** Rahu Kaal, Yamaganda, Gulika, Abhijit, Choghadiya, hora, panchang quality, the HQ city's
  direction against the weekday's Disha Shool and the HQ's local muhurta.
* **Title:** name numerology (ruling planet and its strength today) and name star.
* **Option:** moneyness, the strike's ruling planet, and the character of the expiry day.

Example alert (words only; the CSV keeps the numbers):
```
BUY GODREJPROP 1840 PE at 36.00
Target 38.85 , SL next alert
Astro: Favourable - supports this put (bearish reading for this company today)
Sector: Mars strong for realty sector (leans bullish)
Mood: waning Moon, Mars hora (pressure), Moon in Magha (leans bearish)
Time: Shubh time, Yamaganda (avoid)
Place: HQ Mumbai (same city as NSE)
Title: name ruled by Rahu (moderate) (neutral)
Option: at the money; strike ruled by Rahu (moderate); expiry on a Tuesday (Mars day) looks uneasy
```
`ASTRO_MODE`: `select` (default: only **Favourable** is sent) | `gate` (drop only **Avoid**) | `tag` (never block, just
add the words) | `off`. `ASTRO_REQUIRE_ALIGN=1` (default) means Favourable needs an actively supporting reading;
set 0 to also allow "mixed" readings. `ASTRO_TAG=0` removes the astro text. `ASTRO_MIN` / `ASTRO_BLOCK` are the
internal thresholds. The pre-market **ASTRO PLAN** lists strong planets, market mood, strong sectors (calls favoured),
weak sectors (puts favoured), best/avoid times and favoured/avoid companies.

Calibration: the company and sector terms lean positive, which first made puts almost never qualify, so they are
centred. In a 1,500-sample check the reading was bullish 27%, bearish 27%, mixed 46%; with `select` + alignment about
21% of calls and 16% of puts came out Favourable. `tests/test_astro.py` keeps calls and puts balanced.
Compare `astro:allowed` and `astro:blocked` in `python -m gap_scanner.report data` before trusting it.

**Data to check:** `companies.csv` (sector, HQ city for ~230 F&O names) is from my own knowledge; verify and edit.
Add listing dates to `company_profiles.csv` for the listing-chart part on more names.

## Time to enter (entry hold + exit hold)
Live results showed gaps closing within the same minute as the BUY alert (PRESTIGE bought and TARGET HIT both at
12:53), which no human can trade. Two holds fix that:
* **Entry hold:** a gap must persist for `ENTRY_HOLD_SEC=20` seconds and be seen in at least `ENTRY_MIN_OBS=2` cycles
  before the BUY alert is sent. A quote that flickers for a few seconds never alerts. Names with a gap being confirmed
  are polled every cycle. The CSV column `seen_s` shows how long each gap had persisted.
* **Exit hold:** no exit alert for `MIN_HOLD_SEC=60` seconds after the BUY, so you have time to enter. The one
  exception is an emergency stop if the bid falls `EMERGENCY_SL_PCT=15%` below the entry. After the hold the usual
  exit rules apply, and the time stop is now `TIME_STOP_SEC=300` (was 120).
* A time stop that closes **at a profit** is now `TIME EXIT: EXIT ...` (before it was printed as an SL ALERT).
Set `ENTRY_HOLD_SEC=0 ENTRY_MIN_OBS=1 MIN_HOLD_SEC=0` to get the old instant behaviour.
Trade-off: the alert arrives 20-30 s later and gaps that close faster than that are no longer alerted.

## Alert filter
**The only entry filter is the 7% gap** (fair value vs ask, from a SMILE or STALE signal; PARITY only confirms).
Everything else is OFF by default and can be switched back on in `scanner.yml`:
`MIN_LOTS` (3-lot bid/ask size), `MAX_SPREAD_PCT`, `MIN_OI`, `LTP_BAND`, `MAX_QUOTE_AGE_SEC`, `RV_FILTER`,
`STRONG_GAP`, `MIN_GAP_SPREAD_MULT`, `CONFIRM`, `MAX_ALERTS_PER_DAY`, `MIN_ALERT_GAP_SEC`, `MAX_OPEN`.
Still in place: a quote needs a bid and an ask to be priced at all, one alert per underlying at a time, a 5-minute
cooldown per option after an exit, and the honest exit labels. `MAX_HOT=80` only decides how often a name is polled
(API budget); it never blocks an alert. With the size/last-price protections off, an orphan one-lot quote can again
produce an alert at a price you cannot get.

## Astrology (`gap_scanner/astro.py`) - shown in words, never as scores
**No evidence supports it.** The 7% gap does not depend on it. It is a transparent, switchable rule set; blocked
signals are still followed as silent paper trades so your own records show whether it helps.

A BUY alert looks like:
```
BUY NTPC 360 CE at 4.35
Target 5.10 , SL next alert
Astro: Favourable - Sun strong for power sector; Labh time, Jupiter hora; HQ New Delhi direction fine; name ruled by Moon (strong)
```
Verdicts are **Favourable / Neutral / Avoid** with reasons. The numeric scores exist only in the CSV records.

How a company is judged (all at the moment of the signal):
* **Planet <-> sector:** today's strength of each planet (sign dignity, combustion, Moon brightness, weekday lord,
  the current planetary hora) is matched to the company's sector via `astro_data/sector_planets.csv`. Example: a strong
  Sun favours power, oil & gas, PSU banks, pharma and defence names; a weak Mercury counts against IT and telecom.
* **Best time:** Rahu Kaal / Yamaganda / Gulika, Abhijit, Choghadiya, hora, plus the day's panchang (tithi, Moon
  nakshatra class, yoga, karana, Sarvartha Siddhi, Panchak) and planets (Mercury retrograde, Moon with Saturn / Rahu /
  Jupiter).
* **Location:** the HQ city's direction from NSE against the weekday's Disha Shool, and the local muhurta at the HQ city
  (its own sunrise/sunset). Coordinates in `cities.csv`.
* **Title:** name numerology (Chaldean number -> ruling planet and how strong it is today) and the name nakshatra
  (starting syllable) against today's Moon. The name comes from `companies.csv`, or from the Upstox instrument master.
* **Listing chart:** Tara / Chandra Bala from the listing date for the companies in `company_profiles.csv`.

`ASTRO_MODE`: `select` (default: only **Favourable** companies are sent, so a strong Sun filters in the Sun-related
names among the day's candidates) | `gate` (drop only **Avoid**) | `tag` (never block, just add the words) | `off`.
`ASTRO_TAG=0` removes the astro line from alerts. `ASTRO_MIN` / `ASTRO_BLOCK` set the internal thresholds.
Before the open you get one **ASTRO PLAN** in words: strong/weak planets, favoured/avoid sectors, best and avoid times,
favoured/avoid companies. Try it: `python -m gap_scanner.astro 2026-12-14 NTPC TCS SBIN`.
In a test over 5 sessions x 4 times x 78 companies, about 38% of company/time combinations were Favourable, 42% Neutral
and 20% Avoid, so `select` removes most signals. Compare `astro:allowed` and `astro:blocked` in
`python -m gap_scanner.report data` before trusting it.

**Data to check:** `companies.csv` (sector, HQ city for ~230 F&O names) is from my own knowledge; verify and edit.
Add listing dates to `company_profiles.csv` if you want the listing-chart part for more names.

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
