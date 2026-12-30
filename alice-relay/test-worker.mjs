// Офлайн-тест воркера: node test-worker.mjs
// Копирует worker.js в .mjs (чтобы Node принял ES-модуль), подменяет fetch и KV.
import { readFile, writeFile, mkdtemp } from "node:fs/promises";
import { tmpdir } from "node:os";
import path from "node:path";
import assert from "node:assert/strict";

const dir = await mkdtemp(path.join(tmpdir(), "alice-worker-"));
const mod = path.join(dir, "worker.mjs");
await writeFile(mod, await readFile(new URL("./worker.js", import.meta.url), "utf8"), "utf8");
const worker = (await import("file://" + mod.replace(/\\/g, "/"))).default;

const kv = {};
let calls = [];
globalThis.fetch = async (url, opts) => {
  calls.push({ url: String(url), body: opts?.body });
  return { ok: true, status: 200, json: async () => ({ ok: true, result: { message_id: 1 } }) };
};

const env = {
  SECRET_PATH: "s3cret",
  TG_TOKEN_OLEG: "T_OLEG",
  TG_TOKEN_ANYA: "T_ANYA",
  CHAT_OLEG: "254099010",
  CHAT_ANYA: "189838880",
  JOURNAL: { get: async (k) => kv[k] ?? null, put: async (k, v) => { kv[k] = v; } },
};

let mid = 0, sid = "s1";
async function say(utt, state) {
  const body = {
    meta: { locale: "ru-RU", timezone: "Europe/Moscow", client_id: "test", interfaces: {} },
    request: { type: "SimpleUtterance", original_utterance: utt, command: "" },
    session: { message_id: ++mid, session_id: sid, skill_id: "test-skill", user: { user_id: "u1" }, new: mid === 1 },
    state,
    version: "1.0",
  };
  const req = new Request("https://alice-relay-worker.aloneego-alice.workers.dev/s3cret", {
    method: "POST", headers: { "content-type": "application/json" }, body: JSON.stringify(body),
  });
  const res = await worker.fetch(req, env);
  const out = await res.json();
  assert.equal(res.status, 200, "HTTP 200");
  return out;
}

const tests = [];
function t(name, fn) { tests.push([name, fn]); }

t("передай Ане: регистр и текст доходят, Telegram вызван", async () => {
  calls = [];
  const r = await say("передай Ане я задержусь на работе");
  assert.match(r.response.text, /^Отправлено Ане: я задержусь на работе$/);
  assert.equal(calls.length, 1);
  assert.match(calls[0].url, /botT_ANYA\/sendMessage$/);
  const tg = JSON.parse(calls[0].body);
  assert.equal(tg.chat_id, "189838880");
  assert.match(tg.text, /^📨 Олег → Ане:\n\nя задержусь на работе$/);
});

t("«скажи Олегу: я дома» → текст без двоеточия, бот Олега", async () => {
  calls = [];
  const r = await say("скажи Олегу: я дома");
  assert.match(r.response.text, /^Отправлено Олегу: я дома$/);
  assert.match(calls[0].url, /botT_OLEG\/sendMessage$/);
  assert.equal(JSON.parse(calls[0].body).chat_id, "254099010");
  assert.match(JSON.parse(calls[0].body).text, /^📨 Аня → Олегу:\n\nя дома$/);
});

t("«передай Ане» без текста → переспрос + session_state", async () => {
  calls = [];
  const r = await say("передай Ане");
  assert.equal(r.response.text, "Что передать Ане?");
  assert.equal(r.response.end_session, false);
  assert.deepEqual(r.session_state, { step: "await_text", to: "anya" });
  assert.equal(calls.length, 0);
});

t("ответ на переспрос уходит адресату", async () => {
  calls = [];
  const r = await say("купи хлеб пожалуйста", { session: { value: { step: "await_text", to: "anya" } } });
  assert.match(r.response.text, /^Отправлено Ане: купи хлеб пожалуйста$/);
});

t("«что» в начале не попадает в сообщение", async () => {
  const r = await say("передай Олегу что я уже дома");
  assert.match(r.response.text, /^Отправлено Олегу: я уже дома$/);
});

t("«отмена» в режиме ожидания", async () => {
  calls = [];
  const r = await say("отмена", { session: { value: { step: "await_text", to: "anya" } } });
  assert.equal(r.response.text, "Отменил.");
  assert.equal(calls.length, 0);
});

t("«прочитай сообщения» читает и помечает прочитанным", async () => {
  const r = await say("прочитай сообщения");
  // отправитель = противоположный получателю: Ане → от Олега, Олегу → от Ани
  assert.match(r.response.text, /^От Олега: я задержусь на работе \| От Ани: я дома \| От Олега: купи хлеб пожалуйста \| От Ани: я уже дома$/);
  const r2 = await say("прочитай сообщения");
  assert.equal(r2.response.text, "Новых сообщений нет.");
});

t("«прочитай от Ани» — только от Ани", async () => {
  await say("передай Ане тестовое от олега");
  const r = await say("прочитай от Ани");
  assert.match(r.response.text, /^От Олега: тестовое от олега$/);
});

t("«передай сообщение» (имя навыка) → приветствие", async () => {
  const r = await say("передай сообщение");
  assert.equal(r.response.text, "Кому передать?");
  assert.equal(r.response.end_session, false);
});

t("после отправки сессия остаётся открытой; «пока» закрывает", async () => {
  const r = await say("передай Ане сессия открыта");
  assert.equal(r.response.end_session, false);
  const r2 = await say("пока");
  assert.equal(r2.response.text, "Пока.");
  assert.equal(r2.response.end_session, true);
});

t("ping (проверка живости от Диалогов) → pong", async () => {
  const r = await say("ping");
  assert.equal(r.response.text, "pong");
});

t("«помощь»", async () => {
  const r = await say("помощь");
  assert.match(r.response.text, /^Передаю сообщения\./);
  assert.equal(r.response.end_session, false);
});

t("пустая новая сессия → подсказка", async () => {
  const r = await say("");
  assert.equal(r.response.text, "Кому передать?");
  assert.equal(r.response.end_session, false);
});

t("чужой путь → 404", async () => {
  const req = new Request("https://x.workers.dev/nope", { method: "POST", body: "{}" });
  const res = await worker.fetch(req, env);
  assert.equal(res.status, 404);
});

t("GET → health", async () => {
  const res = await worker.fetch(new Request("https://x.workers.dev/"), env);
  assert.equal(res.status, 200);
  assert.equal(await res.text(), "alice-relay ok");
});

t("ошибка Telegram → честный ответ, запись delivered:false", async () => {
  globalThis.fetch = async () => ({ ok: true, status: 200, json: async () => ({ ok: false, description: "Bad Request" }) });
  const r = await say("передай Ане не дойдёт");
  assert.match(r.response.text, /^Не получилось отправить Ане/);
  const rows = JSON.parse(kv.journal);
  assert.equal(rows[rows.length - 1].delivered, false);
  globalThis.fetch = async () => ({ ok: true, status: 200, json: async () => ({ ok: true }) });
});

let failed = 0;
for (const [name, fn] of tests) {
  try { await fn(); console.log("ok  ", name); }
  catch (e) { failed++; console.log("FAIL", name, "->", e.message); }
}
console.log(failed ? `\n${failed} failed` : "\nall checks passed");
process.exit(failed ? 1 : 0);
