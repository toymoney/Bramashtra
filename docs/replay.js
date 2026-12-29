/* Reads the published records in the visitor's browser: pairs each entry with its exit. */
(function (root) {
  /* ---------- records ---------- */
  function parseCSV(text) {
    var rows = [], row = [], f = "", q = false;
    for (var i = 0; i < text.length; i++) {
      var c = text[i];
      if (q) {
        if (c === '"') { if (text[i + 1] === '"') { f += '"'; i++; } else q = false; }
        else f += c;
      } else if (c === '"') q = true;
      else if (c === ",") { row.push(f); f = ""; }
      else if (c === "\n" || c === "\r") {
        if (c === "\r" && text[i + 1] === "\n") i++;
        row.push(f); f = ""; if (row.length > 1 || row[0] !== "") rows.push(row); row = [];
      } else f += c;
    }
    if (f !== "" || row.length) { row.push(f); rows.push(row); }
    var head = rows.shift() || [];
    return rows.map(function (r) { var o = {}; head.forEach(function (h, j) { o[h] = r[j] || ""; }); return o; });
  }

  /* BUY rows paired with the EXIT that closed them. Only trades whose BUY is at least minAgeDays old. */
  function trades(rows, now, minAgeDays) {
    rows = rows.slice().sort(function (a, b) { return a.ts < b.ts ? -1 : a.ts > b.ts ? 1 : 0; });
    var open = {}, out = [], cutoff = now.getTime() - minAgeDays * 864e5;
    rows.forEach(function (r) {
      if (r.event === "BUY") open[r.label] = r;
      else if (r.event === "EXIT" && open[r.label]) {
        var b = open[r.label]; delete open[r.label];
        var t = new Date(b.ts);
        if (isNaN(t) || t.getTime() > cutoff || r.pnl_pct === "") return;
        out.push({ when: t, label: b.label, symbol: b.symbol, types: b.types, entry: +b.entry,
          exit: +r.exit_px, pnl: +r.pnl_pct, reason: r.reason, held: +r.held_s || 0,
          buyTs: b.ts, exitTs: r.ts });
      }
    });
    return out;
  }

  function stats(list) {
    if (!list.length) return { n: 0, win: null, avg: null };
    var w = list.filter(function (t) { return t.pnl > 0; }).length;
    var s = list.reduce(function (a, t) { return a + t.pnl; }, 0);
    return { n: list.length, win: 100 * w / list.length, avg: s / list.length };
  }

  var api = { parseCSV: parseCSV, trades: trades, stats: stats };
  if (typeof module !== "undefined" && module.exports) module.exports = api; else root.Replay = api;
})(typeof window !== "undefined" ? window : globalThis);
