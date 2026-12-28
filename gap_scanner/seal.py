"""Seals: proof that every recorded signal existed at the moment it was recorded.

Each BUY / EXIT row is written as one JSON line (with a random nonce) to data/seals_YYYY-MM-DD.jsonl.
Its seal is   seal_n = sha256(seal_{n-1} + "\\n" + line_n)   (seal_0 = 64 zeros), so every seal also locks
everything before it: a deleted or edited row breaks every later seal.

The seal (not the line) is posted at once to a public Telegram channel, whose server timestamp nobody can
change, and appended to data/chain.txt ("seq ts seal message_id"). The lines themselves stay encrypted in
the public repo and are published 30 days later; anyone can then recompute the seals and compare them
with the Telegram posts. The website does this in the visitor's browser.
"""
import datetime as dt
import hashlib
import json
import logging
import os
import secrets

import requests

try:
    from . import cards
except ImportError:                       # run as a plain script
    import cards

log = logging.getLogger("gap")
GENESIS = "0" * 64


class Sealer:
    def __init__(self, data_dir, bot_token="", chat_id="", dry_run=False, now=None):
        self.data_dir, self.bot, self.chat, self.dry = data_dir, bot_token, chat_id, dry_run
        self.now = now or (lambda: dt.datetime.now(dt.timezone(dt.timedelta(hours=5, minutes=30))))
        self.chain_path = os.path.join(data_dir, "chain.txt")
        self.seq, self.prev = 0, GENESIS
        try:
            with open(self.chain_path) as f:
                last = [ln for ln in f.read().splitlines() if ln.strip()][-1].split()
            self.seq, self.prev = int(last[0]), last[2]
        except (OSError, IndexError, ValueError):
            pass

    @property
    def enabled(self):
        return bool(self.chat)

    def seal(self, row):
        """Seal one row. Returns 'seq' (str) or '' if sealing is off or failed."""
        if not self.enabled:
            return ""
        try:
            seq = self.seq + 1
            line = json.dumps({"seq": seq, "row": row, "nonce": secrets.token_hex(16)},
                              sort_keys=True, separators=(",", ":"), ensure_ascii=False)
            digest = hashlib.sha256((self.prev + "\n" + line).encode("utf-8")).hexdigest()
            os.makedirs(self.data_dir, exist_ok=True)
            day = str(row.get("ts", ""))[:10] or self.now().date().isoformat()
            with open(os.path.join(self.data_dir, f"seals_{day}.jsonl"), "a", encoding="utf-8") as f:
                f.write(line + "\n")
            now = self.now()
            stamp = now.strftime("%Y-%m-%d %H:%M:%S IST")
            opens = (now + dt.timedelta(days=30)).strftime("%d %b %Y").lstrip("0")
            card = None
            try:
                card = cards.sealed_card(seq, now.strftime("%d %b %Y, %H:%M:%S IST").lstrip("0"), digest, opens,
                                         os.environ.get("SITE_URL", ""))
            except Exception as e:                 # a card is decoration: the text seal still goes out
                log.warning("seal card failed: %s", e)
            msg_id = self._post(f"Bramashtra seal #{seq}\n{stamp}\n{digest}\nOpens on {opens}", card)
            with open(self.chain_path, "a") as f:
                f.write(f"{seq} {now.isoformat(timespec='seconds')} {digest} {msg_id or '-'}\n")   # same moment as the card
            self.seq, self.prev = seq, digest
            return str(seq)
        except Exception as e:                    # sealing must never stop the scanner
            log.warning("seal failed: %s", e)
            return ""

    def _post(self, text, image=None):
        if self.dry or not self.bot:
            print("[SEAL]\n" + text, flush=True)
            return ""
        try:
            if image:
                r = requests.post(f"https://api.telegram.org/bot{self.bot}/sendPhoto",
                                  data={"chat_id": self.chat, "caption": text},
                                  files={"photo": ("seal.png", image, "image/png")}, timeout=20).json()
            else:
                r = requests.post(f"https://api.telegram.org/bot{self.bot}/sendMessage",
                                  json={"chat_id": self.chat, "text": text}, timeout=10).json()
            return str(r.get("result", {}).get("message_id", "")) if r.get("ok") else ""
        except Exception as e:
            log.warning("seal post failed: %s", e)
            return ""
