/* Bramashtra personal chart replay.
   Runs in the browser. Birth details never leave the visitor's device.
   Rule (classic personal muhurta): a past signal counts as "picked by your chart" when, at the
   moment of the signal, BOTH Tara Bala and Chandra Bala from the visitor's natal Moon are favourable.
   This is a traditional astrological rule with no proven effect on prices. */
(function (root) {
  var A = root.Astronomy || (typeof require !== "undefined" ? require("astronomy-engine") : null);

  var NAKSHATRAS = ["Ashwini", "Bharani", "Krittika", "Rohini", "Mrigashira", "Ardra", "Punarvasu", "Pushya",
    "Ashlesha", "Magha", "Purva Phalguni", "Uttara Phalguni", "Hasta", "Chitra", "Swati", "Vishakha", "Anuradha",
    "Jyeshtha", "Mula", "Purva Ashadha", "Uttara Ashadha", "Shravana", "Dhanishta", "Shatabhisha",
    "Purva Bhadrapada", "Uttara Bhadrapada", "Revati"];
  var RASHIS = ["Mesha", "Vrishabha", "Mithuna", "Karka", "Simha", "Kanya", "Tula", "Vrishchika", "Dhanu",
    "Makara", "Kumbha", "Meena"];
  var TARAS = ["Janma", "Sampat", "Vipat", "Kshema", "Pratyari", "Sadhana", "Naidhana", "Mitra", "Param Mitra"];
  var GOOD_TARA = { 2: 1, 4: 1, 6: 1, 8: 1, 9: 1 };
  var GOOD_CHANDRA = { 1: 1, 3: 1, 6: 1, 7: 1, 10: 1, 11: 1 };

  function lahiri(date) {                       // Lahiri ayanamsa, degrees (good to ~0.01 deg for 1900-2100)
    var years = (date.getTime() - Date.UTC(2000, 0, 1, 12)) / (365.25 * 864e5);
    return 23.8530 + 0.0139694 * years;
  }

  function moonSidereal(date) {
    var lon = A.EclipticGeoMoon(date).lon - lahiri(date);
    return ((lon % 360) + 360) % 360;
  }

  function moonPlace(date) {
    var lon = moonSidereal(date);
    return { lon: lon, nak: Math.floor(lon / (360 / 27)), rashi: Math.floor(lon / 30) };
  }

  /* Local wall-clock time in an IANA zone -> UTC Date */
  function zonedToUtc(dateStr, timeStr, tz) {
    var d = dateStr.split("-").map(Number), t = (timeStr || "12:00").split(":").map(Number);
    var guess = Date.UTC(d[0], d[1] - 1, d[2], t[0], t[1] || 0);
    for (var i = 0; i < 3; i++) {
      var off = tzOffsetMin(new Date(guess), tz);
      guess = Date.UTC(d[0], d[1] - 1, d[2], t[0], t[1] || 0) - off * 6e4;
    }
    return new Date(guess);
  }

  function tzOffsetMin(date, tz) {
    var p = {};
    new Intl.DateTimeFormat("en-US", { timeZone: tz, hourCycle: "h23", year: "numeric", month: "2-digit",
      day: "2-digit", hour: "2-digit", minute: "2-digit", second: "2-digit" })
      .formatToParts(date).forEach(function (x) { p[x.type] = x.value; });
    var asUtc = Date.UTC(+p.year, +p.month - 1, +p.day, +p.hour % 24, +p.minute, +p.second);
    return Math.round((asUtc - date.getTime()) / 6e4);
  }

  function natal(birthUtc) {
    var m = moonPlace(birthUtc);
    return { nak: m.nak, rashi: m.rashi, nakName: NAKSHATRAS[m.nak], rashiName: RASHIS[m.rashi] };
  }

  function balas(nat, when) {
    var m = moonPlace(when);
    var tara = ((m.nak - nat.nak + 27) % 27) % 9 + 1;
    var house = ((m.rashi - nat.rashi + 12) % 12) + 1;
    return { tara: tara, taraName: TARAS[tara - 1], taraGood: !!GOOD_TARA[tara],
      house: house, chandraGood: !!GOOD_CHANDRA[house],
      picked: !!GOOD_TARA[tara] && !!GOOD_CHANDRA[house], moonNak: NAKSHATRAS[m.nak] };
  }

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

  function replay(nat, list) {
    var tagged = list.map(function (t) { var b = balas(nat, t.when); b.trade = t; return b; });
    return { all: stats(list),
      picked: stats(tagged.filter(function (x) { return x.picked; }).map(function (x) { return x.trade; })),
      skipped: stats(tagged.filter(function (x) { return !x.picked; }).map(function (x) { return x.trade; })),
      rows: tagged };
  }

  var api = { natal: natal, balas: balas, zonedToUtc: zonedToUtc, parseCSV: parseCSV, trades: trades,
    stats: stats, replay: replay, moonSidereal: moonSidereal, NAKSHATRAS: NAKSHATRAS, RASHIS: RASHIS };
  if (typeof module !== "undefined" && module.exports) module.exports = api; else root.Replay = api;
})(typeof window !== "undefined" ? window : globalThis);
