#!/usr/bin/env python3
"""alice-relay: голосовой «семейный телеграф» для колонки с Алисой.

Навык Яндекс.Диалогов: человек говорит колонке «передай Ане ...», навык шлёт
текст в мессенджер (Telegram и т.п.) через внешнюю команду из конфига и
отвечает голосом. Никаких LLM: распознавание и синтез делает Яндекс,
пересылку — готовая команда (например, tg_bridge.py).

Протокол: https://yandex.ru/dev/dialogs/alice/doc/ru/request
Ответ должен уложиться в 4,5 секунды.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import threading
import time
import traceback
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

VERSION = "1.0.0"
# Без CREATE_NO_WINDOW дочерняя консольная команда всплывает видимым окном,
# когда relay запущен без консоли (pythonw, Task Scheduler, планшет Алисы).
_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0

SEND_VERBS = (
    "передай", "передать", "скажи", "сказать", "сообщи", "сообщить",
    "напиши", "написать", "отправь", "отправить", "передавай",
)
READ_WORDS = (
    "прочитай", "прочти", "проверь", "входящие", "новые сообщения",
    "есть сообщения", "сообщения", "что мне писали", "что передавали",
    "почта", "послушай",
)
CANCEL_WORDS = ("отмена", "отмени", "стоп", "ничего", "хватит", "выход", "выйти", "пока")
HELP_WORDS = ("помощь", "помоги", "что ты умеешь", "что умеешь", "help", "навык")
LEAD_WORDS = ("что", "чтобы", "чтоб", "как", "мол", "дескать", "следующее", "такое")
# фразы, которыми Яндекс может позвать навык по имени: отвечаем приветствием, а не «не понял»
SKILL_NAME_LOW = {"передай сообщение", "передать сообщение", "передавай сообщение", "передаю сообщение", "семейный телеграф", "телеграф"}

DEFAULT_PEOPLE = {
    "oleg": {
        "name": "Олег", "dative": "Олегу", "genitive": "Олега",
        "aliases": ["олег", "олегу", "олега", "олегом", "олежка", "олежке"],
    },
    "anya": {
        "name": "Аня", "dative": "Ане", "genitive": "Ани",
        "aliases": ["аня", "ане", "аню", "аней", "анею", "анюша", "анюше", "анюшу", "анюшей"],
    },
}


def log_write(log_path: Path, line: str) -> None:
    try:
        with open(log_path, "a", encoding="utf-8") as f:
            f.write(f"{datetime.now(timezone.utc).isoformat(timespec='seconds')} {line}\n")
    except OSError:
        pass


def norm(text: str) -> str:
    text = (text or "").lower().replace("ё", "е")
    text = re.sub(r"[^\w\s\-]", " ", text)
    return re.sub(r"\s+", " ", text).strip()


def shallow(text: str) -> str:
    """Регистр/ё нормализованы, не-буквы заменены пробелом, длина сохранена.

    Индексы в результате совпадают с индексами в оригинале — можно резать
    исходную строку с сохранением регистра и пунктуации ASR-текста.
    """
    return "".join(ch.lower().replace("ё", "е") if ch.isalnum() else " " for ch in (text or ""))


def tts_safe(text: str) -> str:
    text = text.replace("+", "").replace("«", "").replace("»", "").replace("`", "")
    text = text.replace("|", ".")
    return re.sub(r"\s+", " ", text).strip()[:900]


class Relay:
    def __init__(self, cfg: dict, cfg_dir: Path):
        self.cfg = cfg
        self.dir = cfg_dir
        self.people: dict = cfg.get("people") or DEFAULT_PEOPLE
        # алиас -> ключ человека
        self.alias_map: dict[str, str] = {}
        for key, p in self.people.items():
            for a in p.get("aliases", []):
                self.alias_map[norm(a)] = key
        self.alias_re = re.compile(
            r"\b(" + "|".join(sorted((re.escape(a) for a in self.alias_map), key=len, reverse=True)) + r")\b"
        )
        self.verbs_re = re.compile(r"\b(" + "|".join(SEND_VERBS) + r")\b")
        self.journal_path = self._resolve(cfg.get("journal", "journal.jsonl"))
        self.log_path = self._resolve(cfg.get("log", "relay.log"))
        self.lock = threading.Lock()
        self.secret_path = (cfg.get("secret_path") or "alice").strip("/")
        self.skill_id = (cfg.get("skill_id") or "").strip()

    def _resolve(self, p: str) -> Path:
        path = Path(p)
        return path if path.is_absolute() else self.dir / path

    # ---------- журнал ----------

    def load_journal(self) -> list[dict]:
        if not self.journal_path.exists():
            return []
        out = []
        for line in self.journal_path.read_text(encoding="utf-8", errors="ignore").splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                out.append(json.loads(line))
            except json.JSONDecodeError:
                continue
        return out

    def append_journal(self, entry: dict) -> None:
        with self.lock:
            with open(self.journal_path, "a", encoding="utf-8") as f:
                f.write(json.dumps(entry, ensure_ascii=False) + "\n")

    def mark_read(self, indices: list[int]) -> None:
        with self.lock:
            rows = self.load_journal()
            for i in indices:
                if 0 <= i < len(rows):
                    rows[i]["read"] = True
            tmp = self.journal_path.with_suffix(self.journal_path.suffix + ".tmp")
            with open(tmp, "w", encoding="utf-8") as f:
                for r in rows:
                    f.write(json.dumps(r, ensure_ascii=False) + "\n")
            tmp.replace(self.journal_path)

    # ---------- пересылка ----------

    def deliver(self, recipient: str, sender: str, text: str, person_name: str) -> tuple[bool, str]:
        """Выполнить команду отправки из конфига. Возвращает (ok, подробности)."""
        argv_tpl = self.cfg.get("send_command")
        if not argv_tpl:
            return False, "в конфиге нет send_command"
        values = {
            "to": recipient,
            "from": sender,
            "from_name": person_name,
            "text": text,
            "message": text,
        }
        argv = [str(a).format(**values) for a in argv_tpl]
        timeout = float(self.cfg.get("send_timeout", 3.5))
        try:
            proc = subprocess.run(
                argv, capture_output=True, text=True, encoding="utf-8", errors="replace",
                timeout=timeout, shell=False, creationflags=_NO_WINDOW,
            )
        except subprocess.TimeoutExpired:
            # команда могла успеть отправить: не роняем, сообщаем честно
            log_write(self.log_path, f"deliver timeout {timeout}s to={recipient}")
            return False, "timeout"
        except OSError as e:
            log_write(self.log_path, f"deliver OSError: {e}")
            return False, str(e)
        out = (proc.stdout or "").strip()
        err = (proc.stderr or "").strip()
        if proc.returncode != 0:
            log_write(self.log_path, f"deliver rc={proc.returncode} err={err[:300]}")
            return False, (err or out)[:200]
        log_write(self.log_path, f"deliver ok to={recipient} out={out[:200]}")
        return True, out

    # ---------- разбор фразы ----------

    def parse_send(self, raw: str) -> tuple[str | None, str]:
        """Вернуть (ключ получателя, текст сообщения).

        Ключ None — получатель не назван. Текст пустой — получатель назван,
        но текст не прозвучал.
        """
        low = shallow(raw)
        m = self.verbs_re.search(low)
        am = self.alias_re.search(low, m.end() if m else 0)
        if am:
            return self.alias_map[am.group(1)], self._cut_text(raw, low, am.end())
        # «Ане: я задержусь» без глагола
        if not m:
            am0 = self.alias_re.match(low)
            if am0:
                text = self._cut_text(raw, low, am0.end())
                if text:
                    return self.alias_map[am0.group(1)], text
        return None, ""

    def _cut_text(self, raw: str, low: str, start: int) -> str:
        """Текст сообщения из оригинала после позиции start, без служебных слов.

        Режем оригинал по индексам low (длина сохранена), поэтому регистр и
        пунктуация ASR-текста остаются как произнесены.
        """
        tail_raw, tail_low = raw[start:], low[start:]
        while tail_raw[:1] and not tail_raw[:1].isalnum():
            tail_raw, tail_low = tail_raw[1:], tail_low[1:]
        while True:
            m = re.match(r"(\S+)\s*", tail_low)
            if m and m.group(1) in LEAD_WORDS:
                tail_raw, tail_low = tail_raw[m.end():], tail_low[m.end():]
            else:
                break
        return tail_raw.strip(" ,.;:!?-—…")

    def parse_read(self, raw: str) -> tuple[bool, str | None]:
        """Вернуть (это_запрос_чтения, чьи_сообщения_читать|None)."""
        low = norm(raw)
        if not any(w in low for w in READ_WORDS):
            return False, None
        am = self.alias_re.search(low)
        if am:
            return True, self.alias_map[am.group(1)]
        if "от меня" in low:
            return True, "self"
        return True, None

    # ---------- сценарий ----------

    def reply(self, text: str, tts: str | None = None, *, end: bool = True,
              state: dict | None = None) -> dict:
        body = {
            "response": {
                "text": text[:1024],
                "tts": tts_safe(tts if tts is not None else text),
                "end_session": bool(end),
            },
            "version": "1.0",
        }
        if state is not None:
            body["session_state"] = state
        return body

    def greeting(self) -> str:
        return "Кому передать?"

    def help_text(self) -> str:
        names = " или ".join(p["dative"] for p in self.people.values())
        return (
            f"Передаю сообщения. Скажи: «передай {names}» и текст. "
            "Или: «прочитай сообщения»."
        )

    def handle(self, body: dict) -> dict:
        request = body.get("request") or {}
        session = body.get("session") or {}
        utterance = request.get("original_utterance") or request.get("command") or ""
        # кнопки тоже несут текст в payload/utterance
        low = norm(utterance)
        # здоровья-чек Яндекс.Диалогов: после публикации шлют original_utterance="ping"
        if low == "ping":
            return {"response": {"text": "pong", "end_session": True}, "version": "1.0"}

        sess_state = {}
        st = ((body.get("state") or {}).get("session") or {}).get("value")
        if isinstance(st, dict):
            sess_state = st

        user_id = ((session.get("user") or {}).get("user_id")) or session.get("user_id") or ""
        mapped_speaker = (self.cfg.get("yandex_users") or {}).get(user_id)

        if session.get("new") and not low:
            return self.reply(self.greeting(), end=False)
        if low.strip() == "" and not sess_state:
            return self.reply(self.greeting(), end=False)

        # 1. отправка: глагол + адресат
        recipient, text = self.parse_send(utterance)
        if recipient is None and not sess_state.get("step") and low in SKILL_NAME_LOW:
            return self.reply(self.greeting(), end=False)
        if low in CANCEL_WORDS and sess_state.get("step") != "await_text":
            return self.reply("Пока.", end=True)

        # 2. состояние «жду текст»
        if recipient is None and sess_state.get("step") == "await_text":
            recipient = sess_state.get("to")
            if any(w == low or low.startswith(w) for w in CANCEL_WORDS):
                return self.reply("Отменил.", end=True)
            text = self._cut_text(utterance, shallow(utterance), 0)
        elif sess_state.get("step") == "await_text" and recipient is not None and not text:
            # указал адресата, но снова без текста
            pname = self.people[recipient]["dative"]
            return self.reply(f"Что передать {pname}?", end=False,
                              state={"step": "await_text", "to": recipient})

        if recipient is not None and not text:
            # повторное «передай Ане» без текста
            pname = self.people[recipient]["dative"]
            return self.reply(f"Что передать {pname}?", end=False,
                              state={"step": "await_text", "to": recipient})

        if recipient is not None and text:
            if recipient not in self.people:
                return self.reply("Не понял, кому передать.", end=False)
            # отправитель: opposite(получатель), если в аккаунте не закреплён другой
            others = [k for k in self.people if k != recipient]
            sender = mapped_speaker or (others[0] if others else recipient)
            if sender == recipient:
                pname = self.people[recipient]["dative"]
                return self.reply(
                    f"Ты сейчас говоришь как {self.people[sender]['name']}. "
                    f"Скажи: передай {self.people[others[0]]['dative']} ...", end=False
                )
            if len(text) > 3500:
                text = text[:3500]
            sender_name = self.people[sender]["name"]
            ok, detail = self.deliver(recipient, sender, text, sender_name)
            entry = {
                "ts": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                "from": sender, "to": recipient, "text": text,
                "read": False, "delivered": ok, "detail": detail[:200],
            }
            self.append_journal(entry)
            pname = self.people[recipient]["dative"]
            if ok:
                short = text if len(text) <= 180 else text[:180] + "…"
                return self.reply(f"Отправлено {pname}: {short}", end=False)
            return self.reply(f"Не получилось отправить {pname}. Проверь связь или настройки.", end=False)

        # 3. чтение
        is_read, whose = self.parse_read(utterance)
        if is_read:
            speaker = mapped_speaker
            rows = self.load_journal()
            hits = []
            for i, r in enumerate(rows):
                if r.get("read"):
                    continue
                if r.get("delivered") is False:
                    continue
                if speaker and r.get("to") != speaker:
                    continue
                if whose and whose != "self" and r.get("from") != whose:
                    continue
                if whose == "self" and speaker and r.get("from") != speaker:
                    continue
                hits.append((i, r))
            if not hits:
                return self.reply("Новых сообщений нет.", end=True)
            hits = hits[-5:]
            parts = []
            for i, r in hits:
                src = self.people.get(r.get("from"), {}).get("genitive", "?")
                parts.append(f"От {src}: {r.get('text', '')}")
            answer = " | ".join(parts)
            self.mark_read([i for i, _ in hits])
            if len(answer) > 950:
                answer = answer[:950] + "… и ещё сообщения"
            return self.reply(answer, end=True)

        # 4. помощь
        if any(w in low for w in HELP_WORDS):
            return self.reply(self.help_text(), end=False)

        # 5. не понял
        if sess_state.get("step") == "await_text" and sess_state.get("to"):
            pname = self.people[sess_state["to"]]["dative"]
            return self.reply(f"Не понял. Скажи текст для {pname} или «отмена».",
                              end=False, state=sess_state)
        return self.reply(
            "Не понял. Скажи: передай Ане или Олегу, и текст. Или: прочитай сообщения.",
            end=False,
        )


def make_handler(relay: Relay):
    class Handler(BaseHTTPRequestHandler):
        server_version = f"alice-relay/{VERSION}"

        def _send(self, code: int, payload: dict | str) -> None:
            data = payload if isinstance(payload, str) else json.dumps(payload, ensure_ascii=False)
            raw = data.encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", "application/json; charset=utf-8" if not isinstance(payload, str) else "text/plain; charset=utf-8")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def do_GET(self):  # health check
            self._send(200, "alice-relay ok")

        def do_POST(self):
            path = self.path.split("?", 1)[0].strip("/")
            if path != relay.secret_path:
                self._send(404, {"error": "not found"})
                return
            length = int(self.headers.get("Content-Length") or 0)
            raw = self.rfile.read(length) if length else b""
            try:
                body = json.loads(raw.decode("utf-8"))
            except Exception:
                self._send(400, {"error": "bad json"})
                return
            session = body.get("session") or {}
            if relay.skill_id and session.get("skill_id") and session.get("skill_id") != relay.skill_id:
                log_write(relay.log_path, f"reject foreign skill_id={session.get('skill_id')}")
                self._send(403, {"error": "foreign skill"})
                return
            try:
                t0 = time.time()
                answer = relay.handle(body)
                log_write(relay.log_path, f"req {time.time() - t0:.2f}s utt={(body.get('request') or {}).get('original_utterance', '')[:200]!r}")
                self._send(200, answer)
            except Exception:
                log_write(relay.log_path, "ERROR " + traceback.format_exc().replace("\n", " | ")[:1500])
                self._send(200, {"version": "1.0", "response": {"text": "Внутренняя ошибка.", "end_session": True}})

        def log_message(self, fmt, *args):  # тихо, без stderr-спама
            pass

    return Handler


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="alice-relay: навык Алисы для голосовой пересылки сообщений")
    ap.add_argument("--config", default=None, help="путь к config.json (по умолчанию рядом со скриптом)")
    ap.add_argument("--host", default=None)
    ap.add_argument("--port", type=int, default=None)
    ap.add_argument("--check", action="store_true", help="проверить конфиг и выйти")
    args = ap.parse_args(argv)

    here = Path(__file__).resolve().parent
    cfg_path = Path(args.config) if args.config else here / "config.json"
    if not cfg_path.exists():
        print(f"нет конфига {cfg_path}; скопируй config.example.json", file=sys.stderr)
        return 2
    cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
    relay = Relay(cfg, cfg_path.parent)
    if args.check:
        print("config ok:", cfg_path)
        return 0
    host = args.host or cfg.get("host", "127.0.0.1")
    port = args.port or int(cfg.get("port", 8788))
    server = ThreadingHTTPServer((host, port), make_handler(relay))
    print(f"alice-relay listening on http://{host}:{port}/{relay.secret_path}", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
