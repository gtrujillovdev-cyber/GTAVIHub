import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

from PIL import Image


class TestYoutubeCoverFix(unittest.TestCase):
    def test_is_map_or_menu_frame_catches_port_gellhorn_map_and_allows_3d_gameplay(self):
        from src.visual_guards import is_map_or_menu_frame

        with tempfile.TemporaryDirectory() as td:
            td_p = Path(td)
            map_img = td_p / "port_gellhorn_map.jpg"
            # Simular barra oscura superior (JASON & LUCIA | MAP) + mapa pastel verde/marrón/cyan
            im_map = Image.new("RGB", (160, 90), (140, 175, 130))
            for y in range(7):
                for x in range(160):
                    im_map.putpixel((x, y), (35, 38, 45))
            im_map.save(map_img, "JPEG")
            self.assertTrue(is_map_or_menu_frame(map_img))

            gp_img = td_p / "gameplay_3d.jpg"
            im_gp = Image.new("RGB", (160, 90), (120, 75, 55))
            for y in range(25):
                for x in range(160):
                    im_gp.putpixel((x, y), (185, 150, 110))
            im_gp.save(gp_img, "JPEG")
            self.assertFalse(is_map_or_menu_frame(gp_img))

    def test_pollinations_crops_watermark_and_rejects_402_json(self):
        from src.thumbnail_generator import _generate_caspahz_bg_via_pollinations

        # 1. HTTP 402 JSON body -> must return None cleanly
        fake_402 = MagicMock(
            status_code=200,
            headers={"content-type": "application/json"},
            content=b'{"status":402,"error":"FREE_LIMIT"}',
        )
        with patch("requests.get", return_value=fake_402):
            self.assertIsNone(
                _generate_caspahz_bg_via_pollinations("Zorrusso gratis", "ZORRUSSO", "GRATIS", 1080, 1920)
            )

        # 2. Valid image with bright watermark strip in bottom 8% -> must crop out bottom strip
        raw_im = Image.new("RGB", (720, 1280), (15, 25, 45))
        for y in range(int(1280 * 0.93), 1280):
            for x in range(720):
                raw_im.putpixel((x, y), (255, 255, 255))
        buf = io.BytesIO()
        raw_im.save(buf, format="JPEG", quality=95)
        raw_bytes = buf.getvalue() + (b"\x00" * 16000)

        fake_ok = MagicMock(
            status_code=200,
            headers={"content-type": "image/jpeg"},
            content=raw_bytes,
        )
        with patch("requests.get", return_value=fake_ok):
            out = _generate_caspahz_bg_via_pollinations("Zorrusso azul", "ZORRUSSO", "GRATIS", 1080, 1920)
        self.assertIsNotNone(out)
        self.assertEqual(out.size, (1080, 1920))
        # Bottom edge of cropped/resized image must remain dark (watermark band removed)
        bottom_px = out.getpixel((540, 1910))
        self.assertLess(sum(bottom_px) / 3.0, 60.0)

    def test_render_caspahz_cover_preserves_full_model_name_and_blocks_offtopic_override(self):
        from src import thumbnail_generator

        with tempfile.TemporaryDirectory() as td:
            td_p = Path(td)
            fake_vid = td_p / "vid.mp4"
            fake_vid.write_bytes(b"0" * 100)
            out1 = td_p / "cov1.jpg"
            out2 = td_p / "cov2.jpg"
            probe_out = json.dumps({"streams": [{"width": 1080, "height": 1920}], "format": {"duration": "16.0"}})

            def _fake_bg(*args, **kwargs):
                return Image.new("RGB", (1080, 1920), (30, 50, 90))

            with patch.dict("os.environ", {"GEMINI_API_KEY": "", "ENABLE_GEMINI_IMAGE_COVER": "false", "ENABLE_POLLINATIONS_COVER": "true"}), \
                 patch("subprocess.run", return_value=MagicMock(returncode=0, stdout=probe_out)), \
                 patch.object(thumbnail_generator, "_generate_caspahz_bg_via_pollinations", side_effect=_fake_bg), \
                 patch("builtins.print") as mock_print:
                # 1. Full model name up to 18 chars preserved (no 67 TRANSGRESSO truncation)
                res1 = thumbnail_generator.render_caspahz_cover_image(
                    video_path=fake_vid,
                    output_cover_path=out1,
                    title_text="EL DEPORTIVO TRANSGRESSOR AZUL EN EL GARAJE OCULTO",
                    cover_line1_override="67 TRANSGRESSOR",
                    cover_line2_override="GRATIS",
                    force_vertical=True,
                )
                self.assertIsNotNone(res1)
                self.assertLessEqual(res1.stat().st_size, 1_800_000)
                printed_1 = " ".join(" ".join(str(a) for a in c.args) for c in mock_print.call_args_list)
                self.assertIn("67 TRANSGRESSOR / GRATIS", printed_1)

                mock_print.reset_mock()
                # 2. Off-topic hallucinated override ("SALUD MAXIMA" on a weapons/money title) is rejected
                res2 = thumbnail_generator.render_caspahz_cover_image(
                    video_path=fake_vid,
                    output_cover_path=out2,
                    title_text="LAS 4 ZONAS SECRETAS DE DINERO Y ARMAS EN GTA 6",
                    cover_line1_override="SALUD MÁXIMA",
                    cover_line2_override="SECRETO OCULTO",
                    force_vertical=True,
                )
                self.assertIsNotNone(res2)
                printed_2 = " ".join(" ".join(str(a) for a in c.args) for c in mock_print.call_args_list)
                self.assertNotIn("SALUD MÁXIMA", printed_2)
                self.assertIn("DINERO / RÁPIDO", printed_2)

    def test_plan_multi_beat_places_map_location_at_act3_outside_oar2_zone(self):
        from src.guide_story_compiler import plan_multi_beat_guide

        mock_resp = MagicMock()
        # Simulate Gemini returning old order (map_location at index 1); compiler must swap to index 2
        mock_resp.text = json.dumps({
            "has_facecam": False,
            "has_burned_english_subs": False,
            "is_gta6_gameplay": True,
            "short_title_es": "ZORRUSSO GRATIS EN LEONIDA",
            "cover_line1": "ZORRUSSO",
            "cover_line2": "GRATIS",
            "beats": [
                {"act": "reward_hook", "start_sec": 2.0, "end_sec": 5.2, "narration_es": "Consigue el Zorrusso gratis."},
                {"act": "map_location", "start_sec": 10.0, "end_sec": 12.4, "narration_es": "Ve a este punto en Vice-Dale."},
                {"act": "action_steps", "start_sec": 15.0, "end_sec": 21.0, "narration_es": "Entra al garaje oeste."},
                {"act": "claim_payoff", "start_sec": 25.0, "end_sec": 30.0, "narration_es": "Suscríbete para más secretos."},
            ],
        })
        with patch.dict("os.environ", {"GEMINI_API_KEY": "test-key"}), \
             patch("src.guide_story_compiler.get_gemini_client", return_value=MagicMock()), \
             patch("src.guide_story_compiler.generate_content_with_retry", return_value=mock_resp):
            plan = plan_multi_beat_guide("Zorrusso Guide", 90.0, [], [], source_video=None, profile="short")

        self.assertIsNotNone(plan)
        acts = [b["act"] for b in plan["beats"]]
        self.assertEqual(acts, ["reward_hook", "action_steps", "map_location", "claim_payoff"])

    def test_upload_to_youtube_waits_for_processing_succeeded_before_thumbnails_set(self):
        from src import uploader

        with tempfile.TemporaryDirectory() as td:
            td_p = Path(td)
            vid_p = td_p / "short.mp4"
            thumb_p = td_p / "cover.jpg"
            vid_p.write_bytes(b"video")
            thumb_p.write_bytes(b"jpg")

            call_order = []
            mock_yt = MagicMock()
            mock_yt.channels.return_value.list.return_value.execute.return_value = {
                "items": [{"id": "UC_EXTRA", "snippet": {"customUrl": "@gtavihubextra", "title": "GTA VI Hub Extra"}}]
            }
            mock_insert_req = MagicMock()
            mock_insert_req.next_chunk.side_effect = lambda: (call_order.append("insert_done") or None, {"id": "vid_ok_99"})
            mock_yt.videos.return_value.insert.return_value = mock_insert_req

            proc_statuses = [
                {"items": [{"processingDetails": {"processingStatus": "processing"}}]},
                {"items": [{"processingDetails": {"processingStatus": "succeeded"}}]},
            ]

            def _proc_exec():
                call_order.append("poll_processing")
                return proc_statuses.pop(0)

            mock_yt.videos.return_value.list.return_value.execute.side_effect = _proc_exec
            mock_yt.thumbnails.return_value.set.return_value.execute.side_effect = lambda: call_order.append("thumbnails_set") or {}

            with patch.object(uploader, "get_authenticated_youtube_service", return_value=mock_yt), \
                 patch.object(uploader, "_is_youtube_upload_blocked_by_cooldown", return_value=(False, "")), \
                 patch.object(uploader, "_record_youtube_upload"), \
                 patch("time.sleep") as mock_sleep:
                res_id = uploader.upload_to_youtube(
                    video_path=vid_p,
                    title="ZORRUSSO GRATIS",
                    description="Desc",
                    privacy_status="public",
                    is_short=True,
                    thumbnail_path=thumb_p,
                )

            self.assertEqual(res_id, "vid_ok_99")
            self.assertEqual(call_order, ["insert_done", "poll_processing", "poll_processing", "thumbnails_set"])
            mock_sleep.assert_called_once_with(5)
            mock_yt.thumbnails.return_value.set.assert_called_once()


if __name__ == "__main__":
    unittest.main()
