import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from src.clipper_policy import is_streamer_source


class TestClipperPolicy(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = Path(self.tmp.name) / "streamers.json"
        self.path.write_text(json.dumps({"streamers": [
            {"handle": "@Westcol", "aliases": ["westcol_tv"], "permission": "explicit"},
            {"handle": "apagado", "enabled": False},
        ]}), encoding="utf-8")

    def tearDown(self):
        self.tmp.cleanup()

    def test_twitch_and_kick_urls_allowed(self):
        for url in ("https://clips.twitch.tv/AbcDef", "https://www.twitch.tv/videos/123", "https://kick.com/x/clips/1"):
            self.assertTrue(is_streamer_source(url, "", self.path)[0], url)

    def test_youtube_guide_blocked(self):
        ok, reason = is_streamer_source("https://www.youtube.com/watch?v=abc", "Caspahz", self.path)
        self.assertFalse(ok)
        self.assertEqual(reason, "no_streamer_source")

    def test_lookalike_host_blocked(self):
        self.assertFalse(is_streamer_source("https://twitch.tv.evil.com/x", "", self.path)[0])

    def test_allowlisted_streamer_on_youtube_allowed(self):
        self.assertTrue(is_streamer_source("https://youtu.be/x", "westcol_tv", self.path)[0])
        self.assertFalse(is_streamer_source("https://youtu.be/x", "apagado", self.path)[0])


class TestPipelineClipperGate(unittest.TestCase):
    def test_pipeline_aborts_non_streamer_source(self):
        from src import pipeline
        with mock.patch.object(pipeline, "CLIPPER_MODE", True), \
             mock.patch.object(pipeline, "download_video_and_subtitles") as dl:
            res = pipeline.process_single_video(
                url="https://www.youtube.com/watch?v=abc", video_id="abc",
                original_title="GTA 6 coche gratis", creator_name="Caspahz",
            )
        self.assertIsNone(res)
        dl.assert_not_called()


if __name__ == "__main__":
    unittest.main()


class TestClipperPlatforms(unittest.TestCase):
    def test_default_platforms_is_tiktok_only(self):
        from src.config import CLIPPER_PLATFORMS
        import os
        if not os.getenv("CLIPPER_PLATFORMS"):
            self.assertEqual(CLIPPER_PLATFORMS, ["tiktok"])
