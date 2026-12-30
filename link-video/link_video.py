#!/usr/bin/env python3
"""link-video — download the video behind a link and print where it landed.

    link_video.py URL [URL ...] [-o OUTDIR] [--max-height 720] [--max-mb 45] [--json]

Works for any site yt-dlp supports (Instagram Reels/Posts, TikTok, YouTube, X, VK ...).
Forwards ``--cookies-from-browser`` / ``--cookies`` to yt-dlp for login-walled posts.

Exit codes: 0 ok, 2 yt-dlp missing, 3 download failed, 4 result larger than --max-mb.
Prints one JSON line per URL on stdout (with --json the JSON is pretty-printed).
"""
from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path
from urllib.parse import parse_qs, urlparse

_URL_RE = re.compile(r"https?://\S+")
# 0xC000013A = STATUS_CONTROL_C_EXIT (unsigned / signed forms)
_CRASH_CODES = {0xC000013A, 0xC000013A - 0x100000000}
# Without this a console-less parent (pythonw / Scheduled Task) makes Windows pop up a
# visible console window for the yt-dlp child.
_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0) if sys.platform == "win32" else 0


def find_ytdlp() -> list[str] | None:
    """Return the argv prefix for yt-dlp: an executable, or [python, -m, yt_dlp]."""
    env = os.environ.get("YTDLP", "").strip()
    if env and Path(env).is_file():
        return [env]
    exe = shutil.which("yt-dlp") or shutil.which("yt-dlp.exe")
    if exe:
        return [exe]
    home = Path.home()
    for cand in (
        home / "bin" / "yt-dlp" / "venv" / "Scripts" / "yt-dlp.exe",
        home / "bin" / "yt-dlp" / "venv" / "bin" / "yt-dlp",
        home / ".local" / "bin" / "yt-dlp",
    ):
        if cand.is_file():
            return [str(cand)]
    try:
        import yt_dlp  # noqa: F401
        return [sys.executable, "-m", "yt_dlp"]
    except ImportError:
        return None


def first_url(text: str) -> str:
    """Accept a bare URL or a share message that carries one."""
    text = text.strip()
    if text.startswith(("http://", "https://")):
        return text
    m = _URL_RE.search(text)
    return m.group(0) if m else text


_VIDEO_EXTS = (".mp4", ".mkv", ".webm", ".mov")


def _video_id_from_url(url: str) -> str:
    """Best-effort id from a URL: ?v=…, /shorts/<id>, /reel/<id>, /video/<id>, last path part."""
    p = urlparse(url)
    q = parse_qs(p.query).get("v")
    if q and q[0]:
        return q[0]
    parts = [s for s in p.path.split("/") if s]
    return parts[-1] if parts else ""


def _resolve_path(lines: list[str], outdir: Path, url: str) -> Path | None:
    """Find the file yt-dlp said it produced: printed path → printed candidates → id glob."""
    printed = Path(lines[0])
    if printed.is_file():
        return printed
    # some extractors print the path before merging; take the last existing candidate
    cands = [Path(ln) for ln in lines if ln.lower().endswith(_VIDEO_EXTS)]
    for c in reversed(cands):
        if c.is_file():
            return c
    vid = _video_id_from_url(url)
    if vid:
        matches = [f for f in outdir.glob(f"*{vid}*")
                   if f.is_file() and f.suffix.lower() in _VIDEO_EXTS and not re.search(r"\.f\d+$", f.stem)]
        if matches:
            return max(matches, key=lambda f: f.stat().st_mtime)
    return None


def run_one(ytdlp: list[str], url: str, args) -> tuple[dict, int]:
    outdir = Path(args.outdir).expanduser()
    outdir.mkdir(parents=True, exist_ok=True)
    argv = [
        *ytdlp, "--no-warnings", "--no-progress", "--no-playlist",
        "--restrict-filenames", "--merge-output-format", "mp4",
        "-S", f"res:{args.max_height}", "-S", "ext:mp4:m4a",
        "-o", str(outdir / "%(uploader,channel,creator|video)s-%(id)s.%(ext)s"),
        "--print", "after_move:filepath",
        "--print", "after_move:title",
    ]
    if args.max_mb > 0:
        argv += ["--max-filesize", f"{args.max_mb}M"]
    if args.cookies_from_browser:
        argv += ["--cookies-from-browser", args.cookies_from_browser]
    if args.cookies:
        argv += ["--cookies", args.cookies]
    argv.append(url)

    # Retries: (a) on Windows a console-less parent (pythonw / Task Scheduler) occasionally
    # makes the yt-dlp child die silently with 0xC000013A (STATUS_CONTROL_C_EXIT);
    # (b) rare runs exit 0 and print a path whose file cannot be found — run again once/twice.
    for attempt in range(3):
        proc = subprocess.run(argv, capture_output=True, text=True, encoding="utf-8", errors="replace",
                              creationflags=_NO_WINDOW)
        lines = [ln.strip() for ln in (proc.stdout or "").splitlines() if ln.strip()]
        silent_ctrl_c = proc.returncode in _CRASH_CODES and not (proc.stderr or "").strip()
        missing_after_success = proc.returncode == 0 and bool(lines) and _resolve_path(lines, outdir, url) is None
        if attempt < 2 and (silent_ctrl_c or missing_after_success):
            time.sleep(1.0)
            continue
        break
    if proc.returncode != 0 or not lines:
        err = (proc.stderr or proc.stdout or "").strip().splitlines()
        msg = err[-1] if err else f"yt-dlp exited with code {proc.returncode}"
        if "larger than max-filesize" in " ".join(err):
            return {"ok": False, "url": url, "error": f"video is larger than {args.max_mb} MB (try --max-height 480)"}, 4
        return {"ok": False, "url": url, "error": msg[:400]}, 3

    title = lines[1] if len(lines) > 1 else ""
    path = _resolve_path(lines, outdir, url)
    if path is None:
        return {"ok": False, "url": url,
                "error": f"yt-dlp reported success but the file is missing: {lines[0][:200]}"}, 3
    size_mb = round(path.stat().st_size / (1024 * 1024), 2)
    if args.max_mb > 0 and size_mb > args.max_mb:
        return {"ok": False, "url": url, "error": f"downloaded file is {size_mb} MB, over the {args.max_mb} MB limit",
                "path": str(path)}, 4
    return {"ok": True, "url": url, "path": str(path), "title": title, "size_mb": size_mb}, 0


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("urls", nargs="+", metavar="URL", help="video URL (or a message text containing one)")
    ap.add_argument("-o", "--outdir", default=".", help="output directory (default: current directory)")
    ap.add_argument("--max-height", type=int, default=720, help="highest resolution to pick (default 720)")
    ap.add_argument("--max-mb", type=int, default=45, help="abort over this size in MB, 0 = no limit (default 45)")
    ap.add_argument("--cookies-from-browser", metavar="BROWSER", help="pass through to yt-dlp (chrome, firefox, edge ...)")
    ap.add_argument("--cookies", metavar="FILE", help="Netscape cookies.txt for login-walled posts")
    ap.add_argument("--json", action="store_true", help="pretty-print the JSON result")
    args = ap.parse_args()

    # stdout may be cp1251 (pythonw/Task Scheduler child on a Russian Windows): video titles
    # with emoji/CJK broke print() with UnicodeEncodeError. JSON is UTF-8 for our callers anyway.
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError, OSError):
            pass

    ytdlp = find_ytdlp()
    if not ytdlp:
        print(json.dumps({"ok": False, "error": "yt-dlp not found: pip install yt-dlp or set YTDLP"}, ensure_ascii=False))
        return 2

    code = 0
    results = []
    for raw in args.urls:
        res, rc = run_one(ytdlp, first_url(raw), args)
        results.append(res)
        code = code or rc
        if not args.json:
            print(json.dumps(res, ensure_ascii=False))
    if args.json:
        print(json.dumps(results if len(results) > 1 else results[0], ensure_ascii=False, indent=1))
    return code


if __name__ == "__main__":
    sys.exit(main())
