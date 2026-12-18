"""Summarise recorded signals: python -m gap_scanner.report [file_or_folder]   (default: data/)
Reads every signals_*.csv. P/L is measured at the BID on exit, BEFORE brokerage, STT, charges, slippage."""
import csv, sys, glob, os, collections

def load(path):
    files = sorted(glob.glob(os.path.join(path, "signals_*.csv"))) if os.path.isdir(path) else [path]
    rows = []
    for f in files:
        rows += list(csv.DictReader(open(f)))
    return rows

def main(path="data"):
    allrows = load(path)
    rows = [r for r in allrows if r["event"] == "EXIT" and r["pnl_pct"] != ""]
    if not rows:
        print("no closed signals yet")
        return
    groups = collections.defaultdict(list)
    for r in allrows:      # opposite leg, recorded as a short (sold at bid, bought back at ask)
        if r["event"] == "SHADOW_EXIT" and r["pnl_pct"] != "":
            groups["shadow(opposite short): ALL"].append(float(r["pnl_pct"]))
            groups["shadow exit:" + r["reason"]].append(float(r["pnl_pct"]))
    for r in rows:
        v = float(r["pnl_pct"])
        if r.get("astro_state"):
            groups["astro:" + r["astro_state"]].append(v)      # allowed (sent) vs blocked (silent paper trade)
        groups["ALL"].append(v)
        groups["type:" + r["types"]].append(v)
        groups["exit:" + r["reason"]].append(v)
        groups["symbol:" + r["symbol"]].append(v)
    print(f"{'group':30} {'n':>4} {'win%':>6} {'avg P/L%':>9} {'worst%':>7}")
    for k, v in sorted(groups.items()):
        print(f"{k:30} {len(v):4d} {100*sum(x>0 for x in v)/len(v):6.1f} {sum(v)/len(v):9.2f} {min(v):7.2f}")

if __name__ == "__main__":
    main(*sys.argv[1:])
