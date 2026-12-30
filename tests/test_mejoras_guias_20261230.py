"""Mejoras guías 30 dic 2026: voz Jorge +15%, cierre de serie, miniatura=título,
comentario automático en cada publicación con log honesto y métricas sin duplicar."""
import inspect
import os
import unittest
from unittest.mock import patch


class TestVozGuias(unittest.TestCase):
    def test_default_voz_jorge_y_ritmo_15(self):
        # Sin TTS_RATE/DEFAULT_TTS_VOICE en el entorno, el default es Jorge +15%.
        with patch.dict(os.environ, {}, clear=False):
            os.environ.pop("TTS_RATE", None)
            os.environ.pop("DEFAULT_TTS_VOICE", None)
            import importlib
            from src import config
            importlib.reload(config)
            self.assertEqual(config.DEFAULT_TTS_VOICE, "es-MX-JorgeNeural")
            self.assertEqual(config.DEFAULT_TTS_RATE, "+15%")

    def test_sin_defaults_de_ritmo_sueltos(self):
        from src import dubber, guide_story_compiler
        for mod in (dubber, guide_story_compiler):
            src = inspect.getsource(mod)
            self.assertNotIn('os.getenv("TTS_RATE"', src, mod.__name__)
            self.assertIn("DEFAULT_TTS_RATE", src, mod.__name__)


class TestCierreSerie(unittest.TestCase):
    def test_anade_cierre_si_falta(self):
        from src.guide_story_compiler import ensure_series_closing, SERIES_CLOSING
        beats = [{"act": "reward_hook", "narration_es": "Mira este coche."},
                 {"act": "claim_payoff", "narration_es": "Ya es tuyo"}]
        out = ensure_series_closing(beats)
        self.assertTrue(out[-1]["narration_es"].endswith(SERIES_CLOSING))
        self.assertNotIn("Suscríbete", out[0]["narration_es"])

    def test_no_duplica_si_ya_hay_cta(self):
        from src.guide_story_compiler import ensure_series_closing
        beats = [{"act": "claim_payoff", "narration_es": "Suscríbete para el próximo secreto."}]
        out = ensure_series_closing(beats)
        self.assertEqual(out[-1]["narration_es"], "Suscríbete para el próximo secreto.")


class TestComentarioAutomatico(unittest.TestCase):
    def test_cada_publicacion_y_log_honesto(self):
        from src import uploader
        src = inspect.getsource(uploader)
        # Ya no alterna 1 de cada 2 en la ruta de subida.
        self.assertNotIn("apply_boost = auto_engage_enabled and should_toggle_engagement_boost()", src)
        self.assertIn("apply_boost = auto_engage_enabled", src)
        # Log honesto: insertado, no fijado.
        self.assertIn("la API no lo fija", src)
        self.assertNotIn("Comentario fijado de llamada a la acción publicado", src)


class TestMiniaturaTitulo(unittest.TestCase):
    def test_override_debe_estar_entero_en_el_titulo(self):
        from src import thumbnail_generator
        src = inspect.getsource(thumbnail_generator.render_caspahz_cover_image)
        self.assertIn("all(tok in title_blob_low for tok in ov_tokens)", src)
        self.assertNotIn("ov1_matches_topic", src)


class TestMetricasSinDuplicar(unittest.TestCase):
    def test_registro_al_publicar_existe(self):
        from src import performance_tracker, pipeline
        self.assertTrue(callable(performance_tracker.record_published_video))
        self.assertIn("record_published_video", inspect.getsource(pipeline))


if __name__ == "__main__":
    unittest.main()
