#!/usr/bin/env python3
"""tg-media-bot — a Telegram chat bot made of code only: no LLM, no agent.

Reads updates with getUpdates and answers with media, never with talk:

  * a message with a video link (Instagram, TikTok, YouTube, X, VK, ...) ->
    the video is downloaded (odd-jobs/link-video) and sent back as a reply;
  * a voice note, a video note ("кружок"), a video or an audio file ->
    the speech is transcribed locally (GigaAM) and the text is sent as a reply;
  * every failure -> its text is sent as a reply to the same message;
  * anything else (plain text, stickers, photos, commands) -> ignored.

No model is called anywhere: only the free Telegram Bot API and tools that
already live on the machine. The bot only works in the chats listed in
TG_MEDIA_ALLOWED_CHATS (empty list = any chat).

    tg_media_bot.py [--config .env] [--token TOKEN] [--allowed-chats 1,2] [--verbose]

Config: a .env file next to this script (or TG_MEDIA_* environment variables).
See .env.example and README.md.
"""
from __future__ import annotations

import argparse
import http.client
import json
import logging
import logging.handlers
import os
import re
import shutil
import socket
import subprocess
import sys
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path

HERE = Path(__file__).resolve().parent
log = logging.getLogger("tg_media_bot")

API_HOST = "api.telegram.org"
# api.telegram.org is intermittently blocked/RST-ed; same fallbacks Hermes uses.
FALLBACK_IPS = ("149.154.167.220", "149.154.166.110")
# Cloud Bot API: getFile gives files up to 20 MB, uploads go up to 50 MB.
INBOUND_MAX_BYTES = 20 * 1024 * 1024
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0

URL_RE = re.compile(r"https?://[^\s<>\"')]+", re.I)
VIDEO_HOSTS = (
    "instagram.com", "instagr.am", "tiktok.com", "youtube.com", "youtu.be",
    "x.com/", "twitter.com/", "vk.com", "vkvideo.ru", "rutube.ru", "dzen.ru",
    "pinterest.", "likee.", "threads.net", "facebook.com", "fb.watch",
    "twitch.tv",
)

MEDIA_KINDS = ("video_note", "voice", "video", "audio")
KIND_RU = {"video_note": "Кружок", "voice": "Голосовое", "video": "Видео", "audio": "Аудио"}


# ── config ────────────────────────────────────────────────────────────────────

@dataclass
class Config:
    token: str
    allowed_chats: set[int] = field(default_factory=set)
    max_height: int = 720
    max_mb: int = 49
    link_tool: Path = HERE.parent / "link-video" / "link_video.py"
    link_timeout: float = 300.0
    out_dir: Path = HERE / "out"
    work_dir: Path = HERE / "tmp"
    stt_cmd: str = ""
    stt_language: str = "ru"
    stt_timeout: float = 300.0
    state_file: Path = HERE / "state.json"
    log_file: Path = HERE / "bot.log"


def read_env_file(path: Path) -> dict[str, str]:
    """Tiny .env reader: KEY=VALUE lines, # comments, optional quotes."""
    out: dict[str, str] = {}
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except OSError:
        return out
    for line in lines:
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
            value = value[1:-1]
        out[key.strip()] = value
    return out


def _chats(raw: str) -> set[int]:
    out = set()
    for part in str(raw or "").replace(";", ",").split(","):
        part = part.strip()
        if part:
            try:
                out.add(int(part))
            except ValueError:
                log.warning("bad chat id in TG_MEDIA_ALLOWED_CHATS: %r", part)
    return out


def load_config(args) -> Config:
    env_file = Path(args.config) if getattr(args, "config", None) else HERE / ".env"
    env = read_env_file(env_file)
    env.update({k: v for k, v in os.environ.items() if k.startswith("TG_MEDIA_")})

    def get(key: str, default: str = "") -> str:
        return str(env.get(key, default) or "").strip() or default

    token = str(getattr(args, "token", "") or "").strip() or get("TG_MEDIA_BOT_TOKEN")
    if not token:
        raise SystemExit("TG_MEDIA_BOT_TOKEN is not set (put it in .env next to this script)")
    allowed = getattr(args, "allowed_chats", None)
    if allowed is None:
        allowed = get("TG_MEDIA_ALLOWED_CHATS")

    return Config(
        token=token,
        allowed_chats=_chats(allowed),
        max_height=int(get("TG_MEDIA_MAX_HEIGHT", "720")),
        max_mb=int(get("TG_MEDIA_MAX_MB", "49")),
        link_tool=Path(get("TG_MEDIA_LINK_TOOL", str(HERE.parent / "link-video" / "link_video.py"))),
        link_timeout=float(get("TG_MEDIA_LINK_TIMEOUT", "300")),
        out_dir=Path(get("TG_MEDIA_OUT_DIR", str(HERE / "out"))),
        work_dir=Path(get("TG_MEDIA_WORK_DIR", str(HERE / "tmp"))),
        stt_cmd=get("TG_MEDIA_STT_CMD"),
        stt_language=get("TG_MEDIA_STT_LANGUAGE", "ru"),
        stt_timeout=float(get("TG_MEDIA_STT_TIMEOUT", "300")),
        state_file=Path(get("TG_MEDIA_STATE_FILE", str(HERE / "state.json"))),
        log_file=Path(get("TG_MEDIA_LOG_FILE", str(HERE / "bot.log"))),
    )


CFG: Config = Config(token="")


# ── Telegram Bot API over HTTPS (with IP fallback) ────────────────────────────

class ApiError(RuntimeError):
    def __init__(self, message: str, code: int | None = None, retry_after: float | None = None):
        super().__init__(message)
        self.code = code
        self.retry_after = retry_after


class _IpHTTPSConnection(http.client.HTTPSConnection):
    """HTTPSConnection that dials *ip* but verifies the cert for the Host name."""

    def __init__(self, host: str, ip: str, timeout: float | None = None):
        super().__init__(host, timeout=timeout)
        self._ip = ip

    def connect(self) -> None:
        sock = socket.create_connection((self._ip, self.port), self.timeout)
        self.sock = self._context.wrap_socket(sock, server_hostname=self.host)


def http_request(method: str, path: str, body: bytes | None = None,
                 headers: dict | None = None, timeout: float = 60.0) -> tuple[int, bytes]:
    """One HTTPS request to api.telegram.org: direct first, then the fallback IPs."""
    last_exc: Exception | None = None
    for ip in (None, *FALLBACK_IPS):
        conn = (http.client.HTTPSConnection(API_HOST, timeout=timeout) if ip is None
                else _IpHTTPSConnection(API_HOST, ip, timeout=timeout))
        try:
            conn.request(method, path, body=body, headers=headers or {})
            resp = conn.getresponse()
            return resp.status, resp.read()
        except (OSError, http.client.HTTPException) as exc:
            last_exc = exc
            log.debug("request via %s failed: %s", ip or "dns", exc)
        finally:
            try:
                conn.close()
            except Exception:
                pass
    raise last_exc  # type: ignore[misc]


def _multipart(fields: dict, files: dict) -> tuple[bytes, str]:
    boundary = "----tgmedia" + uuid.uuid4().hex
    parts: list[bytes] = []
    for key, value in fields.items():
        if value is None:
            continue
        parts.append(
            f'--{boundary}\r\nContent-Disposition: form-data; name="{key}"\r\n\r\n{value}\r\n'.encode("utf-8"))
    for key, (fname, data, mime) in files.items():
        head = (f'--{boundary}\r\nContent-Disposition: form-data; name="{key}"; filename="{fname}"\r\n'
                f"Content-Type: {mime}\r\n\r\n")
        parts.append(head.encode("utf-8"))
        parts.append(data)
        parts.append(b"\r\n")
    parts.append(f"--{boundary}--\r\n".encode("utf-8"))
    return b"".join(parts), f"multipart/form-data; boundary={boundary}"


def api_call(method: str, params: dict | None = None, files: dict | None = None,
             timeout: float = 60.0):
    """POST one Bot API method; returns its result or raises ApiError."""
    if files:
        body, ctype = _multipart(params or {}, files)
    else:
        body = json.dumps(params or {}, ensure_ascii=False).encode("utf-8")
        ctype = "application/json"
    status, data = http_request("POST", f"/bot{CFG.token}/{method}", body,
                                {"Content-Type": ctype}, timeout)
    try:
        payload = json.loads(data.decode("utf-8", "replace"))
    except ValueError:
        raise ApiError(f"HTTP {status}: {data[:200]!r}") from None
    if not payload.get("ok"):
        code = payload.get("error_code")
        desc = payload.get("description") or f"HTTP {status}"
        retry_after = (payload.get("parameters") or {}).get("retry_after")
        raise ApiError(f"{code} {desc}" if code else desc, code=code, retry_after=retry_after)
    return payload.get("result")


# ── replies ───────────────────────────────────────────────────────────────────

def _reply_kwargs(msg: dict) -> dict:
    kw: dict = {}
    if msg.get("message_id"):
        kw["reply_to_message_id"] = msg["message_id"]
    if msg.get("is_topic_message") and msg.get("message_thread_id"):
        kw["message_thread_id"] = msg["message_thread_id"]
    return kw


def reply_text(msg: dict, text: str):
    params = {"chat_id": msg["chat"]["id"], "text": text[:4096], **_reply_kwargs(msg)}
    return api_call("sendMessage", params)


def reply_video(msg: dict, path: str):
    file = Path(path)
    params = {"chat_id": msg["chat"]["id"], "supports_streaming": "yes", **_reply_kwargs(msg)}
    return api_call("sendVideo", params, files={"video": (file.name, file.read_bytes(), "video/mp4")},
                    timeout=300.0)


def reply_error(msg: dict, what: str, detail: str) -> None:
    log.warning("error [%s]: %s", what, detail)
    try:
        reply_text(msg, f"⚠️ {what}: {detail}"[:4096])
    except Exception:
        log.exception("could not send the error reply")


# ── link → video ──────────────────────────────────────────────────────────────

def video_urls(text: str) -> list[str]:
    urls: list[str] = []
    for m in URL_RE.finditer(text or ""):
        url = m.group(0).rstrip(".,;:!?")
        if any(h in url.lower() for h in VIDEO_HOSTS) and url not in urls:
            urls.append(url)
    return urls


def download_link(url: str) -> dict:
    """Run odd-jobs/link-video for one URL; returns its result dict {ok, path, error}."""
    out_dir = CFG.out_dir
    out_dir.mkdir(parents=True, exist_ok=True)
    argv = [sys.executable, str(CFG.link_tool), "-o", str(out_dir),
            "--max-height", str(CFG.max_height), "--max-mb", str(CFG.max_mb), "--json", url]
    try:
        proc = subprocess.run(argv, capture_output=True, text=True, encoding="utf-8", errors="replace",
                              timeout=CFG.link_timeout, creationflags=NO_WINDOW)
    except subprocess.TimeoutExpired:
        return {"ok": False, "url": url, "error": f"yt-dlp timeout after {int(CFG.link_timeout)} s"}
    except OSError as exc:
        return {"ok": False, "url": url, "error": f"cannot run {CFG.link_tool}: {exc}"}
    try:
        data = json.loads((proc.stdout or "").strip())
    except ValueError:
        data = None
    if isinstance(data, list):
        data = data[0] if data else None
    if isinstance(data, dict):
        return data
    tail = ((proc.stderr or "").strip() or (proc.stdout or "").strip())[-300:]
    return {"ok": False, "url": url, "error": tail or f"link_video.py exited {proc.returncode}"}


def has_audio(path: str) -> bool | None:
    """True/False by ffprobe (bundled tools dir first); None when ffprobe is unavailable."""
    cands = [Path(sys.executable).resolve().parent.parent.parent / "tools" / "ffmpeg-9.0.1-win32-x64" / "bin" / "ffprobe.exe"]
    cands += list((Path(sys.executable).resolve().parent.parent.parent / "tools").glob("ffmpeg*/bin/ffprobe.exe"))
    found = next((str(c) for c in cands if c.is_file()), None) or shutil.which("ffprobe")
    if not found:
        return None
    try:
        p = subprocess.run([found, "-v", "error", "-select_streams", "a", "-show_entries", "stream=index",
                            "-of", "csv=p=0", str(path)], capture_output=True, text=True,
                           timeout=60, creationflags=NO_WINDOW)
    except (OSError, subprocess.SubprocessError):
        return None
    if p.returncode != 0:
        return None
    return bool((p.stdout or "").strip())


def handle_link(msg: dict, url: str) -> None:
    log.info("link: %s", url)
    res = download_link(url)
    path = res.get("path") if res.get("ok") else None
    if not path:
        reply_error(msg, "Не скачалось", str(res.get("error") or "unknown error")[:300])
        return
    try:
        reply_video(msg, path)
        log.info("video sent: %s (%.1f MB)", path, Path(path).stat().st_size / 1048576)
    except Exception as exc:
        reply_error(msg, "Не отправлялось", f"{type(exc).__name__}: {exc}"[:300])
        return
    if has_audio(path) is False:
        log.warning("video sent WITHOUT audio: %s", path)
        try:
            reply_text(msg, "\u26a0\ufe0f \u0412 \u044d\u0442\u043e\u043c \u0444\u0430\u0439\u043b\u0435 \u043d\u0435\u0442 \u0437\u0432\u0443\u043a\u043e\u0432\u043e\u0439 \u0434\u043e\u0440\u043e\u0436\u043a\u0438 (yt-dlp \u043d\u0435 \u0441\u043a\u043b\u0435\u0438\u043b \u0430\u0443\u0434\u0438\u043e).")
        except Exception:
            log.exception("could not send the no-audio notice")


# ── speech → text ─────────────────────────────────────────────────────────────

def tg_download_file(file_id: str, dest_dir: Path) -> Path:
    info = api_call("getFile", {"file_id": file_id}, timeout=30.0)
    remote = (info or {}).get("file_path") or ""
    if not remote:
        raise RuntimeError("getFile returned no file_path")
    status, data = http_request("GET", f"/file/bot{CFG.token}/{remote}", timeout=180.0)
    if status != 200:
        raise RuntimeError(f"file download HTTP {status}")
    dest_dir.mkdir(parents=True, exist_ok=True)
    out = dest_dir / f"in-{uuid.uuid4().hex[:12]}-{Path(remote).name}"
    out.write_bytes(data)
    return out


def transcribe_file(path: Path) -> str:
    """GigaAM via the local command provider (gigaam.cmd INPUT OUTPUT --language ru)."""
    if not CFG.stt_cmd:
        raise RuntimeError("TG_MEDIA_STT_CMD is not set")
    out = path.with_suffix(".txt")
    argv = ["cmd", "/c", str(CFG.stt_cmd), str(path), str(out), "--language", CFG.stt_language]
    proc = subprocess.run(argv, capture_output=True, text=True, encoding="utf-8", errors="replace",
                          timeout=CFG.stt_timeout, creationflags=NO_WINDOW)
    if proc.returncode != 0:
        tail = ((proc.stderr or "").strip() or (proc.stdout or "").strip())[-300:]
        raise RuntimeError(tail or f"STT exited with code {proc.returncode}")
    text = out.read_text(encoding="utf-8").strip() if out.is_file() else ""
    out.unlink(missing_ok=True)
    return text


def handle_speech(msg: dict, kind: str, obj: dict) -> None:
    what = KIND_RU.get(kind, kind)
    size = int(obj.get("file_size") or 0)
    if size > INBOUND_MAX_BYTES:
        reply_error(msg, f"{what}: слишком большой файл",
                    f"{size / 1048576:.1f} МБ, облачный Bot API отдаёт только до 20 МБ")
        return
    try:
        path = tg_download_file(obj["file_id"], CFG.work_dir)
    except Exception as exc:
        reply_error(msg, f"{what}: не скачалось", f"{type(exc).__name__}: {exc}"[:300])
        return
    try:
        text = transcribe_file(path)
    except Exception as exc:
        reply_error(msg, f"{what}: расшифровка не удалась", f"{type(exc).__name__}: {exc}"[:300])
        return
    finally:
        try:
            path.unlink(missing_ok=True)
        except OSError:
            pass
    if not text:
        reply_error(msg, f"{what}: речь не распознана", "тишина или неразборчиво")
        return
    log.info("%s transcript: %d chars", kind, len(text))
    reply_text(msg, f'\U0001F399\uFE0F "{text}"')


# ── one update ────────────────────────────────────────────────────────────────

def handle_update(update: dict) -> str | None:
    msg = update.get("message") or update.get("channel_post")
    if not isinstance(msg, dict):
        return None
    chat_id = (msg.get("chat") or {}).get("id")
    if CFG.allowed_chats and chat_id not in CFG.allowed_chats:
        log.info("ignored chat %s", chat_id)
        return "ignored-chat"
    text = msg.get("text") or msg.get("caption") or ""
    kinds = [k for k in ("text", "caption", "voice", "video_note", "video", "audio", "photo") if msg.get(k)]
    log.info("msg %s in %s: %s", msg.get("message_id"), chat_id, ",".join(kinds) or "other")
    urls = video_urls(text)
    if urls:
        for url in urls:
            handle_link(msg, url)
        return "links"
    for kind in MEDIA_KINDS:
        obj = msg.get(kind)
        if isinstance(obj, dict) and obj.get("file_id"):
            handle_speech(msg, kind, obj)
            return kind
    return None


# ── state & loop ──────────────────────────────────────────────────────────────

def load_offset() -> int:
    try:
        return int(json.loads(CFG.state_file.read_text(encoding="utf-8")).get("offset", 0))
    except (OSError, ValueError, TypeError, AttributeError):
        return 0


def save_offset(offset: int) -> None:
    try:
        CFG.state_file.write_text(json.dumps({"offset": offset}), encoding="utf-8")
    except OSError:
        log.warning("cannot write state file %s", CFG.state_file)


def run() -> None:
    offset = load_offset()
    log.info("tg-media-bot started; allowed chats: %s",
             ", ".join(map(str, sorted(CFG.allowed_chats))) or "any (no filter)")
    while True:
        try:
            updates = api_call("getUpdates", {"offset": offset, "timeout": 50}, timeout=70.0)
        except ApiError as exc:
            log.warning("getUpdates: %s", exc)
            time.sleep(exc.retry_after or 3)
            continue
        except Exception as exc:
            log.warning("getUpdates failed: %s", exc)
            time.sleep(5)
            continue
        for upd in updates or []:
            uid = upd.get("update_id")
            try:
                handle_update(upd)
            except Exception:
                log.exception("update %s failed", uid)
            if isinstance(uid, int) and uid >= offset:
                offset = uid + 1
                save_offset(offset)


def setup_logging(verbose: bool) -> None:
    handlers: list[logging.Handler] = [logging.StreamHandler(sys.stdout)]
    try:
        CFG.log_file.parent.mkdir(parents=True, exist_ok=True)
        handlers.append(logging.handlers.RotatingFileHandler(
            CFG.log_file, maxBytes=1_000_000, backupCount=3, encoding="utf-8"))
    except OSError:
        pass
    logging.basicConfig(level=logging.DEBUG if verbose else logging.INFO,
                        format="%(asctime)s %(levelname)s %(message)s", handlers=handlers)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--config", help="path to the .env file (default: .env next to this script)")
    ap.add_argument("--token", help="bot token (default: TG_MEDIA_BOT_TOKEN from the config)")
    ap.add_argument("--allowed-chats", help="comma-separated chat ids (overrides the config)")
    ap.add_argument("--verbose", action="store_true")
    args = ap.parse_args()
    global CFG
    CFG = load_config(args)
    setup_logging(args.verbose)
    try:
        run()
    except KeyboardInterrupt:
        log.info("stopped")
    return 0


if __name__ == "__main__":
    sys.exit(main())
