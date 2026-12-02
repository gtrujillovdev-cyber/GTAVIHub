import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

from src import ai_selector, guide_story_compiler, performance_tracker, thumbnail_generator


class TestBreakoutAuditFixes(unittest.TestCase):
    def test_sanitize_performance_records_dedup_and_cleanup(self):
        with tempfile.TemporaryDirectory() as td:
            pfile = Path(td) / "performance_records.json"
            sample = [
                # Orphan stub (no yt id, no views) -> dropped
                {"video_id": "stub1", "title": "Old English stub", "youtube_url": ""},
                # Duplicate youtube_video_id pair (English + Spanish) -> merged keeping Spanish title + best metrics
                {
                    "video_id": "src_en",
                    "youtube_video_id": "JF5B6BxUMQQ",
                    "title": "How to Get a FREE Ferrari SF90 in GTA 6",
                    "views_live": 8,
                    "avg_view_percentage": 78.3,
                    "experiment": {"source_type": "unknown"},
                },
                {
                    "video_id": "JF5B6BxUMQQ",
                    "youtube_video_id": "JF5B6BxUMQQ",
                    "title": "CÓMO CONSEGUIR ESTE FERRARI SF90 GRATIS EN GTA 6 🏎️ #GTA6",
                    "views_live": 21,
                    "tiktok_views": 26,
                    "experiment": {"source_type": "native_short", "duration_sec": 15.0},
                },
                # Invalid youtube_video_id string -> nulled, kept because tiktok_views exists
                {
                    "video_id": "ucDAx-Yltg0",
                    "youtube_video_id": "Omitido por límite diario",
                    "title": "Cómo empujar botes en GTA 6 #GTA6",
                    "tiktok_views": 209,
                    "is_short": True,
                    "experiment": {"source_type": "unknown"},
                },
            ]
            pfile.write_text(json.dumps(sample), encoding="utf-8")
            with patch.object(performance_tracker, "PERF_FILE", pfile):
                res = performance_tracker.sanitize_performance_records(save=True)
                self.assertEqual(res["before"], 4)
                self.assertEqual(res["after"], 2)
                self.assertEqual(res["stubs_removed"], 1)
                self.assertEqual(res["merged_dups"], 1)
                self.assertEqual(res["invalid_yt_fixed"], 1)

                cleaned = json.loads(pfile.read_text(encoding="utf-8"))
                ferrari = next(r for r in cleaned if r.get("youtube_video_id") == "JF5B6BxUMQQ")
                self.assertIn("FERRARI SF90 GRATIS", ferrari["title"])
                self.assertEqual(ferrari["views_live"], 21)
                self.assertEqual(ferrari["tiktok_views"], 26)
                self.assertEqual(ferrari["avg_view_percentage"], 78.3)
                self.assertEqual(ferrari["experiment"]["source_type"], "native_short")

                boat = next(r for r in cleaned if r.get("video_id") == "ucDAx-Yltg0")
                self.assertIsNone(boat["youtube_video_id"])
                self.assertEqual(boat["experiment"]["source_type"], "native_short")

    def test_distribution_vs_retention_classification(self):
        self.assertEqual(
            performance_tracker.classify_distribution_vs_retention(
                {"views_live": 1358, "avg_view_percentage": 108.7}, p75_views=350
            ),
            "ganador_escalable",
        )
        self.assertEqual(
            performance_tracker.classify_distribution_vs_retention(
                {"views_live": 26, "avg_view_percentage": 135.0}, p75_views=350
            ),
            "fallo_distribucion",
        )
        self.assertEqual(
            performance_tracker.classify_distribution_vs_retention(
                {"views_live": 88, "avg_view_percentage": 21.4}, p75_views=350
            ),
            "fallo_gancho_ritmo",
        )

    def test_recalibrate_has_zero_boost_penalize_contradiction(self):
        with tempfile.TemporaryDirectory() as td:
            pfile = Path(td) / "performance_records.json"
            records = [
                # secretos_detalles has both a 1358 winner AND a 12-view clip -> must NOT be in both lists
                {"video_id": "v1", "title": "Arma legendaria oculta en Leonida #GTA6", "views_live": 1358, "views_24h": 1358, "avg_view_percentage": 108.7, "angle": "secretos_detalles"},
                {"video_id": "v2", "title": "Secreto oculto en Vice City #GTA6", "views_live": 325, "views_24h": 325, "avg_view_percentage": 80.0, "angle": "secretos_detalles"},
                {"video_id": "v3", "title": "Detalle oculto #GTA6", "views_live": 12, "views_24h": 12, "avg_view_percentage": 95.0, "angle": "secretos_detalles"},
                # comparativa_tecnica low views & low retention -> legitimately penalized
                {"video_id": "v4", "title": "GTA 6 vs GTA 5 PS5 FPS #GTA6", "views_live": 1, "views_24h": 1, "avg_view_percentage": 35.0, "angle": "comparativa_tecnica"},
                {"video_id": "v5", "title": "Comparativa 30 vs 60 FPS #GTA6", "views_live": 2, "views_24h": 2, "avg_view_percentage": 38.0, "angle": "comparativa_tecnica"},
                # tips_guias low views BUT >100% retention (packaging failure) -> NOT penalized as dead topic!
                {"video_id": "v6", "title": "Cómo conseguir Bugatti gratis #GTA6", "views_live": 26, "views_24h": 26, "avg_view_percentage": 135.0, "angle": "tips_guias"},
                {"video_id": "v7", "title": "Cómo conseguir coche gratis #GTA6", "views_live": 14, "views_24h": 14, "avg_view_percentage": 104.0, "angle": "tips_guias"},
            ]
            pfile.write_text(json.dumps(records), encoding="utf-8")
            with patch.object(performance_tracker, "PERF_FILE", pfile):
                out = performance_tracker.detect_outliers(min_records=6)
                self.assertTrue(out["ok"])
                win = set(out["winning_angles"])
                lose = set(out["losing_angles"])
                self.assertTrue(win.isdisjoint(lose), f"Overlap detected: {win & lose}")
                self.assertIn("secretos_detalles", win)
                self.assertNotIn("tips_guias", lose)

    def test_assign_next_experiment_cohort_alternates(self):
        with tempfile.TemporaryDirectory() as td:
            pfile = Path(td) / "performance_records.json"
            pfile.write_text(json.dumps([]), encoding="utf-8")
            with patch.object(performance_tracker, "PERF_FILE", pfile):
                c1 = performance_tracker.assign_next_experiment_cohort()
                self.assertEqual(c1, "A_motion_24s_polarizing")
                pfile.write_text(
                    json.dumps([{"video_id": "a1", "experiment": {"cohort": c1}}]),
                    encoding="utf-8",
                )
                c2 = performance_tracker.assign_next_experiment_cohort()
                self.assertEqual(c2, "B_motion_15s_save_cta")

    def test_ai_selector_penalizes_boring_micro_collectibles_over_high_demand(self):
        flamingo = {
            "title": "GTA 6 - All Cocaine Flamingo Locations",
            "duration": 2900,
            "views": 1800,
            "views_per_hour": 220,
            "score": 68,
        }
        swim = {
            "title": "GTA 6 - Tequesta Swim Challenge - Swim from Tequest Retreat",
            "duration": 838,
            "views": 1275,
            "views_per_hour": 239,
            "score": 57,
        }
        heist = {
            "title": "Secret Evolved HEIST Mechanic You Missed in GTA 6 - Full Guide",
            "duration": 1312,
            "views": 556904,
            "views_per_hour": 2963,
            "score": 48,
        }
        sniper = {
            "title": "GTA 6 FREE Legendary SILENCED Sniper! (Internal Affairs FF-SR)",
            "duration": 75,
            "views": 10221,
            "views_per_hour": 158,
            "score": 47,
        }
        self.assertTrue(ai_selector.is_boring_micro_collectible(flamingo["title"]))
        self.assertTrue(ai_selector.is_boring_micro_collectible(swim["title"]))
        self.assertFalse(ai_selector.is_location_reward_guide(flamingo["title"]))
        self.assertGreater(
            ai_selector._visual_appeal_adjustment(heist) + heist["score"],
            ai_selector._visual_appeal_adjustment(flamingo) + flamingo["score"],
        )
        self.assertGreater(
            ai_selector._visual_appeal_adjustment(sniper) + sniper["score"],
            ai_selector._visual_appeal_adjustment(swim) + swim["score"],
        )

    def test_narrate_compiled_beats_handles_list_json_response(self):
        with tempfile.TemporaryDirectory() as td:
            td_p = Path(td)
            src = td_p / "src.mp4"
            src.write_bytes(b"fake")
            beats = [
                {"act": "reward_hook", "start_sec": 1.0, "end_sec": 4.0, "narration_es": "old1"},
                {"act": "map_location", "start_sec": 5.0, "end_sec": 7.5, "narration_es": "old2"},
            ]

            def fake_run(cmd, **kwargs):
                out_p = Path(cmd[-1])
                out_p.write_bytes(b"0" * 5000)
                return MagicMock(returncode=0, stderr="", stdout="")

            fake_resp = MagicMock(text='["Consigue el tanque gratis aquí.", "Mira este punto exacto del mapa."]')
            with patch.dict("os.environ", {"GEMINI_API_KEY": "test_key"}):
                with patch("subprocess.run", side_effect=fake_run), \
                     patch.object(guide_story_compiler, "get_gemini_client", return_value=MagicMock()), \
                     patch.object(guide_story_compiler, "generate_content_with_retry", return_value=fake_resp):
                    res = guide_story_compiler.narrate_compiled_beats_from_video(src, beats, "Tanque Gratis", work_dir=td_p)
            self.assertEqual(res[0]["narration_es"], "Consigue el tanque gratis aquí.")
            self.assertEqual(res[1]["narration_es"], "Mira este punto exacto del mapa.")

    def test_caspahz_cover_forces_9_16_vertical_even_from_16_9_source(self):
        from PIL import Image

        with tempfile.TemporaryDirectory() as td:
            td_p = Path(td)
            fake_vid = td_p / "source_16_9.mp4"
            fake_vid.write_bytes(b"0" * 100)
            out_cov = td_p / "cover.jpg"

            # Mock ffprobe returning 1920x1080 landscape and extract_keyframe saving a bright 1920x1080 image
            probe_out = json.dumps({"streams": [{"width": 1920, "height": 1080}], "format": {"duration": "20.0"}})

            def fake_extract(vpath, out_path, timestamp_sec=0.0):
                Image.new("RGB", (1920, 1080), (120, 140, 160)).save(out_path, "JPEG")
                return True

            with patch.dict("os.environ", {"GEMINI_API_KEY": "", "ENABLE_GEMINI_IMAGE_COVER": "false"}):
                with patch("subprocess.run", return_value=MagicMock(returncode=0, stdout=probe_out)), \
                     patch.object(thumbnail_generator, "extract_keyframe", side_effect=fake_extract):
                    res = thumbnail_generator.render_caspahz_cover_image(
                        video_path=fake_vid,
                        output_cover_path=out_cov,
                        title_text="El fusil M306 oculto en GTA 6",
                        force_vertical=True,
                    )
            self.assertIsNotNone(res)
            with Image.open(res) as im:
                self.assertGreater(im.height, im.width, f"Expected 9:16 portrait cover, got {im.size}")
                self.assertAlmostEqual(im.width / im.height, 9 / 16, places=2)

    def test_build_tiktok_cover_variant_uses_temp_dir(self):
        from src import video_editor

        with tempfile.TemporaryDirectory() as td:
            td_p = Path(td)
            src_mp4 = td_p / "yt_master.mp4"
            cov_jpg = td_p / "cover.jpg"
            src_mp4.write_bytes(b"mp4data")
            cov_jpg.write_bytes(b"jpgdata")
            with patch.object(video_editor, "TEMP_DIR", td_p), \
                 patch.object(video_editor, "inject_first_frame_cover", return_value=True) as mock_inj:
                variant = video_editor.build_tiktok_cover_variant(src_mp4, cov_jpg, duration_sec=0.35)
                self.assertIsNotNone(variant)
                self.assertTrue(variant.exists())
                self.assertEqual(variant.parent, td_p)
                mock_inj.assert_called_once()
                variant.unlink(missing_ok=True)


if __name__ == "__main__":
    unittest.main()
