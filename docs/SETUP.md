# Bramashtra website — free setup

**Live address: https://bramashtra.bramashtra.workers.dev** (Cloudflare Worker `bramashtra`, KV namespace `bramashtra`,
daily report at 16:00 IST). The worker serves the website straight from this repo's `docs/` folder, so any change pushed
to GitHub is live within 5 minutes. The worker only still needs three settings, added in the Cloudflare dashboard
(Workers & Pages → bramashtra → Settings → Variables and Secrets):

| Name | Type | Value |
| --- | --- | --- |
| `BOT_TOKEN` | Secret | token of the sign-up bot from @BotFather |
| `ADMIN_CHAT_ID` | Text | your Telegram Id from @userinfobot (sign-up alerts and the daily report) |
| `SEAL_CHANNEL` | Text | your public seal channel's name without @ |

Then open the site once: the Telegram webhook connects by itself.

The steps below are the manual route, kept for reference (for example to host a copy on GitHub Pages).


Everything runs on free plans:

| Part | Free service | What it does |
| --- | --- | --- |
| Website (`docs/`) | GitHub Pages | The site and the personal chart replay (runs in the visitor's browser) |
| Sign-up server (`worker/worker.js`) | Cloudflare Workers + KV | Mobile verification through Telegram, one account per number, your daily report |
| Records | This repo's `records` branch | Past signals: encrypted for 30 days, then published with their seals |

No SMS service is used. Visitors verify their mobile number by tapping "Share my mobile number" in your Telegram bot.
Telegram confirms the number belongs to that Telegram account, so one person can't make many accounts with fake numbers.

---

## Step 1 — Telegram bot (3 minutes)

1. In Telegram, open **@BotFather** → `/newbot` → pick a name and a username ending in `bot`
   (for example `BramashtraReplayBot`). Copy the **token**.
2. Open **@userinfobot** and press Start. Copy your numeric **Id**: that's your `ADMIN_CHAT_ID`.
3. Open your new bot and press **Start** once, so it's allowed to message you.

You can reuse the scanner's existing bot, but a separate bot keeps sign-ups apart from alerts.

## Step 2 — Cloudflare Worker (8 minutes)

1. Sign up free at **dash.cloudflare.com** (no card).
2. **Workers & Pages → Create → Create Worker**. Name it `bramashtra` → **Deploy**.
3. **Edit code**: delete everything, paste all of `worker/worker.js`, **Deploy**.
4. **Storage & Databases → KV → Create namespace** named `bramashtra`.
5. Back in the worker: **Settings → Bindings → Add → KV namespace**. Variable name `DB`, namespace `bramashtra`.
6. **Settings → Variables and Secrets → Add**:

   | Name | Type | Value |
   | --- | --- | --- |
   | `BOT_TOKEN` | Secret | the token from BotFather |
   | `ADMIN_CHAT_ID` | Text | your Id from @userinfobot |
   | `TOKEN_SECRET` | Secret | any long random text (30+ characters) |
   | `SETUP_KEY` | Secret | any random word you'll use once below |
   | `SITE_ORIGIN` | Text | `https://toymoney.github.io` (your GitHub Pages address) |

7. **Settings → Trigger events → Add → Cron**: `30 10 * * *` (your sign-up report every day at 4:00 PM IST).
8. Copy the worker's address (like `https://bramashtra.yourname.workers.dev`) and open this once in a browser:
   `https://bramashtra.yourname.workers.dev/setup?key=YOUR_SETUP_KEY`
   You should see `"ok":true` and your bot's username. This connects the bot to the worker.

## Step 3 — Website on GitHub Pages (2 minutes)

The website lives in this repository's `docs/` folder.

1. Open `docs/index.html` on GitHub → pencil icon → change the settings lines near the top:
   ```
   WORKER_URL: "https://bramashtra.yourname.workers.dev",
   BOT_USERNAME: "BramashtraReplayBot",
   SEAL_CHANNEL: "bramashtra_seals",
   ```
   Commit.
2. **Settings → Pages → Build and deployment**: Source "Deploy from a branch", branch `main`, folder `/docs` → Save.
3. After about a minute the site is live at `https://toymoney.github.io/Bramashtra/`.
   Use `https://toymoney.github.io` as the worker's `SITE_ORIGIN`.

## Step 4 — Test it

1. Open the site on your phone → **Verify with Telegram** → tap **Share my mobile number** in the bot → go back to the site.
2. Fill in your details → **Save and run my replay**.
3. You get a "New sign-up" message on Telegram. The daily report arrives at 4 PM.

---

## What happens when

* **Replay:** it shows only signals at least 30 days old. Your first records are from 14 Dec 2026, so replays fill in from
  **13 Jan 2027** and grow every day. Until then the site says the date by itself.
* **One account per number:** a number that already has an account can sign in again only from the same Telegram account.
* **Privacy:** name, full name, city and broker are stored in Cloudflare with the verified number. Date, time and place of
  birth never leave the visitor's browser; only the place name is looked up on Open-Meteo's free geocoding service to find
  its time zone.
* **The personal rule:** a past signal is "picked" when Tara Bala and Chandra Bala from the visitor's birth Moon are both
  favourable at that moment. Moon positions match the Swiss Ephemeris (Lahiri) to within 0.01°.

## Free plan limits (far above what you'll need at first)

* Cloudflare Workers: 100,000 requests a day. KV: 100,000 reads and 1,000 writes a day (a sign-up uses about 6 writes,
  so roughly 150 new sign-ups a day).
* GitHub API: each visitor's browser may read the records 60 times an hour.

## Seals (why visitors can trust the record)

Every BUY and EXIT the scanner records gets a seal (a SHA-256 fingerprint chained to the one before it), posted at once
to your public seal channel. The records stay encrypted in the repo for 30 days, then the `release-records` workflow
publishes them, and the website recomputes every seal in the visitor's browser:

* ✓ with a link to the Telegram post from that day when the trade matches its seals;
* ✗ when anything was edited; a red note when a sealed trade is missing.

The website's chart rule (`docs/replay.js`) is sealed too, by the `seal-rule` workflow, each time it changes.

## Keep it legal

The site is free, shows no live calls, uses only signals 30+ days old, and makes no profit claims. Keep it that way:
don't post today's signals on the site or in a public channel, and don't add paid plans without a SEBI-registered partner
or your own RA registration. Not legal advice; check with a SEBI compliance consultant before any change that charges money.
