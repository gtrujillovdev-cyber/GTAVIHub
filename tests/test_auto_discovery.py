import unittest
import json
import tempfile
import shutil
from pathlib import Path
from unittest.mock import patch

import src.channels as channels_mod
from src.channels import (
    auto_register_source_from_metadata,
    get_discovered_sources_report,
)

class TestAutoDiscovery(unittest.TestCase):
    """Trabaja sobre copias temporales: nunca toca config/channels.json ni data/ reales."""

    def setUp(self):
        self.tmp_dir = Path(tempfile.mkdtemp(prefix="gtavi_autodisc_"))
        self.channels_file = self.tmp_dir / "channels.json"
        self.discovered_file = self.tmp_dir / "discovered_channels.json"
        self.channels_file.write_text(json.dumps({"channels": [], "search_queries": []}), encoding="utf-8")
        self.discovered_file.write_text(json.dumps({}), encoding="utf-8")

        self._patchers = [
            patch.object(channels_mod, "CHANNELS_FILE", self.channels_file),
            patch.object(channels_mod, "DISCOVERED_CHANNELS_FILE", self.discovered_file),
        ]
        for p in self._patchers:
            p.start()

    def tearDown(self):
        for p in self._patchers:
            p.stop()
        shutil.rmtree(self.tmp_dir, ignore_errors=True)

    def test_auto_register_new_source(self):
        mock_meta = {
            "id": "abc12345",
            "title": "GTA 6 Nuevos Detalles de Gráficos RAGE 9",
            "uploader": "CanalPruebaGTA",
            "platform": "YouTube",
            "channel_url": "https://www.youtube.com/@CanalPruebaGTA",
            "uploader_url": "https://www.youtube.com/@CanalPruebaGTA",
            "url": "https://youtube.com/shorts/abc12345",
            "strategy": {
                "archetype": "Listicle de Detalles & Curiosidades",
                "recommended_opt": "short",
                "badge": "⚡ Short Hormozi"
            }
        }

        res = auto_register_source_from_metadata(mock_meta)
        self.assertTrue(res["success"])
        self.assertTrue(res["is_new"])
        self.assertEqual(res["uploader"], "CanalPruebaGTA")
        self.assertEqual(res["occurrences"], 1)

        # Check discovered_channels.json
        with open(self.discovered_file, "r", encoding="utf-8") as f:
            disc = json.load(f)
        self.assertTrue(any("CanalPruebaGTA" in k or v.get("name") == "CanalPruebaGTA" for k, v in disc.items()))

        # Check channels.json
        with open(self.channels_file, "r", encoding="utf-8") as f:
            cfg = json.load(f)
        self.assertTrue(any(c["name"].startswith("CanalPruebaGTA") for c in cfg.get("channels", [])))

    def test_auto_register_existing_source_increments(self):
        mock_meta = {
            "id": "clip_1",
            "title": "Clip 1 GTA 6",
            "uploader": "CreadorRecurrente",
            "platform": "YouTube",
            "channel_url": "https://www.youtube.com/@CreadorRecurrente/shorts",
            "strategy": {"archetype": "Comparativa Gráfica en Loop", "recommended_opt": "gameplay"}
        }

        # First ingestion
        res1 = auto_register_source_from_metadata(mock_meta)
        self.assertTrue(res1["is_new"])
        self.assertEqual(res1["occurrences"], 1)

        # Second ingestion with new title
        mock_meta["id"] = "clip_2"
        mock_meta["title"] = "Clip 2 GTA 6"
        res2 = auto_register_source_from_metadata(mock_meta)
        self.assertFalse(res2["is_new"])
        self.assertEqual(res2["occurrences"], 2)

        # Check sample titles
        with open(self.discovered_file, "r", encoding="utf-8") as f:
            disc = json.load(f)
        found = next((v for v in disc.values() if v.get("name") == "CreadorRecurrente"), None)
        self.assertIsNotNone(found)
        self.assertIn("Clip 2 GTA 6", found["sample_titles"])
        self.assertIn("Clip 1 GTA 6", found["sample_titles"])

    def test_ignore_generic_uploader(self):
        mock_meta = {
            "id": "gen_1",
            "title": "GTA 6 Video",
            "uploader": "Comunidad GTA 6",
            "platform": "YouTube"
        }
        res = auto_register_source_from_metadata(mock_meta)
        self.assertFalse(res["success"])
        self.assertEqual(res["status"], "ignored")

    def test_get_discovered_sources_report(self):
        mock_meta = {
            "id": "rep_1",
            "title": "GTA 6 Report",
            "uploader": "ReporteroLeonida",
            "platform": "YouTube",
            "strategy": {"archetype": "Noticias & Novedades"}
        }
        auto_register_source_from_metadata(mock_meta)
        report = get_discovered_sources_report()
        self.assertIn("MOTOR DE APRENDIZAJE", report)
        self.assertIn("ReporteroLeonida", report)

if __name__ == "__main__":
    unittest.main()
