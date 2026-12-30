"""Fase 0 TikTok (12 dic 2026): la facecam es el formato Clipero, no un defecto.

Regresión del caso DjMaRiiO (11 dic 19:30): el pipeline construyó el layout
con facecam y el quality gate heredado rechazó el clip por detectarla.
"""
import unittest

from src.quality_gate import _visual_rejection_reasons


class TestFacecamPorModo(unittest.TestCase):
    def test_clipero_permite_facecam(self):
        self.assertEqual(
            _visual_rejection_reasons(True, False, True, allow_facecam=True), [])

    def test_guias_rechaza_facecam(self):
        reasons = _visual_rejection_reasons(True, False, True, allow_facecam=False)
        self.assertEqual(len(reasons), 1)
        self.assertIn("facecam", reasons[0])

    def test_clipero_sigue_rechazando_subs_en_ingles(self):
        reasons = _visual_rejection_reasons(True, True, True, allow_facecam=True)
        self.assertEqual(len(reasons), 1)
        self.assertIn("inglés", reasons[0])

    def test_clipero_sigue_rechazando_no_gta6(self):
        reasons = _visual_rejection_reasons(True, False, False, allow_facecam=True)
        self.assertEqual(len(reasons), 1)
        self.assertIn("NO-GTA6", reasons[0])

    def test_sin_facecam_limpio_en_ambos_modos(self):
        for allow in (True, False):
            self.assertEqual(
                _visual_rejection_reasons(False, False, True, allow_facecam=allow), [])


if __name__ == "__main__":
    unittest.main()
