import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

from src.guide_story_compiler import (
    VisualComplianceRejectedError,
    ensure_map_location_beat,
    plan_multi_beat_guide,
    select_contiguous_chapter_windows,
)
from src.video_editor import render_final_video


class TestGuideChapterCoherence(unittest.TestCase):
    def test_priority1_single_topic_window(self):
        wins = select_contiguous_chapter_windows(185.0, [], title="Free Thrax Location GTA 6")
        self.assertEqual(len(wins), 1)
        self.assertEqual(wins[0][0], 0.0)
        self.assertEqual(wins[0][1], 185.0)

    def test_priority2_single_contiguous_chapter_max_120s(self):
        chapters = [
            {"start_time": 0.0, "end_time": 25.0, "title": "Intro"},
            {"start_time": 25.0, "end_time": 210.0, "title": "1. Free Tank Location"},
            {"start_time": 210.0, "end_time": 420.0, "title": "2. Hidden Railgun"},
            {"start_time": 1150.0, "end_time": 1200.0, "title": "Outro"},
        ]
        wins = select_contiguous_chapter_windows(1200.0, chapters, title="Top 10 Secrets")
        self.assertTrue(len(wins) >= 2)
        for ws, we, ctitle in wins:
            self.assertNotIn("Intro", ctitle)
            self.assertNotIn("Outro", ctitle)
            self.assertLessEqual(we - ws, 120.0)
        # El primer candidato debe ser un capítulo de guía
        self.assertEqual(wins[0][0], 25.0)
        self.assertEqual(wins[0][1], 145.0)

    def test_priority2_no_chapters_contiguous_blocks(self):
        wins = select_contiguous_chapter_windows(900.0, [], title="20 Min Compilation")
        self.assertTrue(len(wins) >= 2)
        for ws, we, _ in wins:
            self.assertLessEqual(we - ws, 120.0)

    @patch.dict("os.environ", {"GEMINI_API_KEY": "test-key"})
    @patch("src.guide_story_compiler.get_gemini_client")
    @patch("src.guide_story_compiler.generate_content_with_retry")
    def test_plan_rejects_out_of_window_frankenstein_beats(self, mock_gen, mock_client):
        mock_client.return_value = MagicMock()
        mock_resp = MagicMock()
        mock_resp.text = json.dumps({
            "has_facecam": False,
            "has_burned_english_subs": False,
            "is_gta6_gameplay": True,
            "short_title_es": "TANQUE GRATIS",
            "cover_line1": "TANQUE",
            "cover_line2": "GRATIS",
            "beats": [
                {"act": "reward_hook", "start_sec": 102.0, "end_sec": 105.0, "narration_es": "Tanque gratis en la base."},
                {"act": "map_location", "start_sec": 110.0, "end_sec": 112.4, "narration_es": "Ve a este punto del mapa."},
                {"act": "action_steps", "start_sec": 118.0, "end_sec": 122.0, "narration_es": "Salta la valla norte."},
                {"act": "claim_payoff", "start_sec": 950.0, "end_sec": 955.0, "narration_es": "Salto ilegal de 10 minutos."},
            ],
        })
        mock_gen.return_value = mock_resp

        plan = plan_multi_beat_guide(
            "Top Secrets",
            1200.0,
            [],
            [],
            source_video=None,
            profile="short",
            window_start=100.0,
            window_end=220.0,
            chapter_title="Free Tank",
        )
        self.assertIsNotNone(plan)
        beats = plan["beats"]
        self.assertEqual(len(beats), 3)
        for b in beats:
            self.assertGreaterEqual(b["start_sec"], 100.0)
            self.assertLessEqual(b["end_sec"], 220.0)

    def test_ensure_map_location_rejects_chapter_without_map(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_p = Path(tmp)
            fake_vid = tmp_p / "src.mp4"
            fake_vid.write_bytes(b"0" * 1024)
            beats = [
                {"act": "reward_hook", "start_sec": 100.0, "end_sec": 103.0, "narration_es": "Tanque."},
                {"act": "map_location", "start_sec": 105.0, "end_sec": 107.5, "narration_es": "Mapa."},
            ]
            with patch("src.guide_story_compiler.subprocess.run") as mock_run, \
                 patch("src.guide_story_compiler._frame_map_score", return_value=0.02):
                mock_run.return_value = MagicMock(returncode=0)
                with self.assertRaises(VisualComplianceRejectedError):
                    ensure_map_location_beat(
                        fake_vid, beats, 1200.0, work_dir=tmp_p, window_start=100.0, window_end=220.0
                    )

    def test_render_final_video_integrates_cover_and_cfr_pts_in_single_pass(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_p = Path(tmp)
            in_vid = tmp_p / "in.mp4"
            out_vid = tmp_p / "out.mp4"
            cov_img = tmp_p / "cover.jpg"
            in_vid.write_bytes(b"0" * 1024)
            cov_img.write_bytes(b"0" * 1024)

            captured_cmd = {}

            def _fake_run(cmd, **kwargs):
                captured_cmd["cmd"] = cmd
                out_vid.write_bytes(b"1" * 2048)
                return MagicMock(returncode=0, stdout="", stderr="")

            with patch("src.video_editor.get_video_dimensions", return_value=(1920, 1080)), \
                 patch("src.video_editor._probe_duration", return_value=16.0), \
                 patch("src.video_editor._has_audio_stream", return_value=True), \
                 patch("src.video_editor.create_subtle_vignette", return_value=True), \
                 patch("src.video_editor.render_brand_watermark_pill", return_value=True), \
                 patch("src.video_editor.is_quant_busy", return_value=False), \
                 patch("src.video_editor.subprocess.run", side_effect=_fake_run):
                ok = render_final_video(
                    input_video=in_vid,
                    output_video=out_vid,
                    force_short_format=True,
                    caspahz_style=True,
                    cover_image_path=cov_img,
                    cover_duration_sec=0.04,
                )
            self.assertTrue(ok)
            cmd_str = " ".join(str(x) for x in captured_cmd["cmd"])
            self.assertIn("enable='lt(t,0.04)'", cmd_str)
            self.assertIn("fps=30,setpts=PTS-STARTPTS[v_body]", cmd_str)


if __name__ == "__main__":
    unittest.main()
