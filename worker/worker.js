/* Bramashtra sign-up worker (Cloudflare Workers free plan + one KV namespace bound as DB).
   Verifies a mobile number through Telegram's "share contact" button: free, no SMS gateway.
   One account per mobile number. Daily sign-up report to the admin on Telegram (cron trigger).

   Variables / secrets (Worker > Settings > Variables):
     BOT_TOKEN       secret  token from @BotFather
     ADMIN_CHAT_ID   text    your Telegram chat id (reports go here)
     TOKEN_SECRET    secret  any long random string (signs login tokens)
     SETUP_KEY       secret  any random string (protects /setup)
     SITE_ORIGIN     text    only for a copy of the site hosted elsewhere, e.g. https://toymoney.github.io
     SEAL_CHANNEL    text    public seal channel name without @, shown on the site (optional)
     SITE_REPO       text    GitHub repo whose docs/ folder is the website (default toymoney/Bramashtra)
   The website itself is served by this worker straight from the repo's docs/ folder (main branch, or
   SITE_FALLBACK_REF until docs/ is on main), so a change on GitHub is live within 5 minutes. It needs no settings:
   the bot's username is read from Telegram, and the webhook is connected by itself on the first visit.
     GH_TOKEN        secret  GitHub fine-grained token, this repo only, "Actions: Read and write" (starts the scanner)
     SCANNER_REPO    text    repo with the scanner workflow (default toymoney/Bramashtra)
     UPI_ID          text    your UPI id for course payments (payments are off until it is set)
     PAYEE_NAME      text    name shown in the UPI app (default Bramashtra)
     COURSE_PRICE    text    course price in rupees (default 499)
   Course: lessons are stored in KV as course:1 ... course:N (markdown); course:index lists
   [{n, title, blurb, free}]. Paid lessons are served only to accounts the admin approved on Telegram.
   Binding: KV namespace -> variable name DB
   Cron triggers (UTC):
     40 3 * * MON-FRI 09:10 IST  start the scanner workflow (GitHub's own scheduler can run hours late)
     55 3 * * MON-FRI 09:25 IST  check it is running; if not, start it again and tell the admin on Telegram
     30 10 * * *    16:00 IST  daily sign-up report
*/

const CODE_TTL = 900;                 // a sign-in link is valid 15 minutes

export default {
  async fetch(req, env) {
    const url = new URL(req.url);
    if (req.method === "OPTIONS") return cors(env, new Response(null, { status: 204 }));
    try {
      if (url.pathname === "/tg" && req.method === "POST") return await telegramUpdate(req, env);
      if (url.pathname === "/setup") return await setup(url, env);
      if (url.pathname === "/start" && req.method === "POST") return cors(env, await startCode(env));
      if (url.pathname === "/status") return cors(env, await status(url, env));
      if (url.pathname === "/profile" && req.method === "POST") return cors(env, await profile(req, env));
      if (url.pathname === "/me") return cors(env, await me(req, env));
      if (url.pathname === "/config") return cors(env, await config(url, env));
      if (url.pathname === "/course") return cors(env, await courseIndex(req, env));
      if (url.pathname === "/kit") return cors(env, await kit(req, env));
      if (url.pathname === "/course/m") return cors(env, await courseModule(req, url, env));
      if (url.pathname === "/pay") return cors(env, await payInfo(req, env));
      if (url.pathname === "/pay/proof" && req.method === "POST") return cors(env, await payProof(req, env));
      if (req.method === "GET" && SITE_FILES[url.pathname]) return await sitePage(url.pathname, env);
      return cors(env, new Response("not found", { status: 404 }));
    } catch (e) {
      return cors(env, json({ ok: false, error: String(e.message || e) }, 500));
    }
  },
  async scheduled(event, env) {
    if (/^30 3 /.test(event.cron)) await startScanner(env, false);          // 09:00, waits for 09:15 (Cloudflare weekdays: MON-FRI; 1 = Sunday there)
    else if (/^(40|55) 3 /.test(event.cron)) await startScanner(env, true);      // 09:10 and 09:25: only if it is not running
    else await dailyReport(env);
  },
};

/* ---------- web endpoints ---------- */
async function startCode(env) {
  const code = randomId(16);
  await env.DB.put("code:" + code, JSON.stringify({ state: "new", t: Date.now() }), { expirationTtl: CODE_TTL });
  return json({ ok: true, code });
}

async function status(url, env) {
  const code = (url.searchParams.get("code") || "").replace(/[^A-Za-z0-9]/g, "");
  const raw = code && await env.DB.get("code:" + code);
  if (!raw) return json({ ok: false, state: "expired" });
  const c = JSON.parse(raw);
  if (c.state !== "verified") return json({ ok: true, state: c.state });
  await env.DB.delete("code:" + code);
  const user = JSON.parse(await env.DB.get("user:" + c.phone));
  const token = await sign(env, { p: c.phone, iat: Date.now() });
  return json({ ok: true, state: "verified", token, user: publicUser(user) });
}

async function profile(req, env) {
  const phone = await auth(req, env);
  if (!phone) return json({ ok: false, error: "not signed in" }, 401);
  const body = await req.json();
  const user = JSON.parse(await env.DB.get("user:" + phone));
  const first = !user.name;
  for (const k of ["name", "fullName", "city", "broker"]) {
    if (typeof body[k] === "string") user[k] = body[k].trim().slice(0, 80);
  }
  user.updated = new Date().toISOString();
  await env.DB.put("user:" + phone, JSON.stringify(user));
  if (first) {
    await tg(env, "sendMessage", { chat_id: env.ADMIN_CHAT_ID,
      text: `New sign-up: ${user.name || "-"} (${user.fullName || "-"})\n${mask(phone)} · ${user.city || "-"} · ${user.broker || "-"}` });
  }
  return json({ ok: true, user: publicUser(user) });
}

async function me(req, env) {
  const phone = await auth(req, env);
  if (!phone) return json({ ok: false }, 401);
  return json({ ok: true, user: publicUser(JSON.parse(await env.DB.get("user:" + phone))) });
}

/* ---------- the website, from the repo's docs/ folder ---------- */
const SITE_FILES = { "/": ["index.html", "text/html; charset=utf-8"], "/index.html": ["index.html", "text/html; charset=utf-8"],
  "/replay.js": ["replay.js", "application/javascript; charset=utf-8"] };
async function sitePage(path, env) {
  const [file, type] = SITE_FILES[path];
  const repo = env.SITE_REPO || "toymoney/Bramashtra";
  for (const ref of ["main", env.SITE_FALLBACK_REF].filter(Boolean)) {
    const r = await fetch(`https://raw.githubusercontent.com/${repo}/${ref}/docs/${file}`, { cf: { cacheTtl: 300, cacheEverything: true } });
    if (r.ok) return new Response(r.body, { headers: { "content-type": type, "cache-control": "public, max-age=300",
      "x-content-type-options": "nosniff" } });
  }
  return new Response("The website is being published. Please try again in a few minutes.", { status: 503 });
}

/* Bot username + seal channel for the website; connects the Telegram webhook the first time. */
async function config(url, env) {
  let bot = await env.DB.get("cfg:bot2");
  if (!bot && env.BOT_TOKEN) {
    const me = await tg(env, "getMe", {});
    if (me.ok) {
      bot = me.result.username;
      const hook = await tg(env, "setWebhook", { url: url.origin + "/tg", secret_token: await webhookSecret(env),
        allowed_updates: ["message", "callback_query"] });
      if (hook.ok) await env.DB.put("cfg:bot2", bot);
    }
  }
  return json({ ok: true, bot: bot || "", seal_channel: (env.SEAL_CHANNEL || "").replace(/^@/, "") });
}

/* ---------- Telegram bot ---------- */
async function telegramUpdate(req, env) {
  if (req.headers.get("X-Telegram-Bot-Api-Secret-Token") !== await webhookSecret(env)) {
    return new Response("forbidden", { status: 403 });
  }
  const u = await req.json();
  if (u.callback_query) return await payDecision(u.callback_query, env);
  const m = u.message;
  if (!m || !m.chat || m.chat.type !== "private") return new Response("ok");
  const chat = m.chat.id;

  if (m.text && m.text.startsWith("/start")) {
    const code = (m.text.split(" ")[1] || "").replace(/[^A-Za-z0-9]/g, "");
    const raw = code && await env.DB.get("code:" + code);
    if (!raw) {
      await tg(env, "sendMessage", { chat_id: chat, text: "Open the Bramashtra website and tap \"Verify with Telegram\" to sign in." });
      return new Response("ok");
    }
    await env.DB.put("code:" + code, JSON.stringify({ state: "waiting", chat, t: Date.now() }), { expirationTtl: CODE_TTL });
    await env.DB.put("chat:" + chat, code, { expirationTtl: CODE_TTL });
    await tg(env, "sendMessage", { chat_id: chat,
      text: "Tap the button below to share your mobile number. It is used only to keep one account per number.",
      reply_markup: { keyboard: [[{ text: "Share my mobile number", request_contact: true }]],
        one_time_keyboard: true, resize_keyboard: true } });
    return new Response("ok");
  }

  if (!m.contact) { await support(m, env); return new Response("ok"); }

  if (m.contact) {
    if (m.contact.user_id !== m.from.id) {
      await tg(env, "sendMessage", { chat_id: chat, text: "Please share your own number with the button." });
      return new Response("ok");
    }
    const code = await env.DB.get("chat:" + chat);
    if (!code) {
      await tg(env, "sendMessage", { chat_id: chat, text: "That sign-in link has expired. Tap \"Verify with Telegram\" on the website again.",
        reply_markup: { remove_keyboard: true } });
      return new Response("ok");
    }
    const phone = normPhone(m.contact.phone_number);
    const existing = await env.DB.get("user:" + phone);
    let user;
    if (existing) {
      user = JSON.parse(existing);
      if (user.tg !== m.from.id) {                       // same number, different Telegram account
        await tg(env, "sendMessage", { chat_id: chat, text: "This number already has an account.", reply_markup: { remove_keyboard: true } });
        return new Response("ok");
      }
    } else {
      user = { phone, tg: m.from.id, created: new Date().toISOString() };
      await env.DB.put("user:" + phone, JSON.stringify(user));
      await env.DB.put("index:" + user.created + ":" + phone, "1");
    }
    await env.DB.put("code:" + code, JSON.stringify({ state: "verified", phone, t: Date.now() }), { expirationTtl: CODE_TTL });
    await env.DB.delete("chat:" + chat);
    await tg(env, "sendMessage", { chat_id: chat, text: "Verified. Go back to the website to continue.",
      reply_markup: { remove_keyboard: true } });
  }
  return new Response("ok");
}

/* Buyers write to the bot, the owner gets it, and the owner's reply to that message goes back to the buyer. */
async function support(m, env) {
  const chat = String(m.chat.id), admin = String(env.ADMIN_CHAT_ID || "");
  if (!admin) return;
  if (chat === admin) {
    const to = /\[chat (\d+)\]\s*$/.exec((m.reply_to_message && m.reply_to_message.text) || "");
    if (!to) return;
    const sent = await tg(env, "copyMessage", { chat_id: to[1], from_chat_id: chat, message_id: m.message_id });
    await tg(env, "sendMessage", { chat_id: admin, text: sent.ok ? "Sent to the buyer." : "Could not send it. The buyer may have blocked the bot." });
    return;
  }
  const key = "help:" + chat, n = +(await env.DB.get(key) || 0);
  if (n >= 10) return;                                   // at most 10 messages a day from one person
  await env.DB.put(key, String(n + 1), { expirationTtl: 86400 });
  const who = [m.from.first_name, m.from.last_name].filter(Boolean).join(" ") + (m.from.username ? " @" + m.from.username : "");
  if (!m.text) await tg(env, "copyMessage", { chat_id: admin, from_chat_id: chat, message_id: m.message_id });
  await tg(env, "sendMessage", { chat_id: admin,
    text: `Message from ${who}\n\n${(m.text || "(sent a file or photo, see above)").slice(0, 3000)}\n\nReply to this message to answer.\n[chat ${chat}]` });
  if (n === 0) await tg(env, "sendMessage", { chat_id: chat, text: "Your message has reached us. The answer will come here.\nNever send passwords or keys." });
}

async function setup(url, env) {
  if (!env.SETUP_KEY || url.searchParams.get("key") !== env.SETUP_KEY) return new Response("forbidden", { status: 403 });
  const hook = await tg(env, "setWebhook", { url: url.origin + "/tg", secret_token: await webhookSecret(env),
    allowed_updates: ["message", "callback_query"] });
  const meBot = await tg(env, "getMe", {});
  return json({ webhook: hook, bot: meBot.result && meBot.result.username });
}

async function dailyReport(env) {
  const since = new Date(Date.now() - 864e5).toISOString();
  let total = 0, fresh = [], cursor;
  do {
    const page = await env.DB.list({ prefix: "index:", cursor });
    for (const k of page.keys) {
      total++;
      const created = k.name.slice(6, 30);
      if (created >= since) fresh.push(k.name.slice(31));
    }
    cursor = page.list_complete ? null : page.cursor;
  } while (cursor);
  const lines = [];
  for (const p of fresh.slice(0, 40)) {
    const u = JSON.parse(await env.DB.get("user:" + p) || "{}");
    lines.push(`• ${u.name || "-"} · ${mask(p)} · ${u.city || "-"} · ${u.broker || "-"}`);
  }
  let paidTotal = 0, paidNew = [], c2;
  do {
    const page = await env.DB.list({ prefix: "paidix:", cursor: c2 });
    for (const k of page.keys) {
      paidTotal++;
      if (k.name.slice(7, 31) >= since) paidNew.push(k.name.slice(32));
    }
    c2 = page.list_complete ? null : page.cursor;
  } while (c2);
  const paidLines = [];
  for (const p of paidNew.slice(0, 40)) {
    const u = JSON.parse(await env.DB.get("user:" + p) || "{}");
    paidLines.push(`• ${u.name || "-"} · ${mask(p)} · Rs ${(u.pay && u.pay.amount) || "-"} · UTR ${(u.pay && u.pay.utr) || "-"}`);
  }
  const pending = (await env.DB.list({ prefix: "pending:" })).keys.length;
  await tg(env, "sendMessage", { chat_id: env.ADMIN_CHAT_ID,
    text: `Bramashtra daily report\nTotal accounts: ${total}\nNew in last 24 h: ${fresh.length}` +
      (lines.length ? "\n" + lines.join("\n") : "") +
      `\n\nPaid course buyers: ${paidTotal}\nNew paid in last 24 h: ${paidNew.length}` +
      (paidLines.length ? "\n" + paidLines.join("\n") : "") +
      (pending ? `\nWaiting for your approval: ${pending}` : "") });
}

/* ---------- course ---------- */
async function courseList(env) {
  try { return JSON.parse(await env.DB.get("course:index") || "[]"); } catch { return []; }
}
async function courseIndex(req, env) {
  const phone = await auth(req, env);
  const user = phone ? JSON.parse(await env.DB.get("user:" + phone)) : null;
  const paid = !!(user && user.paid);
  const list = await courseList(env);
  return json({ ok: true, paid, signedIn: !!user, price: +(env.COURSE_PRICE || 499), payments: !!env.UPI_ID,
    status: user && user.pay ? user.pay.status : "none",
    modules: list.map((m) => ({ n: m.n, title: m.title, blurb: m.blurb, free: !!m.free, open: !!m.free || paid })) });
}
/* The setup files for a buyer's own GitHub account. */
async function kit(req, env) {
  const phone = await auth(req, env);
  const user = phone && JSON.parse(await env.DB.get("user:" + phone));
  if (!user) return json({ ok: false, error: "sign in" }, 401);
  if (!user.paid) return json({ ok: false, error: "locked" }, 403);
  const r = await fetch(`https://raw.githubusercontent.com/${env.SITE_REPO || "toymoney/Bramashtra"}/main/kit/bramashtra-setup.zip`);
  if (!r.ok) return json({ ok: false, error: "The files are not available right now." }, 503);
  return new Response(r.body, { headers: { "content-type": "application/zip", "cache-control": "no-store",
    "content-disposition": 'attachment; filename="bramashtra-setup.zip"' } });
}
async function courseModule(req, url, env) {
  const n = parseInt(url.searchParams.get("n"), 10);
  const m = (await courseList(env)).find((x) => x.n === n);
  if (!m) return json({ ok: false, error: "no such module" }, 404);
  if (!m.free) {
    const phone = await auth(req, env);
    const user = phone && JSON.parse(await env.DB.get("user:" + phone));
    if (!user) return json({ ok: false, error: "sign in" }, 401);
    if (!user.paid) return json({ ok: false, error: "locked" }, 403);
  }
  return json({ ok: true, n, title: m.title, md: await env.DB.get("course:" + n) || "" });
}

/* ---------- course payment: UPI QR + screenshot, approved by the admin on Telegram ---------- */
async function refCode(phone) {
  const h = new Uint8Array(await crypto.subtle.digest("SHA-256", new TextEncoder().encode("ref" + phone)));
  return "BRM" + Array.from(h.slice(0, 3), (b) => b.toString(16).padStart(2, "0")).join("").toUpperCase();
}
async function payInfo(req, env) {
  const phone = await auth(req, env);
  if (!phone) return json({ ok: false, error: "sign in" }, 401);
  const user = JSON.parse(await env.DB.get("user:" + phone));
  return json({ ok: true, payments: !!env.UPI_ID, upi: env.UPI_ID || "", payee: env.PAYEE_NAME || "Bramashtra",
    price: +(env.COURSE_PRICE || 499), ref: await refCode(phone), paid: !!user.paid,
    status: user.pay ? user.pay.status : "none" });
}
async function payProof(req, env) {
  const phone = await auth(req, env);
  if (!phone) return json({ ok: false, error: "Please sign in first." }, 401);
  if (!env.UPI_ID) return json({ ok: false, error: "Payments are not open yet." }, 400);
  const user = JSON.parse(await env.DB.get("user:" + phone));
  if (user.paid) return json({ ok: false, error: "Your course is already unlocked." }, 400);
  if (user.pay && user.pay.status === "pending") return json({ ok: false, error: "Your payment is already waiting for approval." }, 400);
  const form = await req.formData();
  const utr = String(form.get("utr") || "").trim().toUpperCase();
  const shot = form.get("shot");
  if (!/^[A-Z0-9]{6,22}$/.test(utr)) return json({ ok: false, error: "Enter the UTR / reference number from your UPI app (6 to 22 letters or digits)." }, 400);
  if (!shot || typeof shot === "string" || !/^image\//.test(shot.type || "")) return json({ ok: false, error: "Attach the payment screenshot (an image)." }, 400);
  if (shot.size > 5 * 1024 * 1024) return json({ ok: false, error: "The screenshot is too large (5 MB at most)." }, 400);
  if (await env.DB.get("utr:" + utr)) return json({ ok: false, error: "This UTR number has already been used." }, 400);
  const ref = await refCode(phone), amount = +(env.COURSE_PRICE || 499);
  const tgForm = new FormData();
  tgForm.append("chat_id", String(env.ADMIN_CHAT_ID));
  tgForm.append("photo", shot, "payment.jpg");
  tgForm.append("caption", `Course payment to check\n${user.name || "-"} (${user.fullName || "-"}) · ${mask(phone)}\n` +
    `Amount: Rs ${amount} · UTR: ${utr} · Note: ${ref}\nCheck your UPI app, then approve or reject.`);
  tgForm.append("reply_markup", JSON.stringify({ inline_keyboard: [[
    { text: "Approve ✓", callback_data: "pay:ok:" + phone }, { text: "Reject ✗", callback_data: "pay:no:" + phone }]] }));
  const r = await fetch(`https://api.telegram.org/bot${env.BOT_TOKEN}/sendPhoto`, { method: "POST", body: tgForm }).then((x) => x.json());
  if (!r.ok) return json({ ok: false, error: "Couldn't send your proof right now. Please try again." }, 502);
  user.pay = { status: "pending", utr, amount, ref, ts: new Date().toISOString() };
  await env.DB.put("user:" + phone, JSON.stringify(user));
  await env.DB.put("utr:" + utr, phone);
  await env.DB.put("pending:" + phone, "1");
  return json({ ok: true, status: "pending" });
}
async function payDecision(cb, env) {
  const reply = (text) => tg(env, "answerCallbackQuery", { callback_query_id: cb.id, text });
  if (String(cb.from && cb.from.id) !== String(env.ADMIN_CHAT_ID)) { await reply("Not allowed."); return new Response("ok"); }
  const m = /^pay:(ok|no):(\+\d{8,15})$/.exec(cb.data || "");
  if (!m) { await reply("Unknown action."); return new Response("ok"); }
  const [, verdict, phone] = m;
  const raw = await env.DB.get("user:" + phone);
  if (!raw) { await reply("Account not found."); return new Response("ok"); }
  const user = JSON.parse(raw);
  if (!user.pay || user.pay.status !== "pending") { await reply("Already decided."); return new Response("ok"); }
  const now = new Date().toISOString();
  if (verdict === "ok") {
    user.paid = true; user.paidAt = now; user.pay.status = "approved";
    await env.DB.put("paidix:" + now + ":" + phone, "1");
    await tg(env, "sendMessage", { chat_id: user.tg, text: "Payment confirmed. Your Bramashtra course is unlocked. Open the website to read all seven parts.\n\nIf it doesn't open for you, write to us here and we will send you a separate link." });
  } else {
    user.pay.status = "rejected";
    await env.DB.delete("utr:" + user.pay.utr);
    await tg(env, "sendMessage", { chat_id: user.tg, text: "We couldn't confirm your payment. Please check the UTR number and screenshot, and send them again on the website. If you paid and we don't approve it, we return your money. Write to us here if you need help." });
  }
  await env.DB.put("user:" + phone, JSON.stringify(user));
  await env.DB.delete("pending:" + phone);
  await tg(env, "editMessageCaption", { chat_id: cb.message.chat.id, message_id: cb.message.message_id,
    caption: (cb.message.caption || "") + (verdict === "ok" ? "\n\nAPPROVED ✓ " : "\n\nREJECTED ✗ ") + now.slice(0, 16).replace("T", " ") + " UTC" });
  await reply(verdict === "ok" ? "Approved: course unlocked." : "Rejected.");
  return new Response("ok");
}

/* ---------- scanner start (GitHub Actions) ---------- */
async function gh(env, method, path, body) {
  const r = await fetch("https://api.github.com" + path, { method, body: body && JSON.stringify(body),
    headers: { authorization: "Bearer " + env.GH_TOKEN, accept: "application/vnd.github+json",
      "user-agent": "bramashtra-worker", "x-github-api-version": "2022-11-28" } });
  return { ok: r.ok, status: r.status, data: r.status === 204 ? null : await r.json().catch(() => null) };
}
async function notifyAdmin(env, text) {
  if (env.BOT_TOKEN && env.ADMIN_CHAT_ID) await tg(env, "sendMessage", { chat_id: env.ADMIN_CHAT_ID, text });
}
async function startScanner(env, check) {
  if (!env.GH_TOKEN) {
    if (check) await notifyAdmin(env, "Scanner auto-start is off: add the GH_TOKEN secret to the bramashtra worker.");
    return;
  }
  const repo = env.SCANNER_REPO || "toymoney/Bramashtra";
  const wf = `/repos/${repo}/actions/workflows/scanner.yml`;
  if (check) {
    const day = new Date().toISOString().slice(0, 10);
    const runs = await gh(env, "GET", `${wf}/runs?created=>=${day}T03:00:00Z&per_page=20`);
    const live = runs.ok && (runs.data.workflow_runs || []).some((r) => ["queued", "in_progress", "waiting", "pending"].includes(r.status));
    if (live) return;
  }
  const d = await gh(env, "POST", `${wf}/dispatches`, { ref: "main", inputs: { dry_run: "false" } });
  if (!d.ok) await notifyAdmin(env, `Couldn't start the scanner (GitHub said ${d.status}). Check the GH_TOKEN secret.`);
  else if (check) await notifyAdmin(env, "The scanner wasn't running yet, so I started it now.");
}

/* ---------- helpers ---------- */
function publicUser(u) {
  return { phone: mask(u.phone), name: u.name || "", fullName: u.fullName || "", city: u.city || "",
    broker: u.broker || "", created: u.created };
}
function normPhone(p) {
  let d = String(p).replace(/\D/g, "");
  if (d.length === 10) d = "91" + d;
  return "+" + d;
}
function mask(p) { return p ? p.slice(0, 3) + "******" + p.slice(-3) : ""; }
function randomId(n) {
  const a = crypto.getRandomValues(new Uint8Array(n));
  return Array.from(a, (b) => "abcdefghijklmnopqrstuvwxyzABCDEFGHJKLMNPQRSTUVWXYZ23456789"[b % 58]).join("");
}
async function hmac(env, msg) {
  const key = await crypto.subtle.importKey("raw", new TextEncoder().encode(env.TOKEN_SECRET),
    { name: "HMAC", hash: "SHA-256" }, false, ["sign"]);
  const sig = await crypto.subtle.sign("HMAC", key, new TextEncoder().encode(msg));
  return b64u(new Uint8Array(sig));
}
function b64u(bytes) { return btoa(String.fromCharCode(...bytes)).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, ""); }
async function sign(env, payload) {
  const body = b64u(new TextEncoder().encode(JSON.stringify(payload)));
  return body + "." + await hmac(env, body);
}
async function auth(req, env) {
  const t = (req.headers.get("Authorization") || "").replace(/^Bearer /, "");
  const [body, sig] = t.split(".");
  if (!body || !sig || sig !== await hmac(env, body)) return null;
  try {
    const p = JSON.parse(atob(body.replace(/-/g, "+").replace(/_/g, "/")));
    return (await env.DB.get("user:" + p.p)) ? p.p : null;
  } catch { return null; }
}
async function webhookSecret(env) { return (await hmac(env, "webhook")).replace(/[^A-Za-z0-9_-]/g, "").slice(0, 64); }
async function tg(env, method, payload) {
  const r = await fetch(`https://api.telegram.org/bot${env.BOT_TOKEN}/${method}`, {
    method: "POST", headers: { "content-type": "application/json" }, body: JSON.stringify(payload) });
  return r.json();
}
function json(o, status = 200) {
  return new Response(JSON.stringify(o), { status, headers: { "content-type": "application/json" } });
}
function cors(env, res) {
  const h = new Headers(res.headers);
  h.set("Access-Control-Allow-Origin", env.SITE_ORIGIN || "*");
  h.set("Access-Control-Allow-Headers", "content-type, authorization");
  h.set("Access-Control-Allow-Methods", "GET, POST, OPTIONS");
  return new Response(res.body, { status: res.status, headers: h });
}
