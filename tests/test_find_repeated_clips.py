import importlib.util
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

_SPEC = importlib.util.spec_from_file_location(
    "find_repeated_clips",
    Path(__file__).resolve().parent.parent / "scripts" / "find_repeated_clips.py",
)
frc = importlib.util.module_from_spec(_SPEC)
sys.modules[_SPEC.name] = frc
_SPEC.loader.exec_module(frc)


def _write(d: Path, name: str, data) -> None:
    (d / name).write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")


class TestFindRepeatedClips(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.d = Path(self._tmp.name)

    def tearDown(self):
        self._tmp.cleanup()

    def _snapshot(self):
        return {p.name: (p.stat().st_mtime_ns, p.read_bytes()) for p in self.d.iterdir()}

    def test_detects_repeats_per_platform_and_merges_same_upload(self):
        _write(self.d, "processed.json", [
            {"id": "SRC1", "title": "Coche gratis secreto en GTA 6", "url": "https://youtube.com/watch?v=SRC1",
             "status": "published_via_copilot", "approved_at": "2026-12-01T11:00:00",
             "youtube_uploaded_url": "https://youtu.be/AAA111",
             "multiplatform": {"youtube": "https://youtu.be/AAA111",
                               "tiktok": "https://www.tiktok.com/@x/video/111"}},
            # mismo vídeo de origen re-descargado con otro id
            {"id": "SRC1_v2", "title": "Coche gratis secreto en GTA 6", "url": "https://youtube.com/watch?v=SRC1",
             "status": "completed", "date": "2026-12-05T18:00:00",
             "youtube_uploaded_url": "https://youtu.be/BBB222",
             "multiplatform": {"youtube": "https://youtu.be/BBB222",
                               "tiktok": "https://www.tiktok.com/@x/video/222",
                               "instagram": "https://www.instagram.com/reel/abc/"}},
            # clip único: no debe salir
            {"id": "SRC9", "title": "Arma oculta en Vice City", "status": "completed",
             "date": "2026-12-03T14:30:00", "youtube_uploaded_url": "https://youtu.be/ZZZ999"},
            # rechazado: se ignora
            {"id": "SRC1_v3", "title": "Coche gratis secreto en GTA 6", "status": "rejected",
             "date": "2026-12-06T10:00:00"},
        ])
        # misma subida que la primera de YouTube vista en telemetría (no debe contar doble)
        _write(self.d, "performance_records.json", [
            {"video_id": "SRC1", "title": "Coche GRATIS en GTA 6", "original_title": "Coche gratis secreto en GTA 6",
             "youtube_url": "https://youtu.be/AAA111", "tiktok_url": "https://www.tiktok.com/@x/video/111",
             "published_at": "2026-12-01T11:02:00"},
        ])
        _write(self.d, "upload_cooldown.json", [
            {"video_id": "AAA111", "title": "Coche GRATIS en GTA 6", "uploaded_at": "2026-12-01T11:01:00"},
        ])
        _write(self.d, "tiktok_cooldown.json", [
            {"title": "Coche GRATIS en GTA 6", "uploaded_at": "2026-12-01T11:05:00"},
            # tercera subida a TikTok solo visible en el cooldown
            {"title": "Coche GRATIS en GTA 6", "uploaded_at": "2026-12-08T21:00:00"},
        ])
        before = self._snapshot()

        report = frc.find_repeats(self.d)

        self.assertEqual(before, self._snapshot(), "el script no debe modificar los datos")
        self.assertEqual(len(report["youtube"]), 1)
        self.assertEqual(report["youtube"][0]["times"], 2)
        self.assertEqual(
            [p["date"] for p in report["youtube"][0]["publications"]],
            ["2026-12-01 11:00", "2026-12-05 18:00"],
        )
        self.assertEqual(report["tiktok"][0]["times"], 3)
        self.assertNotIn("instagram", report)  # solo 1 publicación en Instagram

    def test_empty_or_missing_files(self):
        self.assertEqual(frc.find_repeats(self.d), {})
        (self.d / "processed.json").write_text("{corrupto", encoding="utf-8")
        self.assertEqual(frc.find_repeats(self.d), {})

    def test_cli_runs(self):
        _write(self.d, "processed.json", [])
        with open(os.devnull, "w") as devnull:
            import contextlib
            with contextlib.redirect_stdout(devnull):
                self.assertEqual(frc.main(["--data-dir", str(self.d)]), 0)
                self.assertEqual(frc.main(["--data-dir", str(self.d), "--json"]), 0)


if __name__ == "__main__":
    unittest.main()
