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
