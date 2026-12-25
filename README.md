# ReClip

A self-hosted, open-source video and audio downloader with a clean web UI. Paste links from YouTube, TikTok, Instagram, Twitter/X, and 1000+ other sites — download as MP4 or MP3.

![Python](https://img.shields.io/badge/python-3.8+-blue)
![License](https://img.shields.io/badge/license-MIT-green)

https://github.com/user-attachments/assets/419d3e50-c933-444b-8cab-a9724986ba05

![ReClip MP3 Mode](assets/preview-mp3.png)

## Features

- Download videos from 1000+ supported sites (via [yt-dlp](https://github.com/yt-dlp/yt-dlp))
- MP4 video or MP3 audio extraction
- Quality/resolution picker
- Bulk downloads — paste multiple URLs at once
- Automatic URL deduplication
- Clean, responsive UI — no frameworks, no build step
- Standalone CLI (`reclip`) — download MP4/MP3 directly from the terminal with no server needed
- Single Python file backend (~150 lines)

## Quick Start

```bash
brew install yt-dlp ffmpeg    # or apt install ffmpeg && pip install yt-dlp
git clone https://github.com/averygan/reclip.git
cd reclip
./reclip.sh
```

Open **http://localhost:8899**.

Or with Docker:

```bash
docker build -t reclip . && docker run -p 8899:8899 reclip
```

## CLI (No Server Required)

Use ReClip directly from the terminal without running a web server. Only `python3`, `yt-dlp`, and `ffmpeg` are needed (standard library only, no Flask required unless you run `reclip serve`).

### Install the `reclip` command

```bash
brew install yt-dlp ffmpeg    # or apt install ffmpeg && pip install yt-dlp
git clone https://github.com/madmax-dev-br/reclip.git
cd reclip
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

## Usage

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
