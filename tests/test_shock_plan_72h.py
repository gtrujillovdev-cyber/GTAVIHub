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

    def test_visual_compliance_rule_covers_lower_third_english_subs_and_like_buttons(self):
        from src.visual_guards import VISUAL_COMPLIANCE_PROMPT_RULE

        low = VISUAL_COMPLIANCE_PROMPT_RULE.lower()
        self.assertIn("tercio inferior", low)
        self.assertIn("like", low)
        self.assertIn("subscribe", low)
        self.assertIn("nunca por subtítulos pequeños nativos", low)

    def test_extract_beat_aligned_transcript_covers_late_beats(self):
        from src.guide_story_compiler import _extract_beat_aligned_transcript

        segments = [
            {"start": 1.0, "end": 5.0, "text": "Opening hook mentions Pegassi Tempesta free unlock requirement in Ocean Beach " + ("x" * 350)},
            {"start": 6.0, "end": 12.0, "text": "More intro chatter about mission prerequisites " + ("y" * 550)},
            {"start": 40.0, "end": 45.0, "text": "Unrelated middle filler line"},
            {"start": 81.5, "end": 85.0, "text": "At the Port Gellhorn dock press L1 to claim the Pegassi Tempesta"},
        ]
        beats = [
            {"act": "reward_hook", "start_sec": 2.0, "end_sec": 5.0},
            {"act": "claim_payoff", "start_sec": 80.0, "end_sec": 86.0},
        ]
        ctx = _extract_beat_aligned_transcript(segments, beats, window_start=0.0, window_end=100.0)
        self.assertIn("Opening hook mentions Pegassi Tempesta", ctx)
        self.assertIn("Port Gellhorn dock press L1", ctx)
        self.assertLessEqual(len(ctx), 1800)

    def test_narrate_compiled_beats_rejects_foreign_overlay_or_incoherent_proxy(self):
        from src import guide_story_compiler as gsc

        with tempfile.TemporaryDirectory() as td:
            td_path = Path(td)
            src_mp4 = td_path / "src.mp4"
            subprocess.run([
                "ffmpeg", "-y", "-f", "lavfi", "-i", "color=c=green:s=640x360:d=6",
                "-c:v", "h264_videotoolbox", "-pix_fmt", "yuv420p", str(src_mp4),
            ], check=True, capture_output=True)
            beats = [
                {"act": "reward_hook", "start_sec": 0.0, "end_sec": 2.5, "narration_es": "Old 1"},
                {"act": "claim_payoff", "start_sec": 2.5, "end_sec": 5.0, "narration_es": "Old 2"},
            ]

            for bad_json in (
                '{"compiled_has_foreign_overlay": true, "compiled_mechanic_coherent": true, "reject_reason": "Subs EN en 0s", "narrations": ["a", "b"]}',
                '{"compiled_has_foreign_overlay": false, "compiled_mechanic_coherent": false, "reject_reason": "Mezcla dos coches", "narrations": ["a", "b"]}',
            ):
                fake_resp = MagicMock(text=bad_json)
                with patch.dict("os.environ", {"GEMINI_API_KEY": "fake-key", "TTS_RATE": "+14%"}), \
                     patch("src.guide_story_compiler.get_gemini_client", return_value=MagicMock()), \
                     patch("src.guide_story_compiler.generate_content_with_retry", return_value=fake_resp) as mock_gen:
                    with self.assertRaises(gsc.VisualComplianceRejectedError):
                        gsc.narrate_compiled_beats_from_video(
                            source_video=src_mp4,
                            beats=beats,
                            title="Test Guide",
                            work_dir=td_path,
                        )
                    prompt_sent = mock_gen.call_args.kwargs["contents"][1]
                    self.assertIn("PROHIBIDO sustituir armas", prompt_sent)
                    self.assertIn("palabras)", prompt_sent)

    def test_sync_beats_with_voiceover_trims_before_probing_no_dead_tail(self):
        from src import guide_story_compiler as gsc
        from src.dubber import _probe_audio_duration

        async def _fake_synth(text, output_audio, *args, **kwargs):
            subprocess.run([
                "ffmpeg", "-y",
                "-f", "lavfi", "-i", "anullsrc=r=44100:cl=mono:d=0.6",
                "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=44100:duration=2.4",
                "-f", "lavfi", "-i", "anullsrc=r=44100:cl=mono:d=1.4",
                "-filter_complex", "[0:a][1:a][2:a]concat=n=3:v=0:a=1[aout]",
                "-map", "[aout]", "-c:a", "libmp3lame", "-b:a", "192k", str(output_audio),
            ], check=True, capture_output=True)

        with tempfile.TemporaryDirectory() as td:
            td_path = Path(td)
            out_dub = td_path / "dub.mp3"
            beats = [
                {"act": "reward_hook", "start_sec": 0.0, "end_sec": 3.0, "narration_es": "Consigue el tanque gratis en la base."},
                {"act": "claim_payoff", "start_sec": 10.0, "end_sec": 13.5, "narration_es": "Suscríbete para el próximo secreto de GTA 6."},
            ]
            with patch("src.dubber._synthesize_async", side_effect=_fake_synth):
                synced, ok = gsc.sync_beats_with_voiceover(
                    beats=beats,
                    source_duration=60.0,
                    output_audio_path=out_dub,
                    work_dir=td_path,
                    profile="short",
                )
            self.assertTrue(ok)
            self.assertEqual(len(synced), 2)
            for b in synced:
                dur = b["end_sec"] - b["start_sec"]
                self.assertGreaterEqual(dur, 2.2)
                self.assertLess(dur, 3.1, f"Expected trimmed beat <3.1s (no 4.4s raw dead tail), got {dur}")
            total_dub = _probe_audio_duration(out_dub)
            self.assertLess(total_dub, 6.2)
            self.assertEqual(list(td_path.glob("_beat_*")), [])


if __name__ == "__main__":
    unittest.main()
