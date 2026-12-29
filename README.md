# odd-jobs

**Windows forgets your Bluetooth speaker after sleep and asks you to press "Connect" by hand — this repo removes that kind of annoyance.** Small tools, one folder each: set it up once and forget it. A tool finishes in a fraction of a second, leaves no background process behind and needs no administrator rights unless its README says so.

![bt-audio — real output on Windows 11](docs/screenshot.png)

The name is the whole idea: odd jobs — the little chores nobody wants to do by hand.

## Utilities

| Tool | What it does | Platform | Folder |
|---|---|---|---|
| **bt-audio** | Reconnects a paired Bluetooth speaker or headphones after sleep, reboot and unlock. Registers a Scheduled Task with three triggers; exits in ~0.1 s when the device is already connected. Uses the same driver call as the "Connect" button in Windows Settings. | Windows 10/11 | [bt-audio](bt-audio/) |
| **imap-mail** | One Python file for an IMAP mailbox: list/read/search, move/delete/flag, file the Inbox into folders by rules, unsubscribe from mailings via `List-Unsubscribe`. Any IMAP server, Yandex defaults, no dependencies, password in the OS credential manager. | any (Python 3.9+) | [imap-mail](imap-mail/) |
| **link-video** | Download the video behind a chat link (Instagram Reels/posts, TikTok, YouTube, X — anything yt-dlp supports): one JSON line with the saved `.mp4` path, 720p cap and 45 MB limit so it still fits a Telegram upload, cookies passthrough for login-walled posts. | any (Python 3.9+ + yt-dlp) | [link-video](link-video/) |
| **set-wallpaper** | Set the desktop wallpaper to one image file from PowerShell: same `SystemParametersInfo` call Settings makes, optional fill/center/span style, Unicode paths. | Windows 10/11 | [set-wallpaper](set-wallpaper/) |
| **alice-relay** | Yandex Dialogs skill that turns a smart speaker into a family intercom: «передай Ане …» posts the text to a messenger through a command you configure (e.g. a Telegram bot bridge), «прочитай сообщения» reads replies back. Recognition and speech by Yandex, no LLM. Long-running (HTTP server + reverse tunnel). | any (Python 3.9+) | [alice-relay](alice-relay/) |
| **tg-media-bot** | Telegram chat bot with no AI: a video link comes back as a downloaded video reply, a voice note / кружок / video comes back as local STT text, any failure comes back as its error text; everything else is ignored. Long-running (polls Telegram). | any (Python 3.9+ + yt-dlp + local STT) | [tg-media-bot](tg-media-bot/) |

## How the repo is organised

```
<tool-name>/
  README.md      what it does, how to install, how it works, limits
  <source>       the code
  <tool>.exe     ready-to-run binary, where a binary makes sense
  install.*      one-step setup, where setup is needed
```

## Install a tool

Clone the repo and follow the tool's own README, e.g. for `bt-audio`:

```powershell
git clone https://github.com/AloneEgo/odd-jobs.git
powershell -ExecutionPolicy Bypass -File odd-jobs\bt-audio\install.ps1
```

For `imap-mail`, Python 3.9+ is the only requirement (config is copied from the shipped example):

```bash
git clone https://github.com/AloneEgo/odd-jobs.git
cp odd-jobs/imap-mail/imap_mail.example.json odd-jobs/imap-mail/imap_mail.json
python odd-jobs/imap-mail/imap_mail.py setup --email you@yandex.ru
```

## Rules for this repo

- No personal data: no user paths, logins, tokens, chat ids, e-mail addresses or
  device identifiers. Anything machine-specific is a flag or is detected at runtime.
- No background daemons. A tool runs when the system gives it a reason to run,
  does its job and exits.
- One folder per tool, its own README, its own exit codes.
- Binaries are committed so a tool works without a compiler. Sources sit next to them.
- Personal data lives in a config file that is never committed; every tool ships an
  `.example` config instead, and secrets are kept in the OS credential store.
- The repo is the home for every reusable chore-fixer: when a new utility appears or an
  existing one changes, its folder, its README and the table above are updated in the
  same pass — nothing useful stays only on the maintainer's disk.

## License

MIT — see [LICENSE](LICENSE).
