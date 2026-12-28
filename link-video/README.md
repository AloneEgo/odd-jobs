# link-video

One small Python file that pulls the video behind a link from chat — Instagram Reels
and posts, TikTok, YouTube, X, VK, anything yt-dlp knows — and prints exactly where
the file landed, as one JSON line.

- Standard library only; the actual download is done by [yt-dlp](https://github.com/yt-dlp/yt-dlp)
  (`pip install yt-dlp`).
- Saves an `.mp4` at up to 720p (`--max-height`) and refuses files over 45 MB (`--max-mb`)
  so the result still fits a Telegram bot upload.
- Accepts a bare URL or a whole share message with text around it; tracking parameters
  (`?igsh=…`) are ignored by yt-dlp.
- Login-walled posts: `--cookies-from-browser chrome` (or `firefox`, `edge`) or
  `--cookies cookies.txt` (Netscape format).
- Exit codes: `0` ok, `2` yt-dlp missing, `3` download failed, `4` result bigger than
  `--max-mb`. On failure the JSON carries `ok: false` and a one-line `error`.

## Install

Python 3.9+ and yt-dlp:

```bash
pip install yt-dlp
```

The script finds yt-dlp in this order: `$YTDLP` (path to the executable), `yt-dlp` on
`PATH`, `~/bin/yt-dlp/venv/` (a dedicated venv), `python -m yt_dlp`.

## Use

```bash
python link_video.py -o out "https://www.instagram.com/reel/XXXXXXXXXXX/"
# {"ok": true, "url": "...", "path": "out/uploader-XXXXXXXXXXX.mp4", "title": "...", "size_mb": 12.59}
```

From a share message, quotes and all:

```bash
python link_video.py -o out "look at this https://www.instagram.com/reel/XXXXXXXXXXX/?igsh=abc"
```

Smaller file:

```bash
python link_video.py -o out --max-height 480 "https://..."
```

Pretty JSON for several links:

```bash
python link_video.py --json -o out URL1 URL2
```

## Limits

- One video per link: playlists and photo carousels are not expanded (`--no-playlist`).
- Live streams and DRM-protected media are not supported by yt-dlp.
- Instagram sometimes answers with "empty media response" for posts that need a login —
  that is the cue for `--cookies-from-browser`.
