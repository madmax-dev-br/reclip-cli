"""Unit tests for reclip_cli.py."""

from __future__ import annotations

import json
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest import mock

import reclip_cli as cli


class TestReclipHelpers(unittest.TestCase):
    def test_extract_urls_dedup_and_validation(self) -> None:
        valid, invalid = cli.extract_urls(
            [
                "https://youtu.be/abc, https://youtu.be/def",
                "https://youtu.be/abc",
                "--exec=evil",
                "file:///etc/passwd",
                "http://example.com/v1\n#comment\nnot-a-url",
            ]
        )
        self.assertEqual(
            valid,
            [
                "https://youtu.be/abc",
                "https://youtu.be/def",
                "http://example.com/v1",
            ],
        )
        self.assertEqual(invalid, ["--exec=evil", "file:///etc/passwd", "not-a-url"])

    def test_playlist_detection(self) -> None:
        self.assertTrue(cli.is_pure_playlist_url("https://www.youtube.com/playlist?list=PL123"))
        self.assertFalse(cli.is_pure_playlist_url("https://www.youtube.com/watch?v=abc&list=PL123"))
        self.assertTrue(cli.has_playlist_param("https://www.youtube.com/watch?v=abc&list=PL123"))
        self.assertFalse(cli.has_playlist_param("https://www.youtube.com/watch?v=abc"))

    def test_sanitize_filename(self) -> None:
        self.assertEqual(cli.sanitize_filename('My: Cool/Video? *"Test"*'), "My CoolVideo Test")
        self.assertEqual(cli.sanitize_filename("   ...   "), "")
        self.assertEqual(len(cli.sanitize_filename("a" * 150)), 100)

    def test_build_and_select_quality(self) -> None:
        info = {
            "formats": [
                {"format_id": "137", "height": 1080, "vcodec": "avc1", "tbr": 2000},
                {"format_id": "248", "height": 1080, "vcodec": "vp9", "tbr": 3500},
                {"format_id": "136", "height": 720, "vcodec": "avc1", "tbr": 1200},
                {"format_id": "140", "height": None, "vcodec": "none", "tbr": 128},
            ]
        }
        opts = cli.build_quality_options(info)
        self.assertEqual(opts, [
            {"id": "248", "label": "1080p", "height": 1080},
            {"id": "136", "label": "720p", "height": 720},
        ])
        self.assertEqual(cli.select_format_id(opts, "1080p"), ("248", "1080p"))
        self.assertEqual(cli.select_format_id(opts, "720"), ("136", "720p"))
        self.assertEqual(cli.select_format_id(opts, "900p"), ("136", "720p (closest to 900p)"))
        self.assertEqual(cli.select_format_id(opts, "worst"), ("136", "720p"))
        self.assertEqual(cli.select_format_id(opts, "best"), (None, None))
        with self.assertRaises(ValueError):
            cli.select_format_id(opts, "potato")

    def test_unique_destination(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            out = Path(td)
            p1 = cli.unique_destination(out, "clip", ".mp4", overwrite=False)
            self.assertEqual(p1.name, "clip.mp4")
            p1.write_bytes(b"1")
            p2 = cli.unique_destination(out, "clip", ".mp4", overwrite=False)
            self.assertEqual(p2.name, "clip (2).mp4")
            p_over = cli.unique_destination(out, "clip", ".mp4", overwrite=True)
            self.assertEqual(p_over.name, "clip.mp4")

    def test_fetch_info_passes_double_dash_separator(self) -> None:
        fake_stdout = json.dumps({
            "id": "abc",
            "title": "Sample Video",
            "uploader": "Channel",
            "duration": 65,
            "formats": [{"format_id": "22", "height": 720, "vcodec": "avc1", "tbr": 1000}],
        }) + "\n{\"ignored\": true}\n"
        with mock.patch.object(
            subprocess,
            "run",
            return_value=subprocess.CompletedProcess([], 0, fake_stdout, ""),
        ) as run_mock:
            info = cli.fetch_video_info("https://youtu.be/abc", ytdlp="/usr/bin/yt-dlp")
            called_cmd = run_mock.call_args.args[0]
            self.assertEqual(called_cmd[-2:], ["--", "https://youtu.be/abc"])
            self.assertEqual(info["title"], "Sample Video")
            self.assertEqual(info["formats"][0]["label"], "720p")

    def test_download_one_moves_file_and_cleans_temp(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            out_dir = Path(td)

            class FakePopen:
                def __init__(self, cmd, **kwargs):
                    self.cmd = cmd
                    self.returncode = 0
                    # Write fake media file into temp template dir
                    o_idx = cmd.index("-o") + 1
                    tpl = cmd[o_idx]
                    target = Path(tpl.replace("%(ext)s", "mp4"))
                    target.write_bytes(b"fake-mp4-data")
                    self.stdout = iter(["[download] 100% of 13B\n"])
                    self.stderr = iter([])

                def wait(self, timeout=None):
                    return 0

            with (
                mock.patch.object(
                    cli,
                    "fetch_video_info",
                    return_value={
                        "url": "https://youtu.be/abc",
                        "id": "abc",
                        "title": "Hello: World",
                        "uploader": "Test",
                        "duration": 10,
                        "thumbnail": "",
                        "formats": [{"id": "22", "label": "720p", "height": 720}],
                    },
                ),
                mock.patch.object(subprocess, "Popen", side_effect=FakePopen) as popen_mock,
            ):
                res = cli.download_one(
                    "https://youtu.be/abc",
                    ytdlp="/usr/bin/yt-dlp",
                    output_dir=out_dir,
                    quality="720p",
                    colors=cli.Colors(False),
                    show_progress=False,
                )
                cmd = popen_mock.call_args.args[0]
                self.assertEqual(cmd[-2:], ["--", "https://youtu.be/abc"])
                self.assertIn("22+bestaudio/best", cmd)
                self.assertEqual(res["filename"], "Hello World.mp4")
                self.assertTrue((out_dir / "Hello World.mp4").is_file())
                # Ensure no leftover .reclip-tmp-* dirs
                self.assertEqual(list(out_dir.glob(".reclip-tmp-*")), [])


if __name__ == "__main__":
    unittest.main()
