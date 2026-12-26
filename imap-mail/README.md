# imap-mail

One small Python file to work with an IMAP mailbox from the command line: read and
search letters, move them into folders, file the Inbox by rules and unsubscribe from
mailings by their own `List-Unsubscribe` header.

- No third-party packages — Python 3.9+ standard library only (`imaplib`, `email`, `urllib`).
- Works with any IMAP over SSL server; defaults are tuned for Yandex.Mail (`imap.yandex.ru:993`).
- The password is not stored in the config: on Windows it goes to the Windows Credential
  Manager, on other systems it comes from an environment variable or the prompt.
- Each command does one thing and prints JSON (or a short text report) — easy to use
  from scripts and from an AI agent.
- Safe defaults: reading never marks letters as read; `delete` goes to Trash; permanent
  delete needs `--permanent --yes`; every mutating command supports `--dry-run`.

## Install

Python 3.9+ and nothing else:

```bash
git clone https://github.com/AloneEgo/odd-jobs.git
cd odd-jobs/imap-mail
cp imap_mail.example.json imap_mail.json     # then edit it, see below
```

Put `imap_mail.py` wherever you like (the config sits next to it), or point to a config
with `--config PATH` / env `IMAP_MAIL_CONFIG`.

## Config

`imap_mail.json` next to the script:

```json
{
  "email": "you@yandex.ru",
  "host": "imap.yandex.ru",
  "port": 993,
  "cred_target": "imap-mail:you@yandex.ru",
  "trash": "Удаленные",
  "unsubscribe": { "targets": ["news@example.com"] },
  "sort": {
    "order": ["Чеки", "Уведомления", "Рассылки"],
    "folders": {
      "Чеки": { "addresses": [], "domains": ["ofd.ru", "taxcom.ru"], "subject_re": ["кассовый чек"] }
    }
  }
}
```

- `trash` — name of the Trash folder on the server (`Удаленные` on Yandex, `Trash` on Gmail).
- `unsubscribe.targets` — senders you want `unsubscribe --all` to handle.
- `sort.order` — folders in priority order (first match wins); `sort.folders.<name>` holds
  `addresses` (exact sender), `domains` (sender domain and its subdomains) and
  `subject_re` (regular expressions against the Subject). Anything unmatched stays put.

Set the account up in one step — the app password is typed hidden or read from a file
and immediately stored, the file is deleted:

```bash
python imap_mail.py setup --email you@yandex.ru --password-file /path/app-password.txt
python imap_mail.py setup --email you@yandex.ru             # prompt instead (any OS)
python imap_mail.py setup --email you@yandex.ru --host imap.gmail.com --port 993
```

The password must be an **app password** (for Yandex: `id.yandex.ru/security/app-passwords`,
16 letters), the full address is the login. Outside Windows `setup` only writes the config —
export `IMAP_MAIL_PASSWORD` or type the password when asked.

## Commands

```bash
python imap_mail.py folders
python imap_mail.py list --limit 20                    # JSON, newest last
python imap_mail.py list --unseen --limit 10
python imap_mail.py read --uid 92100 --max-chars 4000
python imap_mail.py search --query "чек" --limit 5
python imap_mail.py move --uid 92093 --to "Чеки" --dry-run
python imap_mail.py delete --uid 92093                 # to Trash
python imap_mail.py delete --uid 92093 --permanent --yes
python imap_mail.py flag --uid 92093 --action read     # or unread
python imap_mail.py mkdir --name "Чеки" "Рассылки"
python imap_mail.py rmdir --name "Old"                 # empty folders only
```

All commands take `--folder` (default `INBOX`); Russian folder names are translated to
IMAP's modified UTF-7 for you.

### sort — file the Inbox by rules

```bash
python imap_mail.py sort                    # plan: counters per folder + senders
python imap_mail.py sort --json-out plan.json
python imap_mail.py sort --apply --create  # create missing folders and move
python imap_mail.py sort --query "SINCE 01-Dec-2026" --apply
```

Look at the plan first: a mailing with "чек" in its subject, or a shop that sends both
order statuses and marketing, is easier to catch by eye than by rule.

### unsubscribe — opt out by header

```bash
python imap_mail.py unsubscribe --sender no-reply@example.com --folder INBOX
python imap_mail.py unsubscribe --sender no-reply@example.com --apply
python imap_mail.py unsubscribe --all --apply            # targets from the config
python imap_mail.py unsubscribe --sender a@b.c --from-body    # look in the letter body too
```

For each sender the newest letter is read, `List-Unsubscribe` / `List-Unsubscribe-Post`
parsed, and with `--apply` a one-click POST (RFC 8058) or a plain GET is sent to every
link in the header; an `HTTP 200`-ish answer means the platform accepted it. `mailto:`
targets are listed but not used (that would need SMTP). Without `--apply` it is a plan only.

Some senders do not supply a working link: a self-signed certificate is retried once
without verification, a `415` on one-click is retried as GET, and when there is no
header at all `--from-body` greps the letter for `unsubscribe / отписаться / settings /
preferences` links. If nothing works, the only reliable option left is a mailbox-side
filter — the server then files new letters without your help.

## Notes and pitfalls (learned on Yandex)

- Frequent logins make the server drop the connection (`IMAP4.abort`) — the client retries
  4 times with backoff; inside your own scripts reuse one connection instead of calling
  the CLI in a loop.
- Cyrillic search needs `UID SEARCH CHARSET UTF-8 TEXT "..."` with the query sent as
  **bytes** — `imaplib` encodes `str` as ASCII and fails; `search` does that for you.
- A folder opened read-only refuses MOVE/STORE (`[CLIENTBUG] Can not move from read-only
  folder`) — `move`, `delete`, `flag` and `sort --apply` reopen it read-write.
- Do not mix `BODY.PEEK[]` with header names in one `FETCH` (`BAD Command syntax error`);
  the client reads the whole letter and takes headers from the parsed message.
- UIDs are valid only inside the folder they were listed from — re-list after a move, and
  never keep a UID list across folders.
- `BODY.PEEK[...]` keeps letters unread; only `flag` changes `\Seen`.

## Files

| File | Purpose |
|---|---|
| `imap_mail.py` | the whole tool, single file |
| `imap_mail.example.json` | config template with sample rules |

## License

MIT — see [../LICENSE](../LICENSE).
