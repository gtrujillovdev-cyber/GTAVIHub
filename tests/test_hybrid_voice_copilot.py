import json
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch


class TestHybridVoiceCopilot(unittest.TestCase):
    def test_prepare_human_voiceover_trims_silence_and_outputs_mp3(self):
        from src.dubber import prepare_human_voiceover, _probe_audio_duration

        with tempfile.TemporaryDirectory() as td:
            td_path = Path(td)
            raw_ogg = td_path / "voice_note.ogg"
            out_mp3 = td_path / "voice_clean.mp3"

            subprocess.run([
                "ffmpeg", "-y",
                "-f", "lavfi", "-i", "anullsrc=r=48000:cl=mono:d=0.5",
                "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=48000:duration=2.0",
                "-f", "lavfi", "-i", "anullsrc=r=48000:cl=mono:d=1.2",
                "-filter_complex", "[0:a][1:a][2:a]concat=n=3:v=0:a=1[aout]",
                "-map", "[aout]", "-c:a", "libopus", str(raw_ogg),
            ], check=True, capture_output=True)

            ok = prepare_human_voiceover(raw_ogg, out_mp3)
            self.assertTrue(ok)
            self.assertTrue(out_mp3.exists())
            dur = _probe_audio_duration(out_mp3)
            self.assertGreater(dur, 1.5)
            self.assertLess(dur, 2.6, f"Expected silence-trimmed human voice <2.6s, got {dur:.2f}s")

    def test_stage_and_purge_base_video(self):
        from src import copilot

        with tempfile.TemporaryDirectory() as td:
            td_path = Path(td)
            pending_dir = td_path / "pending_approvals"
            out_vid = td_path / "out.mp4"
            base_vid = td_path / "base.mp4"
            thumb = td_path / "thumb.jpg"
            out_vid.write_bytes(b"final")
            base_vid.write_bytes(b"clean_base")
            thumb.write_bytes(b"jpg")

            with patch.object(copilot, "PENDING_DIR", pending_dir), \
                 patch.object(copilot, "mark_video_processed"), \
                 patch.object(copilot, "clean_temp_directory"):
                staged_json = copilot.stage_pending_video(
                    video_id="vid_hyb_1",
                    original_url="https://youtu.be/abc12345678",
                    original_title="Test Guide",
                    creator_name="CreatorX",
                    output_video_path=out_vid,
                    thumbnail_path=thumb,
                    metadata={"title": "Test Title"},
                    is_short=True,
                    mode="dub",
                    base_video_path=base_vid,
                    script_text="Linea 1.\nLinea 2.",
                    render_options={"caspahz_style": True, "format_preset": "D"},
                )
                saved = json.loads(staged_json.read_text(encoding="utf-8"))
                staged_base = Path(saved["base_video"])
                self.assertTrue(staged_base.exists())
                self.assertEqual(saved["script_text"], "Linea 1.\nLinea 2.")
                self.assertEqual(saved["render_options"]["format_preset"], "D")

                ok_rej = copilot.reject_and_purge_video("vid_hyb_1")
                self.assertTrue(ok_rej)
                self.assertFalse(staged_base.exists())
                self.assertFalse(out_vid.exists())
                self.assertFalse(staged_json.exists())

    def test_replace_pending_video_voice_rerenders_and_cleans_temp(self):
        from src import copilot

        with tempfile.TemporaryDirectory() as td:
            td_path = Path(td)
            pending_dir = td_path / "pending_approvals"
            temp_dir = td_path / "temp"
            out_vid = td_path / "out.mp4"
            base_vid = td_path / "base.mp4"
            raw_voice = td_path / "note.ogg"
            out_vid.write_bytes(b"old_tts_video")
            base_vid.write_bytes(b"clean_base_video")
            raw_voice.write_bytes(b"fake_ogg")

            def _fake_prep(_src, dst_mp3):
                Path(dst_mp3).write_bytes(b"clean_mp3")
                return True

            captured = {}

            def _fake_render(**kwargs):
                captured.update(kwargs)
                Path(kwargs["output_video"]).write_bytes(b"new_human_video")
                return True

            with patch.object(copilot, "PENDING_DIR", pending_dir), \
                 patch.object(copilot, "TEMP_DIR", temp_dir), \
                 patch("src.dubber.prepare_human_voiceover", side_effect=_fake_prep), \
                 patch("src.video_editor.render_final_video", side_effect=_fake_render), \
                 patch("src.video_editor._probe_duration", return_value=18.4):
                copilot.stage_pending_video(
                    video_id="vid_hyb_2",
                    original_url="https://youtu.be/xyz98765432",
                    original_title="Free Car Guide",
                    creator_name="CreatorY",
                    output_video_path=out_vid,
                    thumbnail_path=None,
                    metadata={"title": "Coche Gratis"},
                    is_short=True,
                    mode="dub",
                    base_video_path=base_vid,
                    script_text="Guion prueba",
                    render_options={"caspahz_style": True, "format_preset": "D"},
                )
                copilot.set_pending_awaiting_voice("vid_hyb_2", True)
                res = copilot.replace_pending_video_voice("vid_hyb_2", raw_voice)

                self.assertIsNotNone(res)
                self.assertEqual(res["voice_source"], "human_telegram")
                self.assertEqual(res["duration_sec"], 18.4)
                self.assertTrue(str(captured["input_video"]).endswith("vid_hyb_2_base.mp4"))
                self.assertIsNone(captured["srt_subtitles"])
                self.assertFalse(raw_voice.exists())
                self.assertFalse((temp_dir / "vid_hyb_2_human_voice.mp3").exists())

                updated = copilot.get_pending_video("vid_hyb_2")
                self.assertEqual(updated["metadata"]["voice_source"], "human_telegram")
                self.assertFalse(updated["awaiting_human_voice"])

    def test_telegram_copilot_keyboard_and_caption_limit(self):
        from src import telegram_bot as tb

        kb = tb.get_copilot_approval_keyboard("vid_123", original_url="https://youtu.be/vid_123")
        all_cbs = [btn.get("callback_data") for row in kb["inline_keyboard"] for btn in row]
        self.assertIn("copilot:voice:vid_123", all_cbs)

        captured_captions = []
        with patch.object(tb, "send_telegram_alert", side_effect=lambda txt, **kw: captured_captions.append(txt) or True):
            tb.send_copilot_approval_request(
                video_id="vid_123",
                title="EL DEPORTIVO TEMPESTA GRATIS EN GTA 6",
                creator="CreatorZ",
                script_text="Palabra " * 120,
            )
        self.assertTrue(captured_captions)
        self.assertLessEqual(len(captured_captions[0]), 1024)
        self.assertIn("Guion listo", captured_captions[0])

    def test_video_editor_caspahz_mixes_hook_and_cut_sfx_without_en_leak(self):
        from src import video_editor

        with tempfile.TemporaryDirectory() as td:
            td_path = Path(td)
            src_vid = td_path / "src_en.mp4"
            dub_mp3 = td_path / "dub_es.mp3"
            out_vid = td_path / "out.mp4"

            subprocess.run([
                "ffmpeg", "-y",
                "-f", "lavfi", "-i", "color=c=black:s=640x360:d=7",
                "-f", "lavfi", "-i", "sine=frequency=500:duration=7",
                "-c:v", "h264_videotoolbox", "-pix_fmt", "yuv420p", "-c:a", "aac",
                str(src_vid),
            ], check=True, capture_output=True)
            subprocess.run([
                "ffmpeg", "-y", "-f", "lavfi", "-i", "sine=frequency=220:duration=7",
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
                    input_video=src_vid,
                    output_video=out_vid,
                    dub_audio=dub_mp3,
                    force_short_format=True,
                    caspahz_style=True,
                    format_preset="D",
                )

            self.assertTrue(ok)
            cmd_str = " ".join(str(x) for x in captured_cmds[-1])
            fc = captured_cmds[-1][captured_cmds[-1].index("-filter_complex") + 1]
            self.assertIn("hook_impact.wav", cmd_str)
            self.assertIn("cut_whoosh.wav", cmd_str)
            self.assertIn("adelay=2800|2800", fc)
            self.assertNotIn("[0:a]volume=0.06", fc)


if __name__ == "__main__":
    unittest.main()
