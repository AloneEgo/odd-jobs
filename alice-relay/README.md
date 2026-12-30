# alice-relay

A Yandex Dialogs skill that turns a smart speaker into a family intercom: say
*«передай Ане я задержусь»* and the text lands in a messenger; say
*«прочитай сообщения»* and the speaker reads what came back.

No LLM is involved: Yandex does speech recognition and synthesis, the skill only
parses the phrase and calls a delivery command (for example a Telegram bridge)
that you supply in the config.

## How it behaves

| You say (after «Алиса, запусти навык …») | What happens |
|---|---|
| `передай Ане я задержусь на работе` | delivers `я задержусь на работе` to Anya, answers «Отправлено Ане: …» |
| `скажи Олегу я дома` | same, the other direction |
| `передай Ане` (no text yet) | «Что передать Ане?» → next utterance is the message |
| `прочитай сообщения` | reads back unread incoming messages, marks them read |
| `прочитай от Ани` | only messages from Anya |
| `отмена` | aborts the pending message |

The sender is inferred: whoever receives is not the speaker, and with no extra
setup the speaker is the other person. If two people use two different Yandex
accounts, map their `user_id`s in `yandex_users` and «прочитай» will also know
whose inbox to open.

## Install

1. Python 3.9+.
2. `cp config.example.json config.json`, edit it:
   - `secret_path` — random string; the public URL becomes `https://<tunnel>/<secret_path>`;
   - `send_command` — argv of your delivery tool, placeholders `{to}`, `{from}`,
     `{from_name}`, `{text}`. Any messenger works: Telegram bot API, MAX bot API,
     an e-mail sender, `curl` on the command line;
   - `people` — add or rename people and their spoken aliases.
3. Run: `python relay.py` (listens on `127.0.0.1:8788` by default).
   Check the dialogue logic without network: `python selftest.py`.

## Public HTTPS

Yandex Dialogs must reach the skill over HTTPS with a valid full-chain
certificate within 4.5 seconds. Behind a home NAT that means a reverse tunnel
with a stable URL: Cloudflare Tunnel with your own domain, an ngrok static
domain, or a VPS with a reverse proxy. A tunnel with a changing URL forces you
to edit the skill's backend URL in the Yandex console after every restart.
A Cloudflare *quick* tunnel (`cloudflared tunnel --url`) gave a hostname that
never resolved (NXDOMAIN) from this machine — do not rely on it.

## Variant B: Cloudflare Workers (no PC, stable URL)

`worker.js` is the same dialogue as a Cloudflare Worker: nothing runs at home,
the address `https://<script>.<subdomain>.workers.dev/<SECRET_PATH>` is stable,
and the journal («прочитай») lives in a Workers KV namespace. Free plan is
enough (100k requests/day, 1k KV writes/day).

Files: `worker.js`, `test-worker.mjs` — off-line checks, run `node test-worker.mjs`.

Deploy through the Cloudflare API (Global API Key: `X-Auth-Email` +
`X-Auth-Key`):

1. Workers subdomain: `PUT /accounts/<acc>/workers/subdomain`
   `{"subdomain": "aloneego-alice"}` (once per account).
2. KV namespace: `POST /accounts/<acc>/storage/kv/namespaces`
   `{"title": "alice-relay-journal"}` → `namespace_id`.
3. Upload the script: `PUT /accounts/<acc>/workers/scripts/<name>`, multipart
   with a `metadata` part (`{"main_module":"worker.js","compatibility_date":"2026-12-01",
   "bindings":[{"type":"plain_text","name":"CHAT_OLEG","text":"254099010"},
   {"type":"plain_text","name":"CHAT_ANYA","text":"189838880"},
   {"type":"kv_namespace","name":"JOURNAL","namespace_id":"<id>"}]}`) and a
   `worker.js` file part with type `application/javascript+module`.
4. Secrets — JSON body works (the multipart form is rejected with
   «Could not parse request body»): `PUT …/scripts/<name>/secrets`
   `{"name":"TG_TOKEN_OLEG","text":"…","type":"secret_text"}`; same for
   `TG_TOKEN_ANYA` and `SECRET_PATH`.
5. Expose: `POST …/scripts/<name>/subdomain` `{"enabled": true}`.
6. Check: `GET https://<name>.<subdomain>.workers.dev/` → `alice-relay ok`.
   Workers on `*.workers.dev` answer 200 from Russian networks (checked via
   check-host.net nodes ru1–ru5).

Telegram from a Worker: plain `fetch('https://api.telegram.org/bot<token>/sendMessage')`
with a JSON body; the message is prefixed `📨 <кто> → <кому>:`, the sender bot is
chosen by recipient (the recipient's own bot writes to the recipient's chat).

## Register the skill

1. Open <https://dialogs.yandex.ru/developer> → «Создать диалог» → «Навык».
2. Settings: name (2–4 words, not containing «Алиса», «Яндекс», «Станция»);
   Backend → Webhook URL `https://<tunnel>/<secret_path>`; access type
   **Приватный** (works without moderation); publish.
3. Copy `session.skill_id` from the request log into `skill_id` in the config if
   you want foreign skills to get 403.
4. «Доступ» → «Сгенерировать» — a one-day one-time link gives another Yandex
   account permanent access to the private skill.
5. On the speaker: «Алиса, запусти навык <имя>».

## Limits

- The skill answers only when asked: a speaker cannot play an incoming message
  on its own.
- The answer must arrive within 4.5 seconds; `send_timeout` defaults to 3.5 s.
- A made-up skill name can take Yandex 2–3 weeks to learn; pick a plain name.
- The journal keeps delivered texts in `journal.jsonl` (git-ignored) so
  «прочитай» has something to read.

## Icon

`icon.png` (512×512) and `icon_224.png` (224×224 — the minimum the Yandex
catalogue asks for): a switchboard operator — white figure in a yellow
headset with a microphone — and a speech bubble with three dots on a violet
gradient. Redraw: `python icon.py` (Pillow).
