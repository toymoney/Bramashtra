"""Post an "opened capsule" card to the public seal channel for every trade in the seal files given.

Run by scripts/release_records.sh right after it publishes a day that is 30 days old. Each card replies
to that trade's original sealed post, so the sealed capsule and its opening sit together in the channel.
Wins and losses are all posted: every seal opens.

usage: python3 post_reveals.py CHAIN_TXT SEALS_JSONL [SEALS_JSONL ...]
env:   TG (bot token), SEAL_CHAT_ID, SITE_URL (optional), REVEAL_DELAY (seconds between posts, default 3)
"""
import datetime as dt
import json
import os
import sys
import time

import requests

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "gap_scanner"))
import cards  # noqa: E402


def load_chain(path):
    chain = {}
    for ln in open(path, encoding="utf-8"):
        p = ln.split()
        if len(p) >= 4:
            chain[int(p[0])] = {"ts": p[1], "msg": p[3]}
    return chain


def trades(paths):
    """(buy, exit) pairs in time order, from the sealed lines."""
    lines = []
    for path in paths:
        for ln in open(path, encoding="utf-8"):
            if ln.strip():
                lines.append(json.loads(ln))
    lines.sort(key=lambda o: o["seq"])
    open_buys, out = {}, []
    for o in lines:
        r = o["row"]
        if r.get("event") == "BUY":
            open_buys[r.get("label")] = o
        elif r.get("event") == "EXIT" and r.get("label") in open_buys and r.get("pnl_pct") not in ("", None):
            out.append((open_buys.pop(r["label"]), o))
    return out


def nice(ts):
    try:
        return dt.datetime.fromisoformat(ts).strftime("%d %b %Y, %H:%M").lstrip("0")
    except ValueError:
        return ts


def main(argv):
    bot, chat = os.environ.get("TG", ""), os.environ.get("SEAL_CHAT_ID", "")
    if not (bot and chat):
        print("TG / SEAL_CHAT_ID not set: no reveal posts")
        return 0
    chain, site = load_chain(argv[1]), os.environ.get("SITE_URL", "")
    delay = float(os.environ.get("REVEAL_DELAY", "3"))
    sent = 0
    for buy, ex in trades(argv[2:]):
        b, e = buy["row"], ex["row"]
        pnl = float(e["pnl_pct"])
        card = cards.opened_card(buy["seq"], b.get("label", ""), nice(b.get("ts", "")), float(b.get("entry") or 0),
                                 float(e.get("exit_px") or 0), pnl, e.get("reason", ""), site)
        caption = (f"Capsule #{buy['seq']} opened: {b.get('label', '')}\n"
                   f"Entry Rs {float(b.get('entry') or 0):.2f} → exit Rs {float(e.get('exit_px') or 0):.2f} · "
                   f"{'+' if pnl > 0 else ''}{pnl:.2f}% · {e.get('reason', '')}\n"
                   f"Sealed {nice(b.get('ts', ''))}, exit sealed as #{ex['seq']}")
        data = {"chat_id": chat, "caption": caption}
        reply_to = chain.get(buy["seq"], {}).get("msg", "-")
        if reply_to not in ("", "-"):
            data["reply_parameters"] = json.dumps({"message_id": int(reply_to), "allow_sending_without_reply": True})
        try:
            r = requests.post(f"https://api.telegram.org/bot{bot}/sendPhoto", data=data,
                              files={"photo": ("opened.png", card, "image/png")}, timeout=20).json()
            sent += bool(r.get("ok"))
            if not r.get("ok"):
                print("telegram:", r.get("description"))
        except Exception as err:
            print("post failed:", err)
        time.sleep(delay)
    print(f"posted {sent} reveal card(s)")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
