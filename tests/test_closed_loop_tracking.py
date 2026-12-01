import json
import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from unittest.mock import patch

from src import performance_tracker as pt
from src import youtube_analytics as ya


class TestClosedLoopTracking(unittest.TestCase):
    def setUp(self):
        self.tmpdir = tempfile.TemporaryDirectory()
        self.tmp_path = Path(self.tmpdir.name)
        self.perf_file = self.tmp_path / "performance_records.json"

    def tearDown(self):
        self.tmpdir.cleanup()

    def test_record_published_video_stores_5_snapshots_and_spanish_title(self):
        with patch.object(pt, "PERF_FILE", self.perf_file):
            pt.record_published_video(
                video_id="vid_es_1",
                title="CÓMO CONSEGUIR ESTE BUGATTI GRATIS EN GTA 6",
                original_title="How to Get FREE Bugatti in GTA 6",
                youtube_url="https://youtu.be/abc12345678",
                tiktok_url="https://www.tiktok.com/@gtavihubextra/video/7712642444189289750",
                duration_sec=16.4,
                is_short=True,
                target_channel="extra",
                upload_channel="playwright",
            )
            data = json.loads(self.perf_file.read_text(encoding="utf-8"))
            self.assertEqual(len(data), 1)
            rec = data[0]
            self.assertEqual(rec["title"], "CÓMO CONSEGUIR ESTE BUGATTI GRATIS EN GTA 6")
            self.assertEqual(rec["original_title"], "How to Get FREE Bugatti in GTA 6")
            self.assertEqual(rec["tiktok_video_id"], "7712642444189289750")
            self.assertEqual(rec["experiment"]["duration_sec"], 16.4)
            self.assertEqual(rec["experiment"]["upload_channel"], "playwright")
            self.assertEqual(set(rec["snapshots"].keys()), {"1h", "6h", "24h", "48h", "7d"})

    def test_fetch_youtube_analytics_reports_missing_scope_explicitly(self):
        token_file = self.tmp_path / "token_extra.json"
        token_file.write_text(json.dumps({
            "token": "x",
            "scopes": ["https://www.googleapis.com/auth/youtube.readonly"]
        }), encoding="utf-8")
        with patch.object(ya, "BASE_DIR", self.tmp_path):
            res = ya.fetch_youtube_analytics_metrics(["abc123"], account="extra")
            self.assertFalse(res["ok"])
            self.assertEqual(res["status"], "missing_scope_yt_analytics")
            self.assertEqual(res["metrics"], {})

    def test_diagnostics_penalizes_dead_topics_and_boosts_winners(self):
        now = datetime.now()
        records = [
            # 3 dead comparativa_tecnica clips (<300 views)
            {"video_id": "c1", "title": "GTA 6 PS5 vs PS5 Pro", "published_at": now.isoformat(), "views_live": 12, "tiktok_views": 0, "experiment": {"topic": "comparativa_tecnica", "duration_sec": 28.0, "upload_channel": "youtube_api"}},
            {"video_id": "c2", "title": "GTA 6 30 vs 60 FPS", "published_at": now.isoformat(), "views_live": 18, "tiktok_views": 0, "experiment": {"topic": "comparativa_tecnica", "duration_sec": 30.0, "upload_channel": "youtube_api"}},
            {"video_id": "c3", "title": "Comparativa gráfica Xbox", "published_at": now.isoformat(), "views_live": 25, "tiktok_views": 0, "experiment": {"topic": "comparativa_tecnica", "duration_sec": 24.0, "upload_channel": "youtube_api"}},
            # Winner tips_guias clip (>1000 views)
            {"video_id": "w1", "title": "CÓMO CONSEGUIR ESTE FUSIL OCULTO EN GTA 6", "published_at": now.isoformat(), "views_live": 1355, "tiktok_views": 1894, "experiment": {"topic": "tips_guias", "duration_sec": 15.0, "upload_channel": "playwright"}},
        ]
        self.perf_file.write_text(json.dumps(records), encoding="utf-8")
        with patch.object(pt, "PERF_FILE", self.perf_file):
            diag = pt.compute_topic_and_experiment_diagnostics(days=30)
            self.assertTrue(diag["ok"])
            self.assertIn("comparativa_tecnica", diag["penalized_topics"])
            self.assertIn("tips_guias", diag["boosted_topics"])
            self.assertIn("12-15s", diag["by_duration"])

            sc = pt.generate_weekly_scorecard(days=7, update_playbook=False)
            self.assertTrue(sc["ok"])
            txt = pt.format_weekly_scorecard_telegram(sc)
            self.assertIn("Diagnóstico A/B", txt)
            self.assertIn("comparativa_tecnica", txt)


if __name__ == "__main__":
    unittest.main()
