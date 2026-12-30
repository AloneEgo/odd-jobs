// alice-relay worker: навык Яндекс.Диалогов на Cloudflare Workers.
// Голосовое сообщение «передай Ане ...» → Telegram (бот шлёт в чат получателя),
// «прочитай сообщения» → озвучка непрочитанных из журнала (KV).
// LLM не участвует: распознавание и синтез — Яндекс, доставка — Telegram Bot API.
//
// Секреты (Worker → Settings → Variables): SECRET_PATH, TG_TOKEN_OLEG, TG_TOKEN_ANYA.
// Vars: CHAT_OLEG, CHAT_ANYA. KV binding: JOURNAL.
//
// Тот же сценарий, что в relay.py (локальный вариант) — тесты: test-worker.mjs.

const SEND_VERBS = ["передай", "передать", "скажи", "сказать", "сообщи", "сообщить", "напиши", "написать", "отправь", "отправить", "передавай"];
const READ_WORDS = ["прочитай", "прочти", "проверь", "входящие", "новые сообщения", "есть сообщения", "сообщения", "что мне писали", "что передавали", "почта", "послушай"];
const CANCEL_WORDS = ["отмена", "отмени", "стоп", "ничего", "хватит", "выход", "выйти", "пока"];
const HELP_WORDS = ["помощь", "помоги", "что ты умеешь", "что умеешь", "help", "навык"];
const LEAD_WORDS = ["что", "чтобы", "чтоб", "как", "мол", "дескать", "следующее", "такое"];
// фразы, которыми Яндекс может позвать навык по имени: отвечаем приветствием, а не «не понял»
const SKILL_NAME_LOW = new Set(["передай сообщение", "передать сообщение", "передавай сообщение", "передаю сообщение", "семейный телеграф", "телеграф"]);

const PEOPLE = {
  oleg: { name: "Олег", dative: "Олегу", genitive: "Олега", aliases: ["олег", "олегу", "олега", "олегом", "олежка", "олежке"] },
  anya: { name: "Аня", dative: "Ане", genitive: "Ани", aliases: ["аня", "ане", "аню", "аней", "анею", "анюша", "анюше", "анюшу", "анюшей"] },
};
const YANDEX_USERS = {}; // user_id аккаунта Яндекса → ключ человека (если аккаунты разные)
const LABEL = { oleg: "Олегу", anya: "Ане" };

function esc(s) { return s.replace(/[.*+?^${}()|[\]\\]/g, "\\$&"); }

const ALIAS_MAP = {};
for (const [key, p] of Object.entries(PEOPLE)) for (const a of p.aliases) ALIAS_MAP[a] = key;
const ALIAS_ALT = Object.keys(ALIAS_MAP).sort((a, b) => b.length - a.length).map(esc).join("|");
const ALIAS_RE = new RegExp(`(?<![\\p{L}\\p{N}])(${ALIAS_ALT})(?![\\p{L}\\p{N}])`, "u");
const VERBS_RE = new RegExp(`(?<![\\p{L}\\p{N}])(${SEND_VERBS.join("|")})(?![\\p{L}\\p{N}])`, "u");

const alnum = /[\p{L}\p{N}]/u;

function norm(text) {
  return (text || "").toLowerCase().replace(/ё/g, "е").replace(/[^\p{L}\p{N}_\s-]/gu, " ").replace(/\s+/g, " ").trim();
}

// Как shallow() в relay.py: регистр/ё нормализованы, не-буквы → пробел, длина сохранена,
// поэтому по этим индексам режем оригинал (сохраняя регистр и пунктуацию ASR-текста).
function shallow(text) {
  let out = "";
  for (const ch of (text || "").toLowerCase().replace(/ё/g, "е")) out += alnum.test(ch) ? ch : " ";
  return out;
}

function ttsSafe(text) {
  return (text || "").replace(/[+«»`]/g, "").replace(/\|/g, ".").replace(/\s+/g, " ").trim().slice(0, 900);
}

function cutText(raw, low, start) {
  let tailRaw = raw.slice(start), tailLow = low.slice(start);
  while (tailRaw.length && !alnum.test(tailRaw[0])) { tailRaw = tailRaw.slice(1); tailLow = tailLow.slice(1); }
  while (true) {
    const m = /^(\S+)\s*/.exec(tailLow);
    if (m && LEAD_WORDS.includes(m[1])) { tailRaw = tailRaw.slice(m[0].length); tailLow = tailLow.slice(m[0].length); }
    else break;
  }
  return tailRaw.replace(/^[ ,.;:!?\-—…]+/, "").replace(/[ ,.;:!?\-—…]+$/, "");
}

function findAlias(low, from = 0) {
  const sub = low.slice(from);
  const m = ALIAS_RE.exec(sub);
  if (!m) return null;
  return { key: ALIAS_MAP[m[1]], end: from + m.index + m[0].length };
}

function parseSend(raw) {
  const low = shallow(raw);
  const m = VERBS_RE.exec(low);
  const am = findAlias(low, m ? m.index + m[0].length : 0);
  if (am) return { recipient: am.key, text: cutText(raw, low, am.end) };
  if (!m) {
    const lead = ALIAS_RE.exec(low);
    if (lead && lead.index === 0) {
      const text = cutText(raw, low, lead[0].length);
      if (text) return { recipient: ALIAS_MAP[lead[1]], text };
    }
  }
  return { recipient: null, text: "" };
}

function parseRead(raw) {
  const low = norm(raw);
  if (!READ_WORDS.some((w) => low.includes(w))) return { isRead: false, whose: null };
  const am = ALIAS_RE.exec(low);
  if (am) return { isRead: true, whose: ALIAS_MAP[am[1]] };
  if (low.includes("от меня")) return { isRead: true, whose: "self" };
  return { isRead: true, whose: null };
}

function reply(text, tts, { end = true, state = null } = {}) {
  const body = { response: { text: text.slice(0, 1024), tts: ttsSafe(tts ?? text), end_session: !!end }, version: "1.0" };
  if (state) body.session_state = state;
  return body;
}

function greeting() { return "Кому передать?"; }

function helpText() {
  const names = Object.values(PEOPLE).map((p) => p.dative).join(" или ");
  return `Передаю сообщения. Скажи: «передай ${names}» и текст. Или: «прочитай сообщения».`;
}

// ---------- журнал (KV) ----------

async function loadJournal(env) {
  const raw = env.JOURNAL ? await env.JOURNAL.get("journal") : null;
  if (!raw) return [];
  try { const v = JSON.parse(raw); return Array.isArray(v) ? v : []; } catch { return []; }
}
async function saveJournal(env, rows) {
  if (env.JOURNAL) await env.JOURNAL.put("journal", JSON.stringify(rows));
}

// ---------- доставка (Telegram) ----------

async function deliver(env, recipient, text, fromName) {
  const token = recipient === "oleg" ? env.TG_TOKEN_OLEG : env.TG_TOKEN_ANYA;
  const chat = recipient === "oleg" ? (env.CHAT_OLEG || "254099010") : (env.CHAT_ANYA || "189838880");
  if (!token) return { ok: false, detail: "нет токена" };
  const prefix = `📨 ${fromName} → ${LABEL[recipient] || recipient}:`;
  const full = `${prefix}\n\n${text.trim()}`;
  try {
    for (let i = 0; i < full.length; i += 3500) {
      const r = await fetch(`https://api.telegram.org/bot${token}/sendMessage`, {
        method: "POST",
        headers: { "content-type": "application/json" },
        body: JSON.stringify({ chat_id: chat, text: full.slice(i, i + 3500), disable_web_page_preview: true }),
        signal: AbortSignal.timeout(3500),
      });
      const j = await r.json().catch(() => ({}));
      if (!j.ok) return { ok: false, detail: JSON.stringify(j).slice(0, 200) };
    }
    return { ok: true, detail: "ok" };
  } catch (e) {
    return { ok: false, detail: String(e).slice(0, 200) };
  }
}

// ---------- сценарий ----------

async function handle(body, env, ctx) {
  const request = body.request || {};
  const session = body.session || {};
  const utterance = request.original_utterance || request.command || "";
  const low = norm(utterance);
  // здоровья-чек Яндекс.Диалогов: после публикации шлют original_utterance="ping"
  if (low === "ping") return { response: { text: "pong", end_session: true }, version: "1.0" };

  let sessState = {};
  const st = ((body.state || {}).session || {}).value;
  if (st && typeof st === "object") sessState = st;

  const userId = (session.user && session.user.user_id) || session.user_id || "";
  const mappedSpeaker = YANDEX_USERS[userId] || null;

  if (session.new && !low) return reply(greeting(), null, { end: false });
  if (low.trim() === "" && Object.keys(sessState).length === 0) return reply(greeting(), null, { end: false });

  let { recipient, text } = parseSend(utterance);

  if (recipient === null && !sessState.step && SKILL_NAME_LOW.has(low)) return reply(greeting(), null, { end: false });
  if (CANCEL_WORDS.includes(low) && sessState.step !== "await_text") return reply("Пока.", null, { end: true });

  if (recipient === null && sessState.step === "await_text") {
    recipient = sessState.to;
    if (CANCEL_WORDS.some((w) => low === w || low.startsWith(w))) return reply("Отменил.", null, { end: true });
    text = cutText(utterance, shallow(utterance), 0);
  } else if (sessState.step === "await_text" && recipient !== null && !text) {
    return reply(`Что передать ${PEOPLE[recipient].dative}?`, null, { end: false, state: { step: "await_text", to: recipient } });
  }

  if (recipient !== null && !text) {
    return reply(`Что передать ${PEOPLE[recipient].dative}?`, null, { end: false, state: { step: "await_text", to: recipient } });
  }

  if (recipient !== null && text) {
    if (!PEOPLE[recipient]) return reply("Не понял, кому передать.", null, { end: false });
    const others = Object.keys(PEOPLE).filter((k) => k !== recipient);
    const sender = mappedSpeaker || (others[0] || recipient);
    if (sender === recipient) {
      return reply(`Ты сейчас говоришь как ${PEOPLE[sender].name}. Скажи: передай ${PEOPLE[others[0]].dative} ...`, null, { end: false });
    }
    if (text.length > 3500) text = text.slice(0, 3500);
    const [del, rows] = await Promise.all([deliver(env, recipient, text, PEOPLE[sender].name), loadJournal(env)]);
    const { ok, detail } = del;
    rows.push({
      ts: new Date().toISOString().slice(0, 19) + "Z",
      from: sender, to: recipient, text,
      read: false, delivered: ok, detail: (detail || "").slice(0, 200),
    });
    const savePromise = saveJournal(env, rows);
    if (ctx && typeof ctx.waitUntil === "function") ctx.waitUntil(savePromise); else await savePromise;
    const pname = PEOPLE[recipient].dative;
    // сессию не закрываем: следующее «передай …» — без повторного запуска навыка
    if (ok) {
      const short = text.length <= 180 ? text : text.slice(0, 180) + "…";
      return reply(`Отправлено ${pname}: ${short}`, null, { end: false });
    }
    return reply(`Не получилось отправить ${pname}. Проверь связь или настройки.`, null, { end: false });
  }

  const { isRead, whose } = parseRead(utterance);
  if (isRead) {
    const speaker = mappedSpeaker;
    const rows = await loadJournal(env);
    const hits = [];
    rows.forEach((r, i) => {
      if (r.read) return;
      if (r.delivered === false) return;
      if (speaker && r.to !== speaker) return;
      if (whose && whose !== "self" && r.from !== whose) return;
      if (whose === "self" && speaker && r.from !== speaker) return;
      hits.push([i, r]);
    });
    if (!hits.length) return reply("Новых сообщений нет.", null, { end: true });
    const last = hits.slice(-5);
    let answer = last.map(([, r]) => `От ${(PEOPLE[r.from] || {}).genitive || "?"}: ${r.text}`).join(" | ");
    for (const [i] of last) rows[i].read = true;
    await saveJournal(env, rows);
    if (answer.length > 950) answer = answer.slice(0, 950) + "… и ещё сообщения";
    return reply(answer, null, { end: true });
  }

  if (HELP_WORDS.some((w) => low.includes(w))) return reply(helpText(), null, { end: false });

  if (sessState.step === "await_text" && sessState.to) {
    return reply(`Не понял. Скажи текст для ${PEOPLE[sessState.to].dative} или «отмена».`, null, { end: false, state: sessState });
  }
  return reply("Не понял. Скажи: передай Ане или Олегу, и текст. Или: прочитай сообщения.", null, { end: false });
}

function jsonResp(obj, status = 200) {
  return new Response(JSON.stringify(obj), { status, headers: { "content-type": "application/json; charset=utf-8" } });
}

export default {
  async fetch(request, env, ctx) {
    const url = new URL(request.url);
    if (request.method !== "POST") {
      return new Response("alice-relay ok", { status: 200, headers: { "content-type": "text/plain; charset=utf-8" } });
    }
    const path = url.pathname.replace(/^\/+|\/+$/g, "");
    if (!env.SECRET_PATH || path !== env.SECRET_PATH) return jsonResp({ error: "not found" }, 404);
    let body;
    try { body = await request.json(); } catch { return jsonResp({ error: "bad json" }, 400); }
    try {
      const answer = await handle(body, env, ctx);
      return jsonResp(answer, 200);
    } catch (e) {
      return jsonResp({ version: "1.0", response: { text: "Внутренняя ошибка.", end_session: true } }, 200);
    }
  },
};
