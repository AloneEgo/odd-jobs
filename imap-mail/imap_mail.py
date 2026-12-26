#!/usr/bin/env python3
"""imap_mail - one small CLI for an IMAP mailbox: read, search, file, unsubscribe.

No third-party packages: everything is Python 3 standard library and IMAP over SSL.
Tuned for Yandex.Mail (imap.yandex.ru:993) but works with any IMAP server - set
host/port in the config.

Config is a single JSON file (imap_mail.json) next to this script, or --config PATH,
or env IMAP_MAIL_CONFIG. The password is NOT kept in the config: on Windows it goes
to the Windows Credential Manager under "cred_target"; elsewhere use the env
variable IMAP_MAIL_PASSWORD or type it at the prompt.

Commands
  setup        store the password and write the config
  folders      list folders (JSON)
  list         last messages of a folder (JSON, never marks them read)
  read         one message by uid, HTML converted to text (JSON)
  search       IMAP TEXT search, UTF-8 safe (JSON)
  move         move uids to a folder            [--dry-run]
  delete       move uids to Trash              [--permanent --yes] [--dry-run]
  mkdir/rmdir  create / delete an empty folder
  flag         mark read / unread
  sort         file INBOX into folders by rules [--plan] [--apply] [--create]
  unsubscribe  read List-Unsubscribe of a sender's last letter and opt out
"""
import argparse
import ctypes
import ctypes.wintypes as wt
import email
import getpass
import imaplib
import json
import os
import re
import ssl
import sys
import time
import urllib.error
import urllib.request
from email.header import decode_header, make_header
from email.utils import parseaddr

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
CONFIG_NAME = "imap_mail.json"
DEFAULT_HOST = "imap.yandex.ru"
DEFAULT_PORT = 993
DEFAULT_TRASH = "Удаленные"
UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) imap-mail/1.0"

# ---------------------------------------------------------------- Windows creds

CRED_TYPE_GENERIC = 1
CRED_PERSIST_LOCAL_MACHINE = 2


class CREDENTIALW(ctypes.Structure):
    _fields_ = [
        ("Flags", wt.DWORD),
        ("Type", wt.DWORD),
        ("TargetName", wt.LPWSTR),
        ("Comment", wt.LPWSTR),
        ("LastWritten", wt.FILETIME),
        ("CredentialBlobSize", wt.DWORD),
        ("CredentialBlob", ctypes.POINTER(ctypes.c_byte)),
        ("Persist", wt.DWORD),
        ("AttributeCount", wt.DWORD),
        ("Attributes", ctypes.c_void_p),
        ("TargetAlias", wt.LPWSTR),
        ("UserName", wt.LPWSTR),
    ]


def cred_write(target: str, login: str, secret: str) -> None:
    """Секрет в Windows Credential Manager (DPAPI, привязка к учётной записи Windows)."""
    advapi32 = ctypes.windll.advapi32
    blob = secret.encode("utf-8")
    buf = (ctypes.c_byte * len(blob)).from_buffer_copy(blob)
    cred = CREDENTIALW()
    cred.Flags = 0
    cred.Type = CRED_TYPE_GENERIC
    cred.TargetName = target
    cred.Comment = "imap-mail app password"
    cred.CredentialBlobSize = len(blob)
    cred.CredentialBlob = ctypes.cast(buf, ctypes.POINTER(ctypes.c_byte))
    cred.Persist = CRED_PERSIST_LOCAL_MACHINE
    cred.UserName = login
    cred.AttributeCount = 0
    cred.TargetAlias = None
    if not advapi32.CredWriteW(ctypes.byref(cred), 0):
        raise OSError(f"CredWriteW failed: {ctypes.GetLastError()}")


def cred_read(target: str) -> tuple:
    advapi32 = ctypes.windll.advapi32
    pcred = ctypes.POINTER(CREDENTIALW)()
    if not advapi32.CredReadW(target, CRED_TYPE_GENERIC, 0, ctypes.byref(pcred)):
        raise OSError(f"no stored password for {target} (error {ctypes.GetLastError()})")
    try:
        cred = pcred.contents
        blob = ctypes.string_at(cred.CredentialBlob, cred.CredentialBlobSize)
        return cred.UserName or "", blob.decode("utf-8")
    finally:
        advapi32.CredFree(pcred)


# --------------------------------------------------------------------- config

def find_config(path: str = None) -> str:
    if path:
        return path
    env = os.environ.get("IMAP_MAIL_CONFIG")
    if env:
        return env
    return os.path.join(SCRIPT_DIR, CONFIG_NAME)


def load_config(path: str = None) -> dict:
    p = find_config(path)
    if not os.path.exists(p):
        sys.exit(
            f"Config not found: {p}\nRun: python {os.path.basename(__file__)} setup --email you@example.com"
        )
    with open(p, encoding="utf-8") as f:
        cfg = json.load(f)
    cfg.setdefault("host", DEFAULT_HOST)
    cfg.setdefault("port", DEFAULT_PORT)
    cfg.setdefault("trash", DEFAULT_TRASH)
    cfg.setdefault("cred_target", "imap-mail:" + cfg.get("email", ""))
    cfg.setdefault("sort", {"order": [], "folders": {}})
    cfg.setdefault("unsubscribe", {"targets": []})
    cfg["_path"] = p
    return cfg


def password(cfg: dict) -> str:
    if os.name == "nt":
        try:
            return cred_read(cfg["cred_target"])[1]
        except OSError:
            pass
    env = os.environ.get("IMAP_MAIL_PASSWORD")
    if env:
        return env
    if sys.stdin.isatty():
        return getpass.getpass("IMAP password: ")
    sys.exit("Password not found: run `setup` (Windows Credential Manager) or set IMAP_MAIL_PASSWORD")


def connect(cfg: dict):
    """Подключение с повторами: почтовые серверы рвут соединение при частых логинах."""
    addr = cfg["email"]
    pwd = password(cfg)
    last = None
    for attempt in range(4):
        try:
            m = imaplib.IMAP4_SSL(cfg["host"], int(cfg["port"]), timeout=60)
            m.login(addr, pwd)  # логин - полный адрес
            return m, addr
        except (imaplib.IMAP4.abort, OSError) as exc:
            last = exc
            time.sleep(2 + attempt * 3)
    raise SystemExit(f"Cannot connect to {cfg['host']}: {last}")


# ------------------------------------------------------------- IMAP helpers

def dec(value) -> str:
    if not value:
        return ""
    try:
        return str(make_header(decode_header(value)))
    except Exception:
        return str(value)


def _b64(chars) -> str:
    import base64

    b = "".join(chars).encode("utf-16-be")
    s = base64.b64encode(b).decode().rstrip("=").replace("/", ",")
    return "&" + s + "-"


def imap_utf7(folder: str) -> str:
    """Имена папок IMAP - modified UTF-7; кириллицу кодируем сами."""
    if folder.isascii():
        return folder
    out, buf = [], []
    for ch in folder:
        if 0x20 <= ord(ch) <= 0x7E:
            if buf:
                out.append(_b64(buf))
                buf = []
            out.append("&-" if ch == "&" else ch)
        else:
            buf.append(ch)
    if buf:
        out.append(_b64(buf))
    return "".join(out)


def imap_utf7_decode(name: str) -> str:
    import base64

    def rep(mt):
        s = mt.group(1).replace(",", "/")
        s += "=" * (-len(s) % 4)
        return base64.b64decode(s).decode("utf-16-be")

    return re.sub(r"&([^-]*)-", lambda mt: "&" if mt.group(1) == "" else rep(mt), name)


def qfolder(name: str) -> str:
    return '"' + imap_utf7(name) + '"'


def select(m, folder: str, readonly: bool = True):
    typ, data = m.select(qfolder(folder), readonly=readonly)
    if typ != "OK":
        sys.exit(f"Cannot open folder {folder}: {data}")


def folder_names(m) -> list:
    typ, data = m.list()
    names = []
    for raw in data or []:
        line = raw.decode("utf-8", "replace") if isinstance(raw, bytes) else str(raw)
        # "(\HasNoChildren) \"/\" \"INBOX\"" -> delimiter, then the name (quoted or not)
        mt = re.search(r'"[^"]*"\s+(?:"([^"]*)"|(\S+))\s*$', line)
        if mt:
            raw_name = mt.group(1) or mt.group(2)
            names.append({"name": imap_utf7_decode(raw_name), "imap": raw_name})
    return names


def parse_uids(values) -> list:
    out = []
    for v in values:
        for piece in str(v).replace(" ", ",").split(","):
            if piece:
                out.append(piece)
    return out


def has_cap(m, cap: str) -> bool:
    caps = [c.decode() if isinstance(c, bytes) else c for c in m.capabilities]
    return cap in caps


def move_uids(m, uids: list, dest: str, dry: bool = False) -> dict:
    """Перемещение через MOVE (или COPY + \\Deleted, если сервер без MOVE)."""
    uid_set = ",".join(uids)
    if dry:
        return {"would_move": uid_set, "to": dest}
    if has_cap(m, "MOVE"):
        typ, data = m.uid("MOVE", uid_set, qfolder(dest))
        if typ != "OK":
            sys.exit(f"MOVE failed: {data}")
        return {"moved": uid_set, "to": dest}
    typ, data = m.uid("COPY", uid_set, qfolder(dest))
    if typ != "OK":
        sys.exit(f"COPY failed: {data}")
    typ, data = m.uid("STORE", uid_set, "+FLAGS", "(\\Deleted)")
    if typ != "OK":
        sys.exit(f"STORE failed: {data}")
    if has_cap(m, "UIDPLUS"):
        m.uid("EXPUNGE", uid_set)
    else:
        m.expunge()
    return {"moved": uid_set, "to": dest}


# ------------------------------------------------------------------ commands

def cmd_setup(args):
    cfg_path = find_config(args.config)
    cfg = {}
    if os.path.exists(cfg_path):
        with open(cfg_path, encoding="utf-8") as f:
            cfg = json.load(f)
    if not args.email:
        sys.exit("setup needs --email")
    if args.password_file:
        with open(args.password_file, encoding="utf-8") as f:
            secret = f.read().strip()
    elif args.password_stdin:
        secret = sys.stdin.read().strip()
    else:
        secret = getpass.getpass("App password (not the account password): ").strip()
    if not secret:
        sys.exit("Empty password")
    target = cfg.get("cred_target") or ("imap-mail:" + args.email)
    stored = ""
    if os.name == "nt":
        cred_write(target, args.email, secret)
        stored = "Windows Credential Manager: " + target
        if args.password_file and os.path.exists(args.password_file):
            os.remove(args.password_file)
    else:
        stored = "credential manager is Windows-only: keep the password in IMAP_MAIL_PASSWORD or type it when asked"
    cfg.update({"email": args.email, "cred_target": target})
    cfg.setdefault("host", args.host or DEFAULT_HOST)
    cfg.setdefault("port", args.port or DEFAULT_PORT)
    cfg.setdefault("trash", DEFAULT_TRASH)
    cfg.setdefault("sort", {"order": [], "folders": {}})
    cfg.setdefault("unsubscribe", {"targets": []})
    if os.path.exists(cfg_path):
        with open(cfg_path, "w", encoding="utf-8") as f:
            json.dump(cfg, f, ensure_ascii=False, indent=2)
        note = f"Config updated: {cfg_path}"
    else:
        ex = os.path.join(SCRIPT_DIR, "imap_mail.example.json")
        if os.path.exists(ex):
            with open(ex, encoding="utf-8") as f:
                tmpl = json.load(f)
            for k, v in tmpl.items():
                if k in ("email", "cred_target"):
                    continue
                cfg.setdefault(k, v)
        with open(cfg_path, "w", encoding="utf-8") as f:
            json.dump(cfg, f, ensure_ascii=False, indent=2)
        note = f"Config written: {cfg_path}"
    print(f"Password stored in {stored}")
    print(note)


def cmd_folders(args):
    cfg = load_config(args.config)
    m, _ = connect(cfg)
    print(json.dumps(folder_names(m), ensure_ascii=False, indent=2))


def cmd_list(args):
    cfg = load_config(args.config)
    m, _ = connect(cfg)
    select(m, args.folder)
    crit = "(UNSEEN)" if args.unseen else "ALL"
    _, data = m.uid("search", None, crit)
    uids = (data[0] or b"").split()[-args.limit:]
    rows = []
    if uids:
        uid_set = b",".join(uids).decode()
        _, fetched = m.uid(
            "fetch",
            uid_set,
            "(FLAGS RFC822.SIZE BODY.PEEK[HEADER.FIELDS (DATE FROM TO SUBJECT MESSAGE-ID)])",
        )
        for part in fetched:
            if isinstance(part, tuple):
                meta = part[0].decode("utf-8", "replace")
                muid = re.search(r"UID (\d+)", meta)
                size = re.search(r"RFC822.SIZE (\d+)", meta)
                flags = re.search(r"FLAGS \(([^)]*)\)", meta)
                msg = email.message_from_bytes(part[1])
                rows.append(
                    {
                        "uid": int(muid.group(1)) if muid else None,
                        "date": dec(msg.get("Date")),
                        "from": dec(msg.get("From")),
                        "to": dec(msg.get("To")),
                        "subject": dec(msg.get("Subject")),
                        "size": int(size.group(1)) if size else None,
                        "seen": "\\Seen" in (flags.group(1) if flags else ""),
                    }
                )
    rows.sort(key=lambda r: r["uid"] or 0)
    print(json.dumps({"folder": args.folder, "count": len(rows), "messages": rows}, ensure_ascii=False, indent=2))


def body_text(msg, max_chars: int) -> str:
    plain = None
    html = None
    for part in msg.walk():
        if part.is_multipart():
            continue
        ctype = part.get_content_type()
        if ctype not in ("text/plain", "text/html"):
            continue
        payload = part.get_payload(decode=True) or b""
        charset = part.get_content_charset() or "utf-8"
        try:
            text = payload.decode(charset, "replace")
        except LookupError:
            text = payload.decode("utf-8", "replace")
        if ctype == "text/plain" and plain is None:
            plain = text
        elif ctype == "text/html" and html is None:
            html = text
    text = plain
    if text is None and html is not None:
        text = re.sub(r"(?is)<(script|style)[^>]*>.*?</\1>", " ", html)
        text = re.sub(r"(?i)<br\s*/?>|</p>", "\n", text)
        text = re.sub(r"<[^>]+>", " ", text)
        text = re.sub(r"[ \t]{2,}", " ", text)
    import html as htmllib

    text = htmllib.unescape(text or "")
    text = re.sub(r"[\u200b\u200a\u2009\u2002\u00a0\ufeff]", " ", text)
    lines = [re.sub(r"[ \t]+", " ", ln).strip() for ln in text.splitlines()]
    cleaned = []
    for ln in lines:
        if not ln and (not cleaned or not cleaned[-1]):
            continue
        cleaned.append(ln)
    text = "\n".join(cleaned).strip()
    if len(text) > max_chars:
        text = text[:max_chars] + "\n…[truncated]"
    return text


def cmd_read(args):
    cfg = load_config(args.config)
    m, _ = connect(cfg)
    select(m, args.folder)
    _, data = m.uid("fetch", str(args.uid), "(FLAGS RFC822.SIZE BODY.PEEK[])")
    raw, flags = None, ""
    for part in data:
        if isinstance(part, tuple):
            meta = part[0].decode("utf-8", "replace")
            mf = re.search(r"FLAGS \(([^)]*)\)", meta)
            flags = mf.group(1) if mf else ""
            raw = part[1]
            break
    if raw is None:
        sys.exit(f"Message uid={args.uid} not found in {args.folder}")
    msg = email.message_from_bytes(raw)
    attachments = []
    for part in msg.walk():
        fn = part.get_filename()
        if fn:
            attachments.append({"filename": dec(fn), "type": part.get_content_type()})
    out = {
        "folder": args.folder,
        "uid": args.uid,
        "flags": flags,
        "date": dec(msg.get("Date")),
        "from": dec(msg.get("From")),
        "to": dec(msg.get("To")),
        "cc": dec(msg.get("Cc")),
        "subject": dec(msg.get("Subject")),
        "message_id": msg.get("Message-ID"),
        "attachments": attachments,
        "body": body_text(msg, args.max_chars),
    }
    print(json.dumps(out, ensure_ascii=False, indent=2))


def cmd_search(args):
    cfg = load_config(args.config)
    m, _ = connect(cfg)
    select(m, args.folder)
    # imaplib кодирует str в ASCII -> запрос шлём байтами UTF-8 в кавычках, с CHARSET
    q = args.query.replace("\\", "\\\\").replace('"', '\\"')
    literal = b'"' + q.encode("utf-8") + b'"'
    typ, data = m.uid("search", "CHARSET", "UTF-8", "TEXT", literal)
    if typ != "OK":
        sys.exit(f"Search failed: {data}")
    uids = (data[0] or b"").split()[-args.limit:]
    rows = []
    if uids:
        uid_set = b",".join(uids).decode()
        _, fetched = m.uid("fetch", uid_set, "(FLAGS BODY.PEEK[HEADER.FIELDS (DATE FROM SUBJECT)])")
        for part in fetched:
            if isinstance(part, tuple):
                meta = part[0].decode("utf-8", "replace")
                muid = re.search(r"UID (\d+)", meta)
                msg = email.message_from_bytes(part[1])
                rows.append(
                    {
                        "uid": int(muid.group(1)) if muid else None,
                        "date": dec(msg.get("Date")),
                        "from": dec(msg.get("From")),
                        "subject": dec(msg.get("Subject")),
                    }
                )
    rows.sort(key=lambda r: r["uid"] or 0)
    print(json.dumps({"query": args.query, "count": len(rows), "messages": rows}, ensure_ascii=False, indent=2))


def cmd_move(args):
    cfg = load_config(args.config)
    m, _ = connect(cfg)
    select(m, args.folder, readonly=False)
    uids = parse_uids(args.uid)
    res = move_uids(m, uids, args.to, dry=args.dry_run)
    res.update({"folder": args.folder, "count": len(uids)})
    print(json.dumps(res, ensure_ascii=False, indent=2))


def cmd_delete(args):
    """По умолчанию - в Корзину; --permanent удаляет безвозвратно и требует --yes."""
    cfg = load_config(args.config)
    m, _ = connect(cfg)
    select(m, args.folder, readonly=False)
    uids = parse_uids(args.uid)
    if args.permanent:
        if not args.yes:
            sys.exit("Permanent delete requires --yes")
        if args.dry_run:
            print(json.dumps({"would_purge": ",".join(uids), "folder": args.folder}, ensure_ascii=False))
            return
        uid_set = ",".join(uids)
        typ, data = m.uid("STORE", uid_set, "+FLAGS", "(\\Deleted)")
        if typ != "OK":
            sys.exit(f"STORE failed: {data}")
        if has_cap(m, "UIDPLUS"):
            m.uid("EXPUNGE", uid_set)
        else:
            m.expunge()
        print(json.dumps({"purged": uid_set, "folder": args.folder}, ensure_ascii=False))
        return
    res = move_uids(m, uids, args.trash or cfg["trash"], dry=args.dry_run)
    res.update({"folder": args.folder, "count": len(uids)})
    print(json.dumps(res, ensure_ascii=False, indent=2))


def cmd_mkdir(args):
    cfg = load_config(args.config)
    m, _ = connect(cfg)
    for name in args.name:
        typ, data = m.create(qfolder(name))
        print(json.dumps({"folder": name, "result": typ}, ensure_ascii=False))


def cmd_rmdir(args):
    cfg = load_config(args.config)
    m, _ = connect(cfg)
    for name in args.name:
        typ, data = m.delete(qfolder(name))
        print(json.dumps({"folder": name, "result": typ}, ensure_ascii=False))


def cmd_flag(args):
    cfg = load_config(args.config)
    m, _ = connect(cfg)
    select(m, args.folder, readonly=False)
    uids = ",".join(parse_uids(args.uid))
    op, flag = ("+FLAGS", "(\\Seen)") if args.action == "read" else ("-FLAGS", "(\\Seen)")
    typ, data = m.uid("STORE", uids, op, flag)
    if typ != "OK":
        sys.exit(f"STORE failed: {data}")
    print(json.dumps({"uids": uids, "action": args.action, "folder": args.folder}, ensure_ascii=False))


# ------------------------------------------------------------------- sorting

def sender_addr(from_hdr: str) -> str:
    return parseaddr(from_hdr or "")[1].lower()


def rule_match(rule: dict, addr: str, subject: str) -> bool:
    for exact in rule.get("addresses", []):
        if addr == exact.lower():
            return True
    domain = addr.split("@")[-1]
    for d in rule.get("domains", []):
        d = d.lower()
        if domain == d or domain.endswith("." + d):
            return True
    for pattern in rule.get("subject_re", []):
        try:
            if re.search(pattern, subject, re.I):
                return True
        except re.error:
            continue
    return False


def classify(rules: dict, from_hdr: str, subject: str):
    addr = sender_addr(from_hdr)
    for folder in rules.get("order", []):
        rule = rules.get("folders", {}).get(folder)
        if rule and rule_match(rule, addr, subject):
            return folder
    return None


def cmd_sort(args):
    cfg = load_config(args.config)
    rules = cfg.get("sort") or {}
    if not rules.get("folders") or not rules.get("order"):
        sys.exit(f"No sort rules in {cfg['_path']} (section \"sort\": order + folders). See imap_mail.example.json")
    m, _ = connect(cfg)
    src = args.folder
    select(m, src)
    _, data = m.uid("search", None, args.query or "ALL")
    uids = (data[0] or b"").split()
    rows = []
    for i in range(0, len(uids), 200):
        chunk = b",".join(uids[i : i + 200]).decode()
        _, fetched = m.uid("fetch", chunk, "(BODY.PEEK[HEADER.FIELDS (FROM SUBJECT DATE)])")
        for part in fetched:
            if isinstance(part, tuple):
                meta = part[0].decode("utf-8", "replace")
                mt = re.search(r"UID (\d+)", meta)
                msg = email.message_from_bytes(part[1])
                rows.append(
                    {
                        "uid": int(mt.group(1)) if mt else None,
                        "from": dec(msg.get("From")),
                        "subject": dec(msg.get("Subject")),
                        "date": dec(msg.get("Date")),
                    }
                )
    rows.sort(key=lambda r: r["uid"] or 0)

    buckets = {f: [] for f in rules["order"]}
    rest = []
    for r in rows:
        f = classify(rules, r["from"], r["subject"])
        (buckets[f] if f else rest).append(r)

    def summary_of(items):
        counts = {}
        for r in items:
            a = sender_addr(r["from"])
            counts[a] = counts.get(a, 0) + 1
        return dict(sorted(counts.items(), key=lambda kv: -kv[1]))

    for folder, items in list(buckets.items()) + [(f"(stay in {src})", rest)]:
        print(f"\n== {folder}: {len(items)} ==")
        for sender, n in list(summary_of(items).items())[:40]:
            print(f"  {n:4d}  {sender}")
    if args.json_out:
        out = {"summary": {f: {"count": len(i), "senders": summary_of(i)} for f, i in buckets.items()},
               "uids": {f: [r["uid"] for r in i] for f, i in buckets.items()}}
        with open(args.json_out, "w", encoding="utf-8") as f:
            json.dump(out, f, ensure_ascii=False, indent=1)
        print("\nJSON:", args.json_out)

    if not args.apply:
        return
    have = {f["name"] for f in folder_names(m)}
    missing = [f for f in buckets if f not in have]
    if missing:
        if args.create:
            for f in missing:
                m.create(qfolder(f))
                print(f"created folder {f}")
        else:
            sys.exit(f"Missing target folders: {', '.join(missing)} (add --create or create them with mkdir)")
    select(m, src, readonly=False)  # для MOVE нужен RW-доступ
    for folder, items in buckets.items():
        uids = [str(r["uid"]) for r in items]
        for i in range(0, len(uids), 100):
            move_uids(m, uids[i : i + 100], folder)
        print(f"moved to {folder}: {len(uids)}")


# ---------------------------------------------------------------- unsubscribe

def parse_list_unsubscribe(value: str):
    urls, mailtos = [], []
    for part in re.findall(r"<([^>]+)>", value or ""):
        part = part.strip()
        if part.lower().startswith("mailto:"):
            mailtos.append(part[7:])
        elif part.lower().startswith(("http://", "https://")):
            urls.append(part)
    return urls, mailtos


def http_unsub(url: str, one_click: bool, unverified_ok: bool = False) -> str:
    data = b"List-Unsubscribe=One-Click" if one_click else None
    req = urllib.request.Request(url, data=data, headers={"User-Agent": UA})
    if data:
        req.add_header("Content-Type", "application/x-www-form-urlencoded")
    ctx = None
    if unverified_ok:
        ctx = ssl.create_default_context()
        ctx.check_hostname = False
        ctx.verify_mode = ssl.CERT_NONE
    try:
        with urllib.request.urlopen(req, timeout=25, context=ctx) as resp:
            return f"HTTP {resp.status}"
    except urllib.error.HTTPError as exc:
        if exc.code == 415 and one_click:
            return http_unsub(url, False, unverified_ok)  # some platforms want a plain GET
        return f"HTTP {exc.code}"
    except ssl.SSLCertVerificationError:
        if not unverified_ok:
            return http_unsub(url, one_click, True)
        return "TLS error"
    except Exception as exc:  # noqa: BLE001
        return f"error: {type(exc).__name__}: {str(exc)[:80]}"


LINK_RX = re.compile(r"https?://[^\s\"'<>)\]]+", re.I)
KEY_RX = re.compile(r"unsub|отпис|settings|preferences|opt.?out|subscription", re.I)


def links_from_body(msg, limit: int = 12) -> list:
    html, plain = [], []
    for part in msg.walk():
        ctype = part.get_content_type()
        if ctype == "text/html":
            payload = part.get_payload(decode=True) or b""
            html.append(payload.decode(part.get_content_charset() or "utf-8", "replace"))
        elif ctype == "text/plain":
            payload = part.get_payload(decode=True) or b""
            plain.append(payload.decode(part.get_content_charset() or "utf-8", "replace"))
    cands = []
    for h in html:
        for href in re.findall(r'(?i)href=["\']([^"\']+)["\']', h):
            if href.startswith(("http://", "https://")):
                cands.append(href)
    for t in plain:
        cands.extend(LINK_RX.findall(t))
    out = []
    for u in cands:
        u = u.replace("&amp;", "&").rstrip(".,;")
        if KEY_RX.search(u) and u not in out:
            out.append(u)
    return out[:limit]


def last_message_from(m, folder: str, addr: str):
    select(m, folder)
    typ, data = m.uid("search", None, "FROM", f'"{addr}"')
    if typ != "OK":
        return None
    uids = (data[0] or b"").split()
    if not uids:
        return None
    uid = uids[-1]
    _, fetched = m.uid("fetch", uid.decode(), "(BODY.PEEK[])")
    for part in fetched:
        if isinstance(part, tuple):
            return int(uid), email.message_from_bytes(part[1])
    return None


def cmd_unsubscribe(args):
    cfg = load_config(args.config)
    targets = list(args.sender or [])
    if args.all or not targets:
        targets += [t for t in cfg.get("unsubscribe", {}).get("targets", []) if t not in targets]
    if not targets:
        sys.exit("No senders: pass --sender ADDR or list them under \"unsubscribe\": {\"targets\": [...]} in the config")
    apply_ = args.apply
    m, _ = connect(cfg)
    report = []
    for sender in targets:
        found = last_message_from(m, args.folder, sender)
        if not found:
            report.append({"sender": sender, "result": f"no message from this sender in {args.folder}"})
            continue
        uid, msg = found
        hdr = msg.get("List-Unsubscribe") or ""
        post = msg.get("List-Unsubscribe-Post") or ""
        urls, mailtos = parse_list_unsubscribe(hdr)
        one_click = "List-Unsubscribe=One-Click" in post
        body_links = []
        if not urls and args.from_body:
            body_links = links_from_body(msg)
        row = {"sender": sender, "uid": uid, "one_click": one_click, "urls": urls, "mailto": mailtos, "body_links": body_links}
        if not urls and not body_links:
            row["result"] = "no List-Unsubscribe" + ("" if args.from_body else " (try --from-body)")
        elif not apply_:
            row["result"] = "plan"
        else:
            results = []
            for url in urls or body_links:
                results.append({"url": url[:120], "result": http_unsub(url, one_click and url in urls)})
                time.sleep(0.7)
            if not urls and not body_links and mailtos:
                results.append({"mailto": mailtos[0][:120], "result": "needs SMTP - skipped"})
            row["results"] = results
        report.append(row)
        line = f"{sender}: "
        if "results" in row:
            line += "; ".join(r["result"] for r in row["results"])
        else:
            line += row.get("result", "plan")
        print(line)
    if not apply_:
        print(json.dumps(report, ensure_ascii=False, indent=1))


# ------------------------------------------------------------------ argparse

def build_parser():
    p = argparse.ArgumentParser(
        prog="imap_mail.py",
        description="IMAP mailbox CLI: read, search, file, sort, unsubscribe. Config: imap_mail.json / --config / IMAP_MAIL_CONFIG",
    )
    p.add_argument("--config", help="path to imap_mail.json")
    sub = p.add_subparsers(dest="cmd", required=True)

    def add_common(sp):
        sp.add_argument("--config", default=argparse.SUPPRESS, help="path to imap_mail.json")

    s = sub.add_parser("setup", help="store password + write config")
    add_common(s)
    s.add_argument("--email", required=True)
    s.add_argument("--host")
    s.add_argument("--port", type=int)
    s.add_argument("--password-file", help="file with the app password (deleted after storing)")
    s.add_argument("--password-stdin", action="store_true", help="read the password from stdin")
    s.set_defaults(func=cmd_setup)

    s = sub.add_parser("folders", help="list folders")
    add_common(s)
    s.set_defaults(func=cmd_folders)

    s = sub.add_parser("list", help="last messages of a folder")
    add_common(s)
    s.add_argument("--folder", default="INBOX")
    s.add_argument("--limit", type=int, default=20)
    s.add_argument("--unseen", action="store_true")
    s.set_defaults(func=cmd_list)

    s = sub.add_parser("read", help="read one message by uid")
    add_common(s)
    s.add_argument("--uid", type=int, required=True)
    s.add_argument("--folder", default="INBOX")
    s.add_argument("--max-chars", type=int, default=6000)
    s.set_defaults(func=cmd_read)

    s = sub.add_parser("search", help="IMAP TEXT search")
    add_common(s)
    s.add_argument("--query", required=True)
    s.add_argument("--folder", default="INBOX")
    s.add_argument("--limit", type=int, default=20)
    s.set_defaults(func=cmd_search)

    s = sub.add_parser("move", help="move uids to a folder")
    add_common(s)
    s.add_argument("--uid", nargs="+", required=True)
    s.add_argument("--folder", default="INBOX")
    s.add_argument("--to", required=True)
    s.add_argument("--dry-run", action="store_true")
    s.set_defaults(func=cmd_move)

    s = sub.add_parser("delete", help="move uids to Trash (or purge with --permanent --yes)")
    add_common(s)
    s.add_argument("--uid", nargs="+", required=True)
    s.add_argument("--folder", default="INBOX")
    s.add_argument("--trash", help="trash folder name (default: config trash)")
    s.add_argument("--permanent", action="store_true")
    s.add_argument("--yes", action="store_true")
    s.add_argument("--dry-run", action="store_true")
    s.set_defaults(func=cmd_delete)

    s = sub.add_parser("mkdir", help="create folders")
    add_common(s)
    s.add_argument("--name", nargs="+", required=True)
    s.set_defaults(func=cmd_mkdir)

    s = sub.add_parser("rmdir", help="delete an empty folder")
    add_common(s)
    s.add_argument("--name", nargs="+", required=True)
    s.set_defaults(func=cmd_rmdir)

    s = sub.add_parser("flag", help="mark read / unread")
    add_common(s)
    s.add_argument("--uid", nargs="+", required=True)
    s.add_argument("--folder", default="INBOX")
    s.add_argument("--action", choices=["read", "unread"], required=True)
    s.set_defaults(func=cmd_flag)

    s = sub.add_parser("sort", help="file messages into folders by rules from the config")
    add_common(s)
    s.add_argument("--folder", default="INBOX")
    s.add_argument("--query", help='IMAP search criteria instead of ALL, e.g. "UNSEEN" or "SINCE 01-Dec-2026"')
    s.add_argument("--apply", action="store_true")
    s.add_argument("--create", action="store_true", help="create missing target folders")
    s.add_argument("--json-out")
    s.set_defaults(func=cmd_sort)

    s = sub.add_parser("unsubscribe", help="opt out via List-Unsubscribe headers")
    add_common(s)
    s.add_argument("--sender", action="append", help="sender address (repeatable)")
    s.add_argument("--all", action="store_true", help="use targets from the config")
    s.add_argument("--folder", default="INBOX")
    s.add_argument("--apply", action="store_true", help="really send the requests (default: plan only)")
    s.add_argument("--from-body", action="store_true", help="also look for unsubscribe links in the letter body")
    s.set_defaults(func=cmd_unsubscribe)

    return p


def main():
    args = build_parser().parse_args()
    args.func(args)


if __name__ == "__main__":
    main()
