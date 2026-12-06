import json
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch


class TestShockPlan72h(unittest.TestCase):
    def test_video_editor_mutes_original_audio_on_dub_by_default(self):
        from src import video_editor

        with tempfile.TemporaryDirectory() as td:
            td_path = Path(td)
            vid_with_audio = td_path / "src_en.mp4"
            dub_mp3 = td_path / "dub_es.mp3"
            out_vid = td_path / "out.mp4"

            subprocess.run([
                "ffmpeg", "-y",
                "-f", "lavfi", "-i", "color=c=black:s=640x360:d=2",
                "-f", "lavfi", "-i", "sine=frequency=500:duration=2",
                "-c:v", "h264_videotoolbox", "-pix_fmt", "yuv420p", "-c:a", "aac",
                str(vid_with_audio),
            ], check=True, capture_output=True)
            subprocess.run([
                "ffmpeg", "-y", "-f", "lavfi", "-i", "sine=frequency=220:duration=2",
                "-c:a", "libmp3lame", str(dub_mp3),
            ], check=True, capture_output=True)

            captured_cmds = []
            orig_run = subprocess.run

            def _spy_run(cmd, *args, **kwargs):
                if isinstance(cmd, list) and cmd and "ffmpeg" in str(cmd[0]) and "-filter_complex" in cmd:
                    captured_cmds.append(cmd)
                return orig_run(cmd, *args, **kwargs)

            with patch("src.video_editor.subprocess.run", side_effect=_spy_run):
                ok = video_editor.render_final_video(
                    input_video=vid_with_audio,
                    output_video=out_vid,
                    dub_audio=dub_mp3,
                    force_short_format=True,
                    caspahz_style=True,
                    format_preset="D",
                )

            self.assertTrue(ok)
            self.assertTrue(captured_cmds, "Expected main ffmpeg render command to be captured")
            fc = captured_cmds[-1][captured_cmds[-1].index("-filter_complex") + 1]
            self.assertNotIn("[0:a]volume=0.06", fc)
            self.assertNotIn("sidechaincompress", fc)
            self.assertIn("gamma=1.08", fc)

    def test_video_editor_enables_follow_cta_in_caspahz_style(self):
        from src import video_editor

        with tempfile.TemporaryDirectory() as td:
            td_path = Path(td)
            silent_vid = td_path / "silent.mp4"
            dub_mp3 = td_path / "dub.mp3"
            out_vid = td_path / "out.mp4"

            subprocess.run([
                "ffmpeg", "-y", "-f", "lavfi", "-i", "color=c=gray:s=640x360:d=3",
                "-c:v", "h264_videotoolbox", "-pix_fmt", "yuv420p", str(silent_vid),
            ], check=True, capture_output=True)
            subprocess.run([
                "ffmpeg", "-y", "-f", "lavfi", "-i", "sine=frequency=440:duration=3",
                "-c:a", "libmp3lame", str(dub_mp3),
            ], check=True, capture_output=True)

            with patch("src.video_editor.render_follow_cta_pill", wraps=video_editor.render_follow_cta_pill) as spy_cta:
                ok = video_editor.render_final_video(
                    input_video=silent_vid,
                    output_video=out_vid,
                    dub_audio=dub_mp3,
                    force_short_format=True,
                    caspahz_style=True,
                    format_preset="D",
                )
            self.assertTrue(ok)
            self.assertTrue(spy_cta.called)

    def test_performance_tracker_rejects_non_id_youtube_url(self):
        from src import performance_tracker as pt

        with tempfile.TemporaryDirectory() as td:
            perf_file = Path(td) / "performance_records.json"
            with patch.object(pt, "PERF_FILE", perf_file):
                pt.record_published_video(
                    video_id="vid_test_1",
                    title="Test Guia GTA 6",
                    youtube_url="https://youtu.be/Omitido por límite diario",
                    tiktok_url="https://www.tiktok.com/@gtavihubextra/video/1234567890",
                )
                saved = json.loads(perf_file.read_text(encoding="utf-8"))
                self.assertEqual(len(saved), 1)
                self.assertEqual(saved[0]["youtube_url"], "")
                self.assertIsNone(saved[0]["youtube_video_id"])

                # Also verify sanitize_performance_records clears legacy corrupt youtube_url while keeping TikTok records with metrics
                saved[0]["youtube_url"] = "https://youtu.be/Omitido por límite diario"
                saved[0]["tiktok_views"] = 250
                perf_file.write_text(json.dumps(saved), encoding="utf-8")

                res = pt.sanitize_performance_records(save=True)
                self.assertEqual(res["after"], 1)
                cleaned = json.loads(perf_file.read_text(encoding="utf-8"))
                self.assertEqual(cleaned[0]["youtube_url"], "")
                self.assertIsNone(cleaned[0]["youtube_video_id"])

    def test_narrate_compiled_beats_accepts_transcript_context(self):
        from src import guide_story_compiler as gsc

        with tempfile.TemporaryDirectory() as td:
            td_path = Path(td)
            src_mp4 = td_path / "src.mp4"
            subprocess.run([
                "ffmpeg", "-y", "-f", "lavfi", "-i", "color=c=blue:s=640x360:d=6",
                "-c:v", "h264_videotoolbox", "-pix_fmt", "yuv420p", str(src_mp4),
            ], check=True, capture_output=True)

            beats = [
                {"act": "reward_hook", "start_sec": 0.0, "end_sec": 2.5, "narration_es": "Old 1"},
                {"act": "claim_payoff", "start_sec": 2.5, "end_sec": 5.0, "narration_es": "Old 2"},
            ]
            fake_resp = MagicMock(
                text='{"narrations": ["Consigue el Pegassi Tempesta gratis en Ocean Beach.", "Suscríbete para la próxima ubicación secreta de GTA 6."]}'
            )
            with patch.dict("os.environ", {"GEMINI_API_KEY": "fake-key"}), \
                 patch("src.guide_story_compiler.get_gemini_client", return_value=MagicMock()), \
                 patch("src.guide_story_compiler.generate_content_with_retry", return_value=fake_resp) as mock_gen:
                out = gsc.narrate_compiled_beats_from_video(
                    source_video=src_mp4,
                    beats=beats,
                    title="Free Pegassi Tempesta in GTA 6",
                    work_dir=td_path,
                    transcript_context="[12.0s] Head to Ocean Beach showroom for the free Pegassi Tempesta.",
                )

            self.assertEqual(len(out), 2)
            self.assertIn("Pegassi Tempesta", out[0]["narration_es"])
            prompt_sent = mock_gen.call_args.kwargs["contents"][1]
            self.assertIn("Ocean Beach showroom", prompt_sent)
            self.assertIn("Suscríbete", prompt_sent)


if __name__ == "__main__":
    unittest.main()
