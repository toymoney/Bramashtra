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
            stamp = self.now().strftime("%Y-%m-%d %H:%M:%S IST")
            msg_id = self._post(f"Bramashtra seal #{seq}\n{stamp}\n{digest}")
            with open(self.chain_path, "a") as f:
                f.write(f"{seq} {self.now().isoformat(timespec='seconds')} {digest} {msg_id or '-'}\n")
            self.seq, self.prev = seq, digest
            return str(seq)
        except Exception as e:                    # sealing must never stop the scanner
            log.warning("seal failed: %s", e)
            return ""

    def _post(self, text):
        if self.dry or not self.bot:
            print("[SEAL]\n" + text, flush=True)
            return ""
        try:
            r = requests.post(f"https://api.telegram.org/bot{self.bot}/sendMessage",
                              json={"chat_id": self.chat, "text": text}, timeout=10).json()
            return str(r.get("result", {}).get("message_id", "")) if r.get("ok") else ""
        except Exception as e:
            log.warning("seal post failed: %s", e)
            return ""
