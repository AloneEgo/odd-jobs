# tg-media-bot

**A Telegram chat bot made of code only — no LLM, no agent, no tokens spent.**
Send a video link and it comes back as a downloaded `.mp4` reply. Send a voice note,
a video note (кружок) or any video/audio and the speech comes back as text (local STT).
Send anything else and nothing happens. Every failure is answered with its error text.

Unlike the rest of this repo this one is a *service*: it stays alive and polls Telegram for updates.

## What it answers to

| Message | Reply |
|---|---|
| video link (Instagram, TikTok, YouTube, X, VK, Rutube, Dzen, Twitch, Pinterest, Threads, Likee, Facebook/FB Watch) | the video, sent as a reply to that message |
| voice note, video note (кружок), video, audio file | `🎙️ "<local transcript>"` as a reply |
| any failure (download error, size limit, STT error, upload error) | `⚠️ <what>: <error text>` as a reply |
| ordinary text, photos, stickers, commands, other links | nothing — the bot never chats |

Only chats listed in `TG_MEDIA_ALLOWED_CHATS` are served (empty list = any chat).

## Install

1. `@BotFather` → `/newbot` → copy the token.
2. **Let the bot see group messages.** New bots are privacy-mode: in groups they only get
   commands. Either `@BotFather` → `/mybots` → bot → Bot Settings → Group Privacy →
   Turn off, then remove and re-add the bot, or make the bot an administrator of the chat.
3. `cp .env.example .env` and fill it in (`TG_MEDIA_BOT_TOKEN`, `TG_MEDIA_ALLOWED_CHATS`,
   `TG_MEDIA_STT_CMD`, see the file).
4. `python tg_media_bot.py` — run it in a console, or register a Scheduled Task
   (`pythonw.exe tg_media_bot.py`, working dir = this folder) for autostart:

   ```powershell
   $a = New-ScheduledTaskAction -Execute "C:\Tools\python-3.14\pythonw.exe" `
        -Argument "C:\Tools\tg-media-bot\tg_media_bot.py" `
        -WorkingDirectory "C:\Tools\tg-media-bot"
   $t = New-ScheduledTaskTrigger -AtLogOn -User $env:USERNAME
   Register-ScheduledTask -TaskName "TgMediaBot" -Action $a -Trigger $t -Force
   Start-ScheduledTask -TaskName "TgMediaBot"
   ```

   Log line `tg-media-bot started; allowed chats: …` in `bot.log` confirms it came up;
   `409 Conflict` in the log means a second copy of the bot is running — kill the older one.

Requirements: Python 3.9+ (standard library only), [link-video](../link-video/) with yt-dlp,
and a local STT command (any tool with the interface `STT_CMD INPUT OUTPUT --language ru`;
a GigaAM wrapper like `gigaam.cmd` is what this was built for).

## Limits

- Sending video: the cloud Telegram Bot API takes files up to **50 MB** — the default cap is
  49 MB / 720p. When a clip is bigger the bot replies with the error
  `video is larger than 49 MB (try --max-height 480)`; lower `TG_MEDIA_MAX_HEIGHT`/`TG_MEDIA_MAX_MB`
  if you prefer trying 480p.
- Receiving files (voice/video notes don't hit this): `getFile` on the cloud Bot API gives at most
  **20 MB**; a bigger file gets the error reply telling its size. A local Bot API server lifts
  both limits to 2 GB (not used here).

## How it works

- Long polling `getUpdates` (50 s wait), offset kept in `state.json` — no webhooks, no open ports.
- All API calls go to `https://api.telegram.org`; on connection errors it falls back to the
  Telegram datacenter IPs `149.154.167.220` / `149.154.166.110` (useful where the domain is
  blocked or reset).
- The video path shells out to `link-video/link_video.py`; the speech path downloads the Telegram
  file, runs `TG_MEDIA_STT_CMD` and deletes the copy.
- Log: `bot.log` (1 MB × 3 rotations).
