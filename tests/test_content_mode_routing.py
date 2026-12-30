"""Parrilla combinada (Gabriel, 12 dic 2026): modo por candidato."""
import unittest

from src.clipper_policy import resolve_content_mode


class TestResolveContentMode(unittest.TestCase):
    def test_combined_twitch_es_clipero(self):
        self.assertEqual(resolve_content_mode(
            "https://www.twitch.tv/alguien/clip/abc", "alguien",
            global_mode="combined"), "clipper")

    def test_combined_youtube_es_guia(self):
        self.assertEqual(resolve_content_mode(
            "https://www.youtube.com/watch?v=abc", "CanalGuias",
            global_mode="combined"), "guide")

    def test_global_clipper_fuerza_clipero(self):
        self.assertEqual(resolve_content_mode(
            "https://www.youtube.com/watch?v=abc", "CanalGuias",
            global_mode="clipper"), "clipper")

    def test_global_guide_fuerza_guia(self):
        self.assertEqual(resolve_content_mode(
            "https://www.twitch.tv/alguien/clip/abc", "alguien",
            global_mode="guide"), "guide")

    def test_requested_manda_sobre_global(self):
        self.assertEqual(resolve_content_mode(
            "https://www.twitch.tv/alguien/clip/abc", "alguien",
            requested="guide", global_mode="combined"), "guide")
        self.assertEqual(resolve_content_mode(
            "https://www.youtube.com/watch?v=abc", "CanalGuias",
            requested="clipper", global_mode="combined"), "clipper")


if __name__ == "__main__":
    unittest.main()
