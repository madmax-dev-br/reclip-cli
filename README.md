# ReClip CLI

A standalone CLI (no server required) and lightweight self-hosted web UI for downloading video (MP4) and audio (MP3) from YouTube, TikTok, Instagram, Twitter/X, and 1000+ other sites — built on [yt-dlp](https://github.com/yt-dlp/yt-dlp) + [ffmpeg](https://ffmpeg.org/).

> Fork of [averygan/reclip](https://github.com/averygan/reclip) adding the zero-server `reclip` CLI.

![Python](https://img.shields.io/badge/python-3.8+-blue)
![License](https://img.shields.io/badge/license-MIT-green)

## CLI Quick Start (No Server Required)

Only `python3`, `yt-dlp`, and `ffmpeg` are needed — `reclip_cli.py` uses only the Python standard library (no Flask or background server required unless you run `reclip serve`).

```bash
brew install yt-dlp ffmpeg    # or apt install ffmpeg && pip install yt-dlp
git clone https://github.com/madmax-dev-br/reclip-cli.git
cd reclip-cli
chmod +x reclip_cli.py
mkdir -p ~/.local/bin
ln -sf "$(pwd)/reclip_cli.py" ~/.local/bin/reclip
```

### CLI Usage

```bash
# Download best MP4 to the current directory
reclip "https://www.youtube.com/watch?v=..."

# Extract audio as MP3
reclip -a "https://www.youtube.com/watch?v=..."

# Pick a specific resolution and output directory (or set RECLIP_OUTPUT_DIR)
reclip -q 1080p -o ~/Downloads "https://www.youtube.com/watch?v=..."

# Interactively choose from available resolutions
reclip --pick "https://www.youtube.com/watch?v=..."

# Inspect metadata and available resolutions without downloading
reclip info "https://www.youtube.com/watch?v=..."

# Batch downloads (multiple args, --file, or stdin) with optional parallelism
reclip URL1 URL2 -j 3
pbpaste | reclip -a -o ~/Music

# Expand playlists (pure /playlist?list= expands automatically; use --playlist for watch?v=...&list=...)
reclip --playlist "https://www.youtube.com/watch?v=...&list=..."

# Pass browser cookies for authenticated/restricted sites
reclip --cookies-from-browser chrome "https://..."

# Machine-readable JSON or quiet path-only output for scripts
reclip --json "https://..."
reclip -Q "https://..."

# Update yt-dlp on demand, or optionally launch the web UI
reclip update
reclip serve
```

## Features

- **Standalone CLI (`reclip`)** — download MP4/MP3 directly from the terminal with no server needed
- Download videos from 1000+ supported sites (via [yt-dlp](https://github.com/yt-dlp/yt-dlp))
- MP4 video or MP3 audio extraction
- Quality/resolution picker (flag `-q 1080p`, interactive `--pick`, or web UI)
- Bulk downloads — multiple URLs via args, `--file`, stdin, or web UI with automatic URL deduplication
- Optional clean, responsive web UI (`reclip serve` or `./reclip.sh`) — no frameworks, no build step

## Optional Web UI

https://github.com/user-attachments/assets/419d3e50-c933-444b-8cab-a9724986ba05

![ReClip MP3 Mode](assets/preview-mp3.png)

```bash
./reclip.sh      # or: reclip serve
```

Open **http://localhost:8899**.

Or with Docker:

```bash
docker build -t reclip . && docker run -p 8899:8899 reclip
```

### Web UI Usage

1. Paste one or more video URLs into the input box
2. Choose **MP4** (video) or **MP3** (audio)
3. Click **Fetch** to load video info and thumbnails
4. Select quality/resolution if available
5. Click **Download** on individual videos, or **Download All**

## Supported Sites

Anything [yt-dlp supports](https://github.com/yt-dlp/yt-dlp/blob/master/supportedsites.md), including:

YouTube, TikTok, Instagram, Twitter/X, Reddit, Facebook, Vimeo, Twitch, Dailymotion, SoundCloud, Loom, Streamable, Pinterest, Tumblr, Threads, LinkedIn, and many more.

## Stack

- **Backend:** Python + Flask (~150 lines)
- **CLI:** Pure Python standard library (`reclip_cli.py`, zero extra Python dependencies)
- **Frontend:** Vanilla HTML/CSS/JS (single file, no build step)
- **Download engine:** [yt-dlp](https://github.com/yt-dlp/yt-dlp) + [ffmpeg](https://ffmpeg.org/)
- **Dependencies:** 2 (Flask, yt-dlp)

## Disclaimer

This tool is intended for personal use only. Please respect copyright laws and the terms of service of the platforms you download from. The developers are not responsible for any misuse of this tool.

## License

[MIT](LICENSE)
