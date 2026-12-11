"""Tests de seed, prompt con variación y deduplicación de portadas IA.

Sin red: la descarga de Pollinations se mockea. El registro de hashes
apunta a un directorio temporal, nunca al data/ real.
"""
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from PIL import Image

import src.thumbnail_generator as tg
from src.thumbnail_generator import (
    _build_pollinations_prompt,
    _cover_seed,
    _dhash_image,
    _generate_caspahz_bg_via_pollinations,
    _hamming_distance,
    _is_duplicate_cover,
    _load_cover_hashes,
    _record_cover_hash,
)


def _gradient_image(reverse=False):
    img = Image.new("L", (90, 160))
    px = img.load()
    for y in range(160):
        for x in range(90):
            value = int(255 * x / 89)
            px[x, y] = 255 - value if reverse else value
    return img.convert("RGB")


class TestCoverSeed(unittest.TestCase):
    def test_seed_stable_for_same_video(self):
        a = _cover_seed("Pfister Comet S2 gratis", "COMET S2", "GRATIS")
        b = _cover_seed("Pfister Comet S2 gratis", "COMET S2", "GRATIS")
        self.assertEqual(a, b)

    def test_seed_differs_between_videos(self):
        a = _cover_seed("Bravado Banshee exclusivo", "BANSHEE", "GRATIS")
        b = _cover_seed("Pfister Comet S2 gratis", "COMET S2", "GRATIS")
        self.assertNotEqual(a, b)

    def test_seed_differs_per_attempt(self):
        a = _cover_seed("Pfister Comet S2 gratis", "COMET S2", "GRATIS", attempt=0)
        b = _cover_seed("Pfister Comet S2 gratis", "COMET S2", "GRATIS", attempt=1)
        self.assertNotEqual(a, b)


class TestPollinationsPrompt(unittest.TestCase):
    def test_default_prompt_differs_between_cars(self):
        seed_a = _cover_seed("Bravado Banshee exclusivo", "BANSHEE", "GRATIS")
        seed_b = _cover_seed("Pfister Comet S2 gratis", "COMET S2", "GRATIS")
        prompt_a = _build_pollinations_prompt(
            "Bravado Banshee exclusivo", "BANSHEE", "GRATIS", seed=seed_a
        )
        prompt_b = _build_pollinations_prompt(
            "Pfister Comet S2 gratis", "COMET S2", "GRATIS", seed=seed_b
        )
        self.assertNotEqual(prompt_a, prompt_b)
        self.assertIn("Banshee", prompt_a)
        self.assertIn("Comet S2", prompt_b)


class TestDHashDedup(unittest.TestCase):
    def test_dhash_identical_for_same_image(self):
        img = _gradient_image()
        self.assertEqual(_hamming_distance(_dhash_image(img), _dhash_image(img.copy())), 0)

    def test_dhash_differs_for_different_images(self):
        a = _dhash_image(_gradient_image())
        b = _dhash_image(_gradient_image(reverse=True))
        self.assertGreater(_hamming_distance(a, b), tg.COVER_DEDUP_MAX_HAMMING)
        self.assertFalse(_is_duplicate_cover(b, [a]))

    def test_duplicate_detected_within_threshold(self):
        img = _gradient_image()
        self.assertTrue(_is_duplicate_cover(_dhash_image(img), [_dhash_image(img)]))

    def test_corrupt_registry_does_not_break(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "cover_hashes.json"
            path.write_text("{esto no es json", encoding="utf-8")
            self.assertEqual(_load_cover_hashes(path), [])
            _record_cover_hash(12345, path=path)
            self.assertEqual(_load_cover_hashes(path), [12345])

    def test_registry_keeps_only_last_50(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "cover_hashes.json"
            for i in range(60):
                _record_cover_hash(i, path=path)
            hashes = _load_cover_hashes(path)
            self.assertEqual(len(hashes), 50)
            self.assertEqual(hashes[0], 10)


class TestGenerateWithDedup(unittest.TestCase):
    def test_repeated_background_is_rejected(self):
        img = _gradient_image()
        with tempfile.TemporaryDirectory() as tmp:
            registry = Path(tmp) / "cover_hashes.json"
            _record_cover_hash(_dhash_image(img), path=registry)
            urls = []

            def fake_fetch(url, target_w, target_h):
                urls.append(url)
                return img.copy()

            with patch.object(tg, "_cover_hashes_path", return_value=registry), \
                    patch.object(tg, "_fetch_pollinations_image", side_effect=fake_fetch):
                result = _generate_caspahz_bg_via_pollinations(
                    "Pfister Comet S2 gratis", "COMET S2", "GRATIS", 720, 1280
                )
            self.assertIsNone(result)
            self.assertEqual(len(urls), tg.COVER_DEDUP_ATTEMPTS)
            seeds = [u.split("seed=")[1] for u in urls]
            self.assertEqual(len(set(seeds)), tg.COVER_DEDUP_ATTEMPTS)

    def test_new_background_is_accepted_and_recorded(self):
        img = _gradient_image()
        with tempfile.TemporaryDirectory() as tmp:
            registry = Path(tmp) / "cover_hashes.json"
            with patch.object(tg, "_cover_hashes_path", return_value=registry), \
                    patch.object(tg, "_fetch_pollinations_image", return_value=img.copy()):
                result = _generate_caspahz_bg_via_pollinations(
                    "Bravado Banshee exclusivo", "BANSHEE", "GRATIS", 720, 1280
                )
            self.assertIsNotNone(result)
            self.assertEqual(_load_cover_hashes(registry), [_dhash_image(img)])


if __name__ == "__main__":
    unittest.main()
