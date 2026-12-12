"""Summarise data/signals.csv: python -m gap_scanner.report [path]
P/L is measured at the BID on exit, BEFORE brokerage, STT, exchange charges and slippage."""
import csv, sys, collections

def main(path="data/signals.csv"):
    rows = [r for r in csv.DictReader(open(path)) if r["event"] == "EXIT" and r["pnl_pct"] != ""]
    if not rows:
        print("no closed signals yet")
        return
    groups = collections.defaultdict(list)
    for r in rows:
        groups["ALL"].append(float(r["pnl_pct"]))
        groups[r["types"]].append(float(r["pnl_pct"]))
        groups["exit:" + r["reason"]].append(float(r["pnl_pct"]))
    print(f"{'group':28} {'n':>4} {'win%':>6} {'avg P/L%':>9} {'worst%':>7}")
    for k, v in sorted(groups.items()):
        print(f"{k:28} {len(v):4d} {100*sum(x>0 for x in v)/len(v):6.1f} {sum(v)/len(v):9.2f} {min(v):7.2f}")

if __name__ == "__main__":
    main(*sys.argv[1:])
