# odd-jobs

Small utilities that take routine friction out of the way. One annoyance, one tiny
tool: set it up once and forget it. Each tool finishes in a fraction of a second,
leaves no background process behind and needs no administrator rights unless its
README says so.

The name is the whole idea: odd jobs — the little chores nobody wants to do by hand.

## Utilities

| Tool | What it does | Platform | Folder |
|---|---|---|---|
| **bt-audio** | Reconnects a paired Bluetooth speaker or headphones after sleep, reboot and unlock. Registers a Scheduled Task with three triggers; exits in ~0.1 s when the device is already connected. Uses the same driver call as the "Connect" button in Windows Settings. | Windows 10/11 | [bt-audio](bt-audio/) |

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

## Rules for this repo

- No personal data: no user paths, logins, tokens, chat ids, e-mail addresses or
  device identifiers. Anything machine-specific is a flag or is detected at runtime.
- No background daemons. A tool runs when the system gives it a reason to run,
  does its job and exits.
- One folder per tool, its own README, its own exit codes.
- Binaries are committed so a tool works without a compiler. Sources sit next to them.

## License

MIT — see [LICENSE](LICENSE).
