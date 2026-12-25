#!/usr/bin/env python3
"""ReClip CLI — standalone media downloader built on yt-dlp + ffmpeg (no server required)."""

from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import threading
from typing import Any
from urllib.parse import parse_qs, urlparse

VERSION = "1.0.0"
APP_DIR = Path(__file__).resolve().parent
VENV_DIR = APP_DIR / "venv"
VENV_BIN = VENV_DIR / "bin"

INVALID_FILENAME_CHARS = set(r'\/:*?"<>|')
PROGRESS_RE = re.compile(r"^\[download\]\s+(.+)$")


class Colors:
    def __init__(self, enabled: bool) -> None:
        self.enabled = enabled

    def _wrap(self, code: str, text: str) -> str:
        if not self.enabled:
            return text
        return f"\033[{code}m{text}\033[0m"

    def accent(self, text: str) -> str:
        return self._wrap("38;5;202", text)

    def bold(self, text: str) -> str:
        return self._wrap("1", text)

    def dim(self, text: str) -> str:
        return self._wrap("2", text)

    def green(self, text: str) -> str:
        return self._wrap("32", text)

    def yellow(self, text: str) -> str:
        return self._wrap("33", text)

    def red(self, text: str) -> str:
        return self._wrap("31", text)


def make_colors(force_no_color: bool = False) -> Colors:
    enabled = (
        not force_no_color
        and sys.stderr.isatty()
        and os.environ.get("NO_COLOR") is None
        and os.environ.get("TERM") != "dumb"
    )
    return Colors(enabled)


def find_ytdlp() -> str | None:
    venv_ytdlp = VENV_BIN / "yt-dlp"
    if venv_ytdlp.is_file() and os.access(venv_ytdlp, os.X_OK):
        return str(venv_ytdlp)
    return shutil.which("yt-dlp")


def find_ffmpeg() -> str | None:
    return shutil.which("ffmpeg")


def require_binaries(need_ffmpeg: bool = True) -> tuple[str, str | None]:
    ytdlp = find_ytdlp()
    ffmpeg = find_ffmpeg()
    missing = []
    if not ytdlp:
        missing.append("yt-dlp")
    if need_ffmpeg and not ffmpeg:
        missing.append("ffmpeg")
    if missing:
        tools = " ".join(missing)
        raise RuntimeError(
            f"Missing required tool(s): {tools}. Install with: brew install {tools}"
        )
    assert ytdlp is not None
    return ytdlp, ffmpeg


def parse_ytdlp_json(stdout: str) -> dict[str, Any]:
    """Parse the first JSON object from yt-dlp -j output."""
    for line in stdout.splitlines():
        line = line.strip()
        if not line:
            continue
        return json.loads(line)
    raise ValueError("yt-dlp returned no data")


def is_valid_http_url(url: str) -> bool:
    if not url or url.startswith("-"):
        return False
    parsed = urlparse(url)
    return parsed.scheme in ("http", "https") and bool(parsed.netloc)


def extract_urls(raw_items: list[str]) -> tuple[list[str], list[str]]:
    """Split whitespace/comma-separated inputs, deduplicate preserving order, and validate URLs."""
    seen: set[str] = set()
    valid: list[str] = []
    invalid: list[str] = []
    for raw in raw_items:
        for token in re.split(r"[\s,]+", raw.strip()):
            token = token.strip()
            if not token or token.startswith("#"):
                continue
            if token in seen:
                continue
            seen.add(token)
            if is_valid_http_url(token):
                valid.append(token)
            else:
                invalid.append(token)
    return valid, invalid


def read_urls_from_file(path: Path) -> list[str]:
    lines: list[str] = []
    for line in path.read_text(encoding="utf-8").splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        lines.append(stripped)
    return lines


def is_pure_playlist_url(url: str) -> bool:
    """Return True for dedicated playlist URLs (e.g. /playlist?list=...), not watch?v=...&list=..."""
    parsed = urlparse(url)
    qs = parse_qs(parsed.query)
    if "list" not in qs:
        return False
    if "v" in qs:
        return False
    return True


def has_playlist_param(url: str) -> bool:
    parsed = urlparse(url)
    qs = parse_qs(parsed.query)
    return "list" in qs


def format_duration(seconds: float | int | None) -> str:
    if not seconds:
        return ""
    total = int(seconds)
    h, rem = divmod(total, 3600)
    m, s = divmod(rem, 60)
    if h:
        return f"{h}:{m:02d}:{s:02d}"
    return f"{m}:{s:02d}"


def format_size(num_bytes: int) -> str:
    size = float(num_bytes)
    for unit in ("B", "KB", "MB", "GB"):
        if size < 1024 or unit == "GB":
            return f"{size:.1f} {unit}" if unit != "B" else f"{int(size)} B"
        size /= 1024
    return f"{size:.1f} GB"


def sanitize_filename(title: str, max_len: int = 100) -> str:
    cleaned = "".join(
        c for c in title if c not in INVALID_FILENAME_CHARS and ord(c) >= 32
    )
    cleaned = re.sub(r"\s+", " ", cleaned).strip().strip(".")
    if len(cleaned) > max_len:
        cleaned = cleaned[:max_len].strip().rstrip(".")
    if cleaned in ("", ".", ".."):
        return ""
    return cleaned


def friendly_error(err: str) -> str:
    if not err:
        return "Unknown error"
    mappings = [
        ("Unsupported URL", "This URL is not supported"),
        ("Video unavailable", "Video is unavailable or private"),
        ("Private video", "This video is private"),
        ("HTTP Error 403", "Access denied by the platform (try --cookies-from-browser)"),
        ("HTTP Error 404", "Video not found"),
        ("Sign in to confirm", "Sign-in required (try --cookies-from-browser)"),
        ("copyright", "Video blocked due to copyright"),
        ("geo", "Video not available in your region"),
        ("timed out", "Request timed out — try again"),
        ("Timed out", "Request timed out — try again"),
        ("network", "Network error — check your connection"),
        ("Network", "Network error — check your connection"),
    ]
    for needle, msg in mappings:
        if needle in err:
            return msg
    return err if len(err) <= 140 else err[:137] + "..."


def build_quality_options(info: dict[str, Any]) -> list[dict[str, Any]]:
    """Keep best bitrate format per video height, sorted descending (same logic as ReClip)."""
    best_by_height: dict[int, dict[str, Any]] = {}
    for fmt in info.get("formats") or []:
        height = fmt.get("height")
        if height and fmt.get("vcodec", "none") != "none":
            tbr = fmt.get("tbr") or 0
            if height not in best_by_height or tbr > (best_by_height[height].get("tbr") or 0):
                best_by_height[int(height)] = fmt

    options = [
        {"id": fmt["format_id"], "label": f"{height}p", "height": height}
        for height, fmt in best_by_height.items()
    ]
    options.sort(key=lambda item: item["height"], reverse=True)
    return options


def select_format_id(
    formats: list[dict[str, Any]], quality: str | None
) -> tuple[str | None, str | None]:
    """Resolve requested quality ('best', 'worst', '1080p', '720', format_id) to (format_id, note)."""
    if not quality or quality.lower() == "best":
        return None, None
    if not formats:
        return None, None

    q = quality.strip().lower()
    if q == "worst":
        chosen = formats[-1]
        return chosen["id"], chosen["label"]

    # Match explicit format_id if provided
    for fmt in formats:
        if str(fmt["id"]).lower() == q:
            return fmt["id"], fmt["label"]

    # Parse numeric height like "1080p" or "1080"
    m = re.fullmatch(r"(\d+)p?", q)
    if m:
        target_height = int(m.group(1))
        for fmt in formats:
            if fmt["height"] == target_height:
                return fmt["id"], fmt["label"]
        # Pick highest available <= target_height, or lowest available if all are larger
        le_candidates = [fmt for fmt in formats if fmt["height"] <= target_height]
        chosen = le_candidates[0] if le_candidates else formats[-1]
        return chosen["id"], f"{chosen['label']} (closest to {target_height}p)"

    raise ValueError(
        f"Invalid quality '{quality}'. Use e.g. best, worst, 2160p, 1080p, 720p, 480p, or pick."
    )


def unique_destination(output_dir: Path, stem: str, ext: str, overwrite: bool) -> Path:
    candidate = output_dir / f"{stem}{ext}"
    if overwrite or not candidate.exists():
        return candidate
    idx = 2
    while True:
        candidate = output_dir / f"{stem} ({idx}){ext}"
        if not candidate.exists():
            return candidate
        idx += 1


def common_ytdlp_flags(cookies_from_browser: str | None) -> list[str]:
    flags: list[str] = []
    if cookies_from_browser:
        flags += ["--cookies-from-browser", cookies_from_browser]
    return flags


def fetch_video_info(
    url: str,
    ytdlp: str,
    cookies_from_browser: str | None = None,
    timeout: int = 60,
) -> dict[str, Any]:
    cmd = [
        ytdlp,
        "--no-playlist",
        "-j",
        *common_ytdlp_flags(cookies_from_browser),
        "--",
        url,
    ]
    result = subprocess.run(
        cmd,
        capture_output=True,
        text=True,
        timeout=timeout if timeout > 0 else None,
    )
    if result.returncode != 0:
        err_lines = [line for line in result.stderr.strip().splitlines() if line.strip()]
        raise RuntimeError(err_lines[-1] if err_lines else "Failed to fetch video info")

    info = parse_ytdlp_json(result.stdout)
    return {
        "url": url,
        "id": info.get("id", ""),
        "title": info.get("title", ""),
        "uploader": info.get("uploader", "") or info.get("channel", ""),
        "duration": info.get("duration"),
        "thumbnail": info.get("thumbnail", ""),
        "formats": build_quality_options(info),
    }


def expand_playlist(
    url: str,
    ytdlp: str,
    cookies_from_browser: str | None = None,
    timeout: int = 60,
) -> list[str]:
    cmd = [
        ytdlp,
        "--flat-playlist",
        "-J",
        *common_ytdlp_flags(cookies_from_browser),
        "--",
        url,
    ]
    result = subprocess.run(
        cmd,
        capture_output=True,
        text=True,
        timeout=timeout if timeout > 0 else None,
    )
    if result.returncode != 0:
        err_lines = [line for line in result.stderr.strip().splitlines() if line.strip()]
        raise RuntimeError(err_lines[-1] if err_lines else "Failed to fetch playlist info")

    info = json.loads(result.stdout)
    entries = info.get("entries") or []
    urls: list[str] = []
    for entry in entries:
        if not isinstance(entry, dict):
            continue
        entry_url = entry.get("url") or entry.get("webpage_url")
        if entry_url and is_valid_http_url(entry_url):
            urls.append(entry_url)
        elif entry.get("id") and "youtube" in urlparse(url).netloc.lower():
            urls.append(f"https://www.youtube.com/watch?v={entry['id']}")
    return urls


def prompt_quality_pick(info: dict[str, Any], colors: Colors) -> tuple[str | None, str | None]:
    formats = info.get("formats") or []
    if not formats:
        return None, None
    if not sys.stdin.isatty():
        return formats[0]["id"], formats[0]["label"]

    print(
        f"  {colors.bold('Choose quality')} for {info.get('title') or info['url']}:",
        file=sys.stderr,
    )
    for idx, fmt in enumerate(formats, start=1):
        default_tag = f" {colors.dim('(default)')}" if idx == 1 else ""
        print(f"    [{idx}] {fmt['label']}{default_tag}", file=sys.stderr)

    while True:
        try:
            raw = input("  Quality number [1]: ").strip()
        except EOFError:
            return formats[0]["id"], formats[0]["label"]
        if not raw:
            return formats[0]["id"], formats[0]["label"]
        if raw.isdigit():
            choice = int(raw)
            if 1 <= choice <= len(formats):
                chosen = formats[choice - 1]
                return chosen["id"], chosen["label"]
        print(f"  {colors.yellow('Enter a number between 1 and ' + str(len(formats)))}", file=sys.stderr)


def download_one(
    url: str,
    *,
    ytdlp: str,
    output_dir: Path,
    audio_only: bool = False,
    quality: str | None = None,
    pick_interactive: bool = False,
    custom_name: str | None = None,
    overwrite: bool = False,
    cookies_from_browser: str | None = None,
    timeout: int = 600,
    show_progress: bool = True,
    verbose: bool = False,
    colors: Colors,
) -> dict[str, Any]:
    """Download a single URL to output_dir and return metadata about the saved file."""
    info: dict[str, Any] | None = None
    format_id: str | None = None
    quality_note: str | None = None

    need_info = bool(
        (not audio_only and (pick_interactive or (quality and quality.lower() != "best")))
        or not custom_name
    )

    if need_info:
        if show_progress:
            print(f"{colors.dim('…')} Fetching info: {colors.dim(url)}", file=sys.stderr)
        info = fetch_video_info(
            url,
            ytdlp=ytdlp,
            cookies_from_browser=cookies_from_browser,
            timeout=min(timeout, 60) if timeout > 0 else 60,
        )
        if not audio_only:
            if pick_interactive:
                format_id, quality_note = prompt_quality_pick(info, colors)
            elif quality and quality.lower() != "best":
                format_id, quality_note = select_format_id(info["formats"], quality)

    title = (info or {}).get("title", "")
    uploader = (info or {}).get("uploader", "")
    duration = (info or {}).get("duration")

    if show_progress and info:
        meta_parts = [p for p in (uploader, format_duration(duration), quality_note) if p]
        meta_str = f" {colors.dim('· ' + ' · '.join(meta_parts))}" if meta_parts else ""
        mode_tag = colors.accent("MP3") if audio_only else colors.accent("MP4")
        print(
            f"  {mode_tag} {colors.bold(title or url)}{meta_str}",
            file=sys.stderr,
        )

    output_dir.mkdir(parents=True, exist_ok=True)

    with tempfile.TemporaryDirectory(prefix=".reclip-tmp-", dir=str(output_dir)) as tmp_dir:
        tmp_path = Path(tmp_dir)
        out_template = str(tmp_path / "media.%(ext)s")

        cmd = [ytdlp, "--no-playlist", "--newline", "-o", out_template]
        if audio_only:
            cmd += ["-x", "--audio-format", "mp3"]
        elif format_id:
            cmd += ["-f", f"{format_id}+bestaudio/best", "--merge-output-format", "mp4"]
        else:
            cmd += ["-f", "bestvideo+bestaudio/best", "--merge-output-format", "mp4"]

        cmd += common_ytdlp_flags(cookies_from_browser)
        cmd += ["--", url]

        stderr_lines: list[str] = []
        timed_out = threading.Event()
        proc = subprocess.Popen(
            cmd,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            bufsize=1,
        )

        def _drain_stderr() -> None:
            assert proc.stderr is not None
            for err_line in proc.stderr:
                stripped_err = err_line.strip()
                if stripped_err:
                    stderr_lines.append(stripped_err)
                    if verbose and show_progress:
                        print(f"    {colors.dim(stripped_err)}", file=sys.stderr)

        def _on_timeout() -> None:
            timed_out.set()
            try:
                proc.kill()
            except OSError:
                pass

        stderr_thread = threading.Thread(target=_drain_stderr, daemon=True)
        stderr_thread.start()
        timer = threading.Timer(timeout, _on_timeout) if timeout > 0 else None
        if timer:
            timer.daemon = True
            timer.start()

        is_tty_progress = show_progress and sys.stderr.isatty()
        try:
            assert proc.stdout is not None
            for line in proc.stdout:
                stripped = line.strip()
                if not stripped:
                    continue
                if verbose and show_progress:
                    print(f"    {colors.dim(stripped)}", file=sys.stderr)
                elif is_tty_progress:
                    m = PROGRESS_RE.match(stripped)
                    if m:
                        status_text = m.group(1)
                        if not status_text.startswith("Destination:"):
                            print(
                                f"\r\033[K    {colors.accent('↓')} {status_text[:72]}",
                                end="",
                                file=sys.stderr,
                                flush=True,
                            )
            proc.wait()
            stderr_thread.join(timeout=5)
        except KeyboardInterrupt:
            proc.terminate()
            try:
                proc.wait(timeout=3)
            except subprocess.TimeoutExpired:
                proc.kill()
            stderr_thread.join(timeout=2)
            if is_tty_progress:
                print("\r\033[K", end="", file=sys.stderr)
            raise
        finally:
            if timer:
                timer.cancel()

        if is_tty_progress:
            print("\r\033[K", end="", file=sys.stderr)

        if timed_out.is_set():
            raise RuntimeError(f"Download timed out ({timeout}s limit)")

        if proc.returncode != 0:
            raw_err = stderr_lines[-1] if stderr_lines else f"yt-dlp exited with code {proc.returncode}"
            raise RuntimeError(raw_err if verbose else friendly_error(raw_err))

        files = sorted(tmp_path.glob("media.*"))
        if not files:
            raise RuntimeError("Download completed but no output file was produced")

        preferred_ext = ".mp3" if audio_only else ".mp4"
        preferred = [f for f in files if f.suffix.lower() == preferred_ext]
        chosen = preferred[0] if preferred else files[0]
        ext = chosen.suffix

        if custom_name:
            raw_stem = Path(custom_name).stem if custom_name.lower().endswith(ext.lower()) else custom_name
            stem = sanitize_filename(raw_stem) or "reclip_download"
        else:
            stem = sanitize_filename(title) or (info or {}).get("id") or "reclip_download"

        dest = unique_destination(output_dir, stem, ext, overwrite=overwrite)
        shutil.move(str(chosen), str(dest))
        size_bytes = dest.stat().st_size

        return {
            "status": "ok",
            "url": url,
            "title": title,
            "uploader": uploader,
            "duration": duration,
            "format": "mp3" if audio_only else "mp4",
            "quality": quality_note or ("audio" if audio_only else "best"),
            "file": str(dest.resolve()),
            "filename": dest.name,
            "size_bytes": size_bytes,
        }


def resolve_input_urls(args: argparse.Namespace) -> tuple[list[str], list[str]]:
    raw_inputs: list[str] = list(getattr(args, "urls", []) or [])
    file_path: str | None = getattr(args, "file", None)
    if file_path:
        p = Path(file_path).expanduser()
        if not p.is_file():
            raise RuntimeError(f"URL file not found: {p}")
        raw_inputs.extend(read_urls_from_file(p))
    if not raw_inputs and not sys.stdin.isatty():
        stdin_text = sys.stdin.read()
        if stdin_text.strip():
            raw_inputs.append(stdin_text)
    return extract_urls(raw_inputs)


def expand_urls_if_needed(
    urls: list[str],
    *,
    ytdlp: str,
    playlist_mode: str,
    cookies_from_browser: str | None,
    quiet: bool,
    json_mode: bool,
    colors: Colors,
) -> list[str]:
    """Expand playlists according to mode: 'auto', 'always', or 'never'."""
    expanded: list[str] = []
    seen: set[str] = set()
    for url in urls:
        should_expand = False
        if playlist_mode == "always" and has_playlist_param(url):
            should_expand = True
        elif playlist_mode == "auto":
            if is_pure_playlist_url(url):
                should_expand = True
            elif has_playlist_param(url) and not quiet and not json_mode:
                print(
                    f"  {colors.dim('Note: URL contains a playlist (list=...). Downloading single video; pass --playlist for all items.')}",
                    file=sys.stderr,
                )

        if should_expand:
            if not quiet and not json_mode:
                print(f"{colors.dim('…')} Expanding playlist: {colors.dim(url)}", file=sys.stderr)
            items = expand_playlist(url, ytdlp=ytdlp, cookies_from_browser=cookies_from_browser)
            for item in items:
                if item not in seen:
                    seen.add(item)
                    expanded.append(item)
        else:
            if url not in seen:
                seen.add(url)
                expanded.append(url)
    return expanded


def cmd_info(args: argparse.Namespace, colors: Colors) -> int:
    ytdlp, _ = require_binaries(need_ffmpeg=False)
    urls, invalid = resolve_input_urls(args)
    if invalid and not args.json:
        for bad in invalid:
            print(f"{colors.yellow('Skipped invalid URL:')} {bad}", file=sys.stderr)
    if not urls:
        print("Error: no valid URLs provided. Run `reclip --help` for usage.", file=sys.stderr)
        return 2

    playlist_mode = "never" if args.no_playlist else ("always" if args.playlist else "auto")
    urls = expand_urls_if_needed(
        urls,
        ytdlp=ytdlp,
        playlist_mode=playlist_mode,
        cookies_from_browser=args.cookies_from_browser,
        quiet=args.quiet,
        json_mode=args.json,
        colors=colors,
    )

    results: list[dict[str, Any]] = []
    had_error = False
    for url in urls:
        try:
            info = fetch_video_info(
                url,
                ytdlp=ytdlp,
                cookies_from_browser=args.cookies_from_browser,
                timeout=args.timeout,
            )
            results.append(info)
            if not args.json:
                print(f"{colors.bold(info['title'] or 'Untitled')}")
                meta = [p for p in (info["uploader"], format_duration(info["duration"])) if p]
                if meta:
                    print(f"  {colors.dim(' · '.join(meta))}")
                quals = ", ".join(f["label"] for f in info["formats"]) or "default"
                print(f"  Qualities: {colors.accent(quals)}")
                print(f"  URL:       {colors.dim(url)}")
                if len(urls) > 1:
                    print()
        except Exception as exc:
            had_error = True
            err_msg = str(exc) if args.verbose else friendly_error(str(exc))
            results.append({"url": url, "error": err_msg})
            if not args.json:
                print(f"{colors.red('✗')} {url}: {err_msg}", file=sys.stderr)

    if args.json:
        print(json.dumps(results[0] if len(results) == 1 else results, ensure_ascii=False, indent=2))
    return 1 if had_error else 0


def cmd_download(args: argparse.Namespace, colors: Colors) -> int:
    if args.info:
        return cmd_info(args, colors)

    ytdlp, _ = require_binaries(need_ffmpeg=True)
    urls, invalid = resolve_input_urls(args)
    if invalid and not args.json and not args.quiet:
        for bad in invalid:
            print(f"{colors.yellow('Skipped invalid URL:')} {bad}", file=sys.stderr)
    if not urls:
        print("Error: no valid URLs provided. Run `reclip --help` for usage.", file=sys.stderr)
        return 2

    playlist_mode = "never" if args.no_playlist else ("always" if args.playlist else "auto")
    urls = expand_urls_if_needed(
        urls,
        ytdlp=ytdlp,
        playlist_mode=playlist_mode,
        cookies_from_browser=args.cookies_from_browser,
        quiet=args.quiet,
        json_mode=args.json,
        colors=colors,
    )

    if not urls:
        print("Error: playlist returned no downloadable URLs.", file=sys.stderr)
        return 1

    if args.name and len(urls) > 1:
        print("Error: --name can only be used with a single URL.", file=sys.stderr)
        return 2

    output_dir = Path(
        args.output or os.environ.get("RECLIP_OUTPUT_DIR") or "."
    ).expanduser().resolve()
    audio_only = bool(args.audio or (args.format and args.format.lower() == "mp3"))
    pick_interactive = bool(args.pick or (args.quality and args.quality.lower() == "pick"))
    quality = None if pick_interactive else args.quality

    jobs = max(1, int(args.jobs or 1))
    if pick_interactive or len(urls) == 1:
        jobs = 1

    show_progress = not args.quiet and not args.json and jobs == 1
    results: list[dict[str, Any]] = []
    had_error = False

    def _run_one(target_url: str) -> dict[str, Any]:
        return download_one(
            target_url,
            ytdlp=ytdlp,
            output_dir=output_dir,
            audio_only=audio_only,
            quality=quality,
            pick_interactive=pick_interactive,
            custom_name=args.name,
            overwrite=args.overwrite,
            cookies_from_browser=args.cookies_from_browser,
            timeout=args.timeout,
            show_progress=show_progress,
            verbose=args.verbose,
            colors=colors,
        )

    if jobs == 1:
        for idx, url in enumerate(urls, start=1):
            if len(urls) > 1 and not args.quiet and not args.json:
                print(f"{colors.dim(f'[{idx}/{len(urls)}]')}", file=sys.stderr)
            try:
                res = _run_one(url)
                results.append(res)
                if args.quiet and not args.json:
                    print(res["file"])
                elif not args.json:
                    size_str = format_size(res["size_bytes"])
                    print(
                        f"  {colors.green('✓')} {res['file']} {colors.dim(f'({size_str})')}"
                    )
            except Exception as exc:
                had_error = True
                err_msg = str(exc) if args.verbose else friendly_error(str(exc))
                results.append({"status": "error", "url": url, "error": err_msg})
                if not args.json:
                    print(f"  {colors.red('✗')} {url}: {err_msg}", file=sys.stderr)
    else:
        if not args.quiet and not args.json:
            print(
                f"{colors.accent('ReClip')} downloading {len(urls)} items with {jobs} parallel jobs…",
                file=sys.stderr,
            )
        ordered_results: dict[int, dict[str, Any]] = {}
        with ThreadPoolExecutor(max_workers=jobs) as pool:
            future_map = {pool.submit(_run_one, url): (idx, url) for idx, url in enumerate(urls)}
            for fut in as_completed(future_map):
                idx, url = future_map[fut]
                try:
                    res = fut.result()
                    ordered_results[idx] = res
                    if args.quiet and not args.json:
                        print(res["file"])
                    elif not args.json:
                        size_str = format_size(res["size_bytes"])
                        print(
                            f"  {colors.green('✓')} {res['file']} {colors.dim(f'({size_str})')}"
                        )
                except Exception as exc:
                    had_error = True
                    err_msg = str(exc) if args.verbose else friendly_error(str(exc))
                    ordered_results[idx] = {"status": "error", "url": url, "error": err_msg}
                    if not args.json:
                        print(f"  {colors.red('✗')} {url}: {err_msg}", file=sys.stderr)
        results = [ordered_results[i] for i in range(len(urls))]

    if args.json:
        print(json.dumps(results[0] if len(results) == 1 else results, ensure_ascii=False, indent=2))
    elif len(urls) > 1 and not args.quiet:
        ok_count = sum(1 for r in results if r.get("status") == "ok")
        err_count = len(results) - ok_count
        summary = f"Done: {ok_count}/{len(results)} downloaded"
        if err_count:
            summary += f", {err_count} failed"
        print(colors.dim(summary), file=sys.stderr)

    return 1 if had_error else 0


def cmd_update(args: argparse.Namespace, colors: Colors) -> int:
    pip_bin = VENV_BIN / "pip"
    if pip_bin.is_file():
        if not args.quiet:
            print(f"{colors.dim('…')} Updating yt-dlp in {VENV_DIR}…", file=sys.stderr)
        res = subprocess.run([str(pip_bin), "install", "-U", "yt-dlp"])
    else:
        ytdlp = find_ytdlp()
        if not ytdlp:
            print(
                f"{colors.red('✗')} yt-dlp not found. Install with: brew install yt-dlp",
                file=sys.stderr,
            )
            return 1
        if not args.quiet:
            print(f"{colors.dim('…')} Updating yt-dlp ({ytdlp})…", file=sys.stderr)
        res = subprocess.run([ytdlp, "-U"])

    if res.returncode == 0 and not args.quiet:
        ytdlp = find_ytdlp()
        ver = ""
        if ytdlp:
            v = subprocess.run([ytdlp, "--version"], capture_output=True, text=True)
            ver = f" ({v.stdout.strip()})" if v.returncode == 0 else ""
        print(f"{colors.green('✓')} yt-dlp updated{ver}")
    return res.returncode


def cmd_serve(args: argparse.Namespace, colors: Colors) -> int:
    env = os.environ.copy()
    env["PORT"] = str(args.port)
    env["HOST"] = args.host
    if VENV_BIN.is_dir():
        env["PATH"] = f"{VENV_BIN}{os.pathsep}{env.get('PATH', '')}"
    py_bin = str(VENV_BIN / "python3") if (VENV_BIN / "python3").is_file() else sys.executable
    print(f"Starting ReClip web UI at http://{args.host}:{args.port} (Ctrl+C to stop)")
    return subprocess.call([py_bin, str(APP_DIR / "app.py")], env=env)


def add_common_media_flags(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "-F", "--file",
        metavar="PATH",
        help="Read URLs from a text file (one per line, # comments ignored)",
    )
    parser.add_argument(
        "--playlist",
        action="store_true",
        help="Expand playlist URLs even when a single video (v=...) is present",
    )
    parser.add_argument(
        "--no-playlist",
        action="store_true",
        help="Never expand playlists",
    )
    parser.add_argument(
        "--cookies-from-browser",
        metavar="BROWSER",
        help="Load cookies from browser (e.g. chrome, safari, firefox, brave)",
    )
    parser.add_argument(
        "--timeout",
        type=int,
        default=600,
        help="Per-item timeout in seconds (0 = unlimited, default: 600)",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        help="Emit machine-readable JSON to stdout",
    )
    parser.add_argument(
        "-Q", "--quiet",
        action="store_true",
        help="Minimal output (only print saved file paths)",
    )
    parser.add_argument(
        "-v", "--verbose",
        action="store_true",
        help="Show raw yt-dlp output and full error messages",
    )
    parser.add_argument(
        "--no-color",
        action="store_true",
        help="Disable ANSI colors",
    )


def build_download_parser(prog: str = "reclip") -> argparse.ArgumentParser:
    epilog = """Examples:
  reclip https://youtu.be/dQw4w9WgXcQ                 Download best MP4 to current directory
  reclip -a https://youtu.be/dQw4w9WgXcQ              Extract audio as MP3
  reclip -q 1080p -o ~/Downloads https://youtu.be/... Download 1080p MP4 into ~/Downloads
  reclip --pick https://youtu.be/...                  Interactively choose video resolution
  reclip info https://youtu.be/...                    Inspect title, duration and resolutions
  reclip URL1 URL2 -j 3                               Download multiple URLs in parallel
  pbpaste | reclip -a -o ~/Music                      Download URLs from clipboard as MP3
  reclip update                                       Update yt-dlp to latest version
  reclip serve                                        Launch the optional local web UI"""

    parser = argparse.ArgumentParser(
        prog=prog,
        description="ReClip CLI — fast standalone video/audio downloader (yt-dlp + ffmpeg, no server needed).",
        epilog=epilog,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument("--version", action="version", version=f"reclip {VERSION}")
    parser.add_argument("urls", nargs="*", help="One or more video/playlist URLs (or pipe via stdin)")
    parser.add_argument(
        "-a", "--mp3", "--audio",
        dest="audio",
        action="store_true",
        help="Extract audio as MP3",
    )
    parser.add_argument(
        "-f", "--format",
        choices=["mp4", "mp3"],
        default=None,
        help="Output format: mp4 (default) or mp3",
    )
    parser.add_argument(
        "-q", "--quality",
        metavar="QUAL",
        help="Video quality: best (default), worst, 2160p, 1080p, 720p, 480p, or 'pick'",
    )
    parser.add_argument(
        "--pick",
        action="store_true",
        help="Fetch available resolutions and choose interactively",
    )
    parser.add_argument(
        "-o", "--output",
        metavar="DIR",
        help="Output directory (default: current directory, or $RECLIP_OUTPUT_DIR)",
    )
    parser.add_argument(
        "-n", "--name",
        metavar="NAME",
        help="Custom output filename for single-URL downloads",
    )
    parser.add_argument(
        "-y", "--overwrite",
        action="store_true",
        help="Overwrite existing files instead of adding (2), (3) suffix",
    )
    parser.add_argument(
        "-j", "--jobs",
        type=int,
        default=1,
        help="Number of parallel downloads for multiple URLs (default: 1)",
    )
    parser.add_argument(
        "-i", "--info",
        action="store_true",
        help="Only fetch and show media info without downloading",
    )
    add_common_media_flags(parser)
    return parser


def build_info_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="reclip info",
        description="Fetch video metadata and available resolutions without downloading.",
    )
    parser.add_argument("urls", nargs="*", help="One or more video/playlist URLs (or pipe via stdin)")
    add_common_media_flags(parser)
    return parser


def build_update_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="reclip update",
        description="Update yt-dlp inside ReClip's virtual environment.",
    )
    parser.add_argument("-Q", "--quiet", action="store_true", help="Suppress progress output")
    parser.add_argument("--no-color", action="store_true", help="Disable ANSI colors")
    return parser


def build_serve_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="reclip serve",
        description="Optionally start the ReClip web server UI.",
    )
    parser.add_argument("--host", default="127.0.0.1", help="Bind host (default: 127.0.0.1)")
    parser.add_argument("-p", "--port", type=int, default=8899, help="Bind port (default: 8899)")
    parser.add_argument("--no-color", action="store_true", help="Disable ANSI colors")
    return parser


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)

    try:
        if argv and argv[0] == "info":
            args = build_info_parser().parse_args(argv[1:])
            return cmd_info(args, make_colors(args.no_color))
        if argv and argv[0] == "download":
            args = build_download_parser("reclip download").parse_args(argv[1:])
            return cmd_download(args, make_colors(args.no_color))
        if argv and argv[0] == "update":
            args = build_update_parser().parse_args(argv[1:])
            return cmd_update(args, make_colors(args.no_color))
        if argv and argv[0] == "serve":
            args = build_serve_parser().parse_args(argv[1:])
            return cmd_serve(args, make_colors(args.no_color))

        args = build_download_parser("reclip").parse_args(argv)
        return cmd_download(args, make_colors(args.no_color))
    except KeyboardInterrupt:
        print("\nCancelled.", file=sys.stderr)
        return 130
    except Exception as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
