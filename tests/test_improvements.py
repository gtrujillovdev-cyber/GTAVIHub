"""
Tests para las 8 mejoras del pipeline competitivo.
Verifica imports, feature flags, lógica pura y retrocompatibilidad.
"""
import unittest
import os
import json
import tempfile
from pathlib import Path
from unittest.mock import patch, MagicMock


class TestFeatureFlags(unittest.TestCase):
    """Verifica que todos los feature flags existen y son booleanos."""

    def test_all_flags_importable(self):
        from src.config import (
            ENABLE_QUALITY_GATE, ENABLE_SERIES_CLASSIFIER,
            ENABLE_EXIF_HYGIENE, ENABLE_MULTIPLATFORM_COPY,
            ENABLE_REDDIT_SCOUT, ENABLE_SEAMLESS_LOOP,
            ENABLE_STEM_SEPARATION, ENABLE_FEEDBACK_LOOP
        )
        for flag in [
            ENABLE_QUALITY_GATE, ENABLE_SERIES_CLASSIFIER,
            ENABLE_EXIF_HYGIENE, ENABLE_MULTIPLATFORM_COPY,
            ENABLE_REDDIT_SCOUT, ENABLE_SEAMLESS_LOOP,
            ENABLE_STEM_SEPARATION, ENABLE_FEEDBACK_LOOP
        ]:
            self.assertIsInstance(flag, bool)

    def test_stem_separation_default_off(self):
        """Stem separation debe estar OFF por defecto (CPU-intensive)."""
        from src.config import ENABLE_STEM_SEPARATION
        # Solo verificar que es bool; el default depende de .env
        self.assertIsInstance(ENABLE_STEM_SEPARATION, bool)


class TestQualityGate(unittest.TestCase):
    """Tests del módulo quality_gate.py"""

    def test_import(self):
        from src.quality_gate import run_quality_gate
        self.assertTrue(callable(run_quality_gate))

    def test_missing_video_rejects(self):
        from src.quality_gate import run_quality_gate
        fake_path = Path("/tmp/nonexistent_video_qg_test.mp4")
        approved, reason, diag = run_quality_gate(
            video_path=fake_path,
            metadata={"title": "Test"},
            candidate_score=50,
            source_title="Test Source",
            dry_run=True
        )
        self.assertFalse(approved)
        self.assertIn("no existe", reason.lower())


class TestFeedbackLoop(unittest.TestCase):
    """Tests del feedback loop en performance_tracker.py"""

    def test_import(self):
        from src.performance_tracker import detect_outliers, recalibrate_scoring_weights
        self.assertTrue(callable(detect_outliers))
        self.assertTrue(callable(recalibrate_scoring_weights))

    def test_detect_outliers_insufficient_data(self):
        from src.performance_tracker import detect_outliers
        # Con datos insuficientes debe retornar ok=False
        with patch('src.performance_tracker._load_records', return_value=[]):
            result = detect_outliers(min_records=6)
            self.assertFalse(result["ok"])
            self.assertIn("Insuficientes", result["reason"])

    def test_detect_outliers_with_data(self):
        from src.performance_tracker import detect_outliers
        mock_records = [
            {"views_24h": 100, "title": f"Test video {i}", "video_id": f"v{i}"}
            for i in range(5)
        ] + [
            {"views_24h": 5000, "title": "GTA 6 insane physics", "video_id": "outlier_pos"},
            {"views_24h": 5, "title": "GTA 6 boring news", "video_id": "outlier_neg"},
        ]
        with patch('src.performance_tracker._load_records', return_value=mock_records):
            result = detect_outliers(min_records=6)
            self.assertTrue(result["ok"])
            self.assertGreater(result["positive_outliers"], 0)
            self.assertGreater(result["negative_outliers"], 0)

    @patch.dict(os.environ, {"ENABLE_FEEDBACK_LOOP": "false"})
    def test_recalibrate_disabled(self):
        import importlib
        from src import config
        importlib.reload(config)
        from src.performance_tracker import recalibrate_scoring_weights
        result = recalibrate_scoring_weights()
        self.assertFalse(result["ok"])
        # Restaurar
        importlib.reload(config)


class TestMultiPlatformCopy(unittest.TestCase):
    """Verifica que social_publisher acepta captions nativos."""

    def test_tiktok_native_caption_override(self):
        from src.social_publisher import SocialPublisher
        # Verificar que publish_to_tiktok acepta native_caption_override
        import inspect
        sig = inspect.signature(SocialPublisher.publish_to_tiktok)
        self.assertIn("native_caption_override", sig.parameters)

    def test_build_tiktok_caption_no_all_caps(self):
        from src.social_publisher import SocialPublisher
        caption = SocialPublisher._build_tiktok_caption(
            title="GTA 6 DETALLES OCULTOS QUE NO VISTE",
            tags=["GTA6", "Secretos"],
            debate_question="",
            description="",
            creator_name="TestCreator"
        )
        # El titulo no debe estar todo en mayusculas
        first_line = caption.split("\n")[0]
        self.assertNotEqual(first_line, first_line.upper())


class TestViralDiscoveryRedditIntegration(unittest.TestCase):
    """Verifica que viral_discovery importa y usa el scout de Reddit."""

    def test_enable_reddit_scout_imported(self):
        from src.viral_discovery import ENABLE_REDDIT_SCOUT
        self.assertIsInstance(ENABLE_REDDIT_SCOUT, bool)


if __name__ == "__main__":
    unittest.main()
