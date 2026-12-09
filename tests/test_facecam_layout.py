import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from src import facecam_layout as fl


class TestParse(unittest.TestCase):
    def test_parses_json_inside_prose_and_validates(self):
        txt = 'Sure: {"facecam": {"x": 0.75, "y": 0.05, "w": 0.22, "h": 0.25}, "burned_captions": {"y_top": 0.8, "y_bottom": 0.92}}'
        out = fl.parse_layout_json(txt)
        self.assertAlmostEqual(out["facecam"]["x"], 0.75)
        self.assertEqual(out["burned_captions"]["y_top"], 0.8)

    def test_rejects_implausible_boxes(self):
        self.assertIsNone(fl.parse_layout_json('{"facecam": {"x": 0, "y": 0, "w": 1, "h": 1}}')["facecam"])
        self.assertIsNone(fl.parse_layout_json('{"facecam": null}')["facecam"])
        self.assertIsNone(fl.parse_layout_json("no json")["facecam"])


class TestGeometry(unittest.TestCase):
    def test_cam_top_right_game_avoids_cam_and_captions(self):
        layout = {"facecam": {"x": 0.75, "y": 0.05, "w": 0.22, "h": 0.25},
                  "burned_captions": {"y_top": 0.82, "y_bottom": 0.95}}
        g = fl.compute_stack_geometry(1920, 1080, layout)
        self.assertEqual(g["cam_out_h"] + g["game_out_h"], 1920)
        self.assertTrue(fl.MIN_CAM_H <= g["cam_out_h"] <= fl.MAX_CAM_H)
        # el juego no incluye la banda de subtítulos (y >= 0.82*1080)
        self.assertLessEqual(g["game_y"] + g["game_h"], int(0.82 * 1080) + 2)
        # ni se solapa con la webcam en horizontal
        self.assertLessEqual(g["game_x"] + g["game_w"], g["cam_x"])
        for k, v in g.items():
            if k != "has_burned_captions":
                self.assertEqual(v % 2, 0, k)

    def test_no_facecam_returns_none(self):
        self.assertIsNone(fl.compute_stack_geometry(1920, 1080, {"facecam": None}))


class TestRender(unittest.TestCase):
    def test_builds_1080x1920_with_audio(self):
        with tempfile.TemporaryDirectory() as td:
            src = Path(td) / "src.mp4"
            subprocess.run(["ffmpeg", "-y", "-f", "lavfi", "-i", "testsrc=s=1280x720:d=2", "-f", "lavfi",
                            "-i", "sine=d=2", "-c:v", "mpeg4", "-c:a", "aac", "-shortest", str(src)],
                           capture_output=True, check=True)
            out = Path(td) / "out.mp4"
            layout = {"facecam": {"x": 0.02, "y": 0.6, "w": 0.25, "h": 0.35}, "burned_captions": None}
            with mock.patch.object(fl, "FFMPEG_VIDEO_CODEC", "mpeg4"):
                g = fl.build_stacked_vertical(src, out, "roier", layout)
            self.assertIsNotNone(g)
            self.assertEqual(fl._probe_size(out), (1080, 1920))
            streams = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "stream=codec_type",
                                      "-of", "csv=p=0", str(out)], capture_output=True, text=True).stdout
            self.assertIn("audio", streams)


if __name__ == "__main__":
    unittest.main()


class TestBox2dAndMerge(unittest.TestCase):
    def test_accepts_gemini_box_2d(self):
        out = fl.parse_layout_json('{"facecam": {"box_2d": [7, 6, 339, 210]}, "burned_captions": {"y_top": 0.893, "y_bottom": 0.978}}')
        self.assertAlmostEqual(out["facecam"]["x"], 0.006)
        self.assertAlmostEqual(out["facecam"]["h"], 0.332)
        self.assertAlmostEqual(out["burned_captions"]["y_top"], 0.893)

    def test_merge_majority_and_median(self):
        a = {"facecam": {"x": 0.7, "y": 0.0, "w": 0.2, "h": 0.3}, "burned_captions": None}
        b = {"facecam": {"x": 0.8, "y": 0.0, "w": 0.2, "h": 0.3}, "burned_captions": None}
        c = {"facecam": None, "burned_captions": None}
        m = fl.merge_layouts([a, b, c])
        self.assertAlmostEqual(m["facecam"]["x"], 0.75)
        self.assertIsNone(fl.merge_layouts([a, c, c])["facecam"])
