#!/usr/bin/env python3
"""Самопроверка alice-relay без сети и без Telegram.

Запуск:  python selftest.py
Подменяет send_command на запись в файл и прогоняет диалоги протокола
Яндекс.Диалогов, затем один запрос по HTTP.
"""
from __future__ import annotations

import json
import sys
import tempfile
import threading
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import relay as relay_mod  # noqa: E402

OUT = Path(tempfile.mkdtemp(prefix="alice-relay-test-"))
SENT = OUT / "sent.jsonl"
FAKE_SENDER = OUT / "fake_sender.py"
FAKE_SENDER.write_text(
    "import json, sys\n"
    "to, sender, text = sys.argv[1], sys.argv[2], sys.argv[3]\n"
    "with open(sys.argv[4], 'a', encoding='utf-8') as f:\n"
    "    f.write(json.dumps({'to': to, 'from': sender, 'text': text}, ensure_ascii=False) + '\\n')\n",
    encoding="utf-8",
)


def cfg() -> dict:
    return {
        "secret_path": "test-secret",
        "send_command": [sys.executable, str(FAKE_SENDER), "{to}", "{from}", "{text}", str(SENT)],
        "send_timeout": 5,
        "journal": str(OUT / "journal.jsonl"),
        "log": str(OUT / "relay.log"),
        "people": relay_mod.DEFAULT_PEOPLE,
    }


def req(utterance: str, *, new=False, msg_id=0, state=None, user_id="U1") -> dict:
    body = {
        "meta": {"locale": "ru-RU", "timezone": "Europe/Moscow", "interfaces": {}},
        "request": {"type": "SimpleUtterance", "original_utterance": utterance, "command": utterance.lower()},
        "session": {"message_id": msg_id, "session_id": "s1", "skill_id": "sk1",
                    "user": {"user_id": user_id}, "new": new},
        "version": "1.0",
    }
    if state is not None:
        body["state"] = {"session": {"value": state}}
    return body


def run() -> None:
    r = relay_mod.Relay(cfg(), OUT)
    # 1. старт сессии
    a = r.handle(req("", new=True))["response"]
    assert a["end_session"] is False and "передаю сообщения" in a["text"].lower(), a

    # 2. сразу текст — отправка Ане
    a = r.handle(req("передай Ане я задержусь на работе", new=True))["response"]
    assert a["text"].startswith("Отправлено Ане"), a
    sent = [json.loads(l) for l in SENT.read_text(encoding="utf-8").splitlines()]
    assert sent[-1] == {"to": "anya", "from": "oleg", "text": "я задержусь на работе"}, sent[-1]

    # 3. адресат без текста → переспрос → текст
    a = r.handle(req("передай Олегу", new=True))
    assert a["response"]["end_session"] is False and "Что передать Олегу" in a["response"]["text"], a
    st = a["session_state"]
    a = r.handle(req("купи хлеб пожалуйста", msg_id=1, state=st))["response"]
    assert a["text"].startswith("Отправлено Олегу: купи хлеб"), a
    sent = [json.loads(l) for l in SENT.read_text(encoding="utf-8").splitlines()]
    assert sent[-1]["to"] == "oleg" and sent[-1]["from"] == "anya", sent[-1]

    # 4. «что» в начале текста съедается
    a = r.handle(req("передай Ане что я уже дома", new=True))["response"]
    assert a["text"] == "Отправлено Ане: я уже дома", a

    # 5. чтение непрочитанных
    a = r.handle(req("прочитай сообщения", new=True))["response"]
    assert "От Ани: купи хлеб пожалуйста" in a["text"] and "От Олега: я уже дома" in a["text"], a
    a = r.handle(req("проверь сообщения", new=True))["response"]
    assert a["text"] == "Новых сообщений нет.", a

    # 6. чтение только от Ани
    a = r.handle(req("передай Олегу позвони маме", new=True))["response"]
    a = r.handle(req("прочитай от Ани", new=True))["response"]
    assert a["text"] == "От Ани: позвони маме", a

    # 7. отмена ожидания текста
    a = r.handle(req("передай Ане", new=True))
    a = r.handle(req("отмена", msg_id=1, state=a["session_state"]))["response"]
    assert a["text"] == "Отменил.", a

    # 8. непонятное
    a = r.handle(req("какая погода", new=True))["response"]
    assert "Не понял" in a["text"], a

    # 9. HTTP: секрет и health
    r2 = relay_mod.Relay(cfg(), OUT)
    srv = relay_mod.ThreadingHTTPServer(("127.0.0.1", 0), relay_mod.make_handler(r2))
    port = srv.server_address[1]
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    url = f"http://127.0.0.1:{port}"
    assert urllib.request.urlopen(url + "/").read().decode() == "alice-relay ok"
    body = json.dumps(req("передай Ане проверка http", new=True)).encode()
    q = urllib.request.Request(url + "/test-secret", data=body, headers={"Content-Type": "application/json"})
    resp = json.loads(urllib.request.urlopen(q).read().decode())
    assert resp["response"]["text"] == "Отправлено Ане: проверка http", resp
    try:
        urllib.request.urlopen(urllib.request.Request(url + "/wrong", data=body))
        raise AssertionError("чужой путь должен давать 404")
    except urllib.error.HTTPError as e:
        assert e.code == 404
    srv.shutdown()
    print("all checks passed")


if __name__ == "__main__":
    run()
