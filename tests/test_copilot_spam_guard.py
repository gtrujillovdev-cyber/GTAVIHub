import json
import tempfile
import time
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from unittest.mock import patch

import src.copilot as copilot


class TestCopilotSpamGuard(unittest.TestCase):
    def test_upload_failed_is_skipped_by_auto_approve(self):
        with tempfile.TemporaryDirectory() as tmp:
            pending_dir = Path(tmp)
            stale_time = (datetime.now() - timedelta(minutes=60)).isoformat()
            item = {
                "video_id": "fail_vid_1",
                "status": "upload_failed",
                "staged_at": stale_time,
                "awaiting_human_voice": False,
            }
            (pending_dir / "fail_vid_1.json").write_text(json.dumps(item), encoding="utf-8")

            with patch.object(copilot, "PENDING_DIR", pending_dir), \
                 patch.object(copilot, "COPILOT_AUTO_APPROVE_ENABLED", True), \
                 patch.object(copilot, "approve_and_publish_video") as mock_pub:
                res = copilot.check_and_auto_approve_expired_videos(timeout_minutes=10)
                self.assertEqual(res, [])
                mock_pub.assert_not_called()

    def test_auto_approve_lock_prevents_concurrent_runs(self):
        with patch.object(copilot, "COPILOT_AUTO_APPROVE_ENABLED", True), \
             patch.object(copilot, "get_all_pending_videos") as mock_pending:
            acquired = copilot._AUTO_APPROVE_LOCK.acquire(blocking=False)
            self.assertTrue(acquired)
            try:
                res = copilot.check_and_auto_approve_expired_videos(timeout_minutes=10)
                self.assertEqual(res, [])
                mock_pending.assert_not_called()
            finally:
                copilot._AUTO_APPROVE_LOCK.release()

    def test_cooldown_sets_retry_after_to_real_wait_minutes(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            pending_dir = tmp_path / "pending"
            pending_dir.mkdir()
            fake_mp4 = tmp_path / "clip.mp4"
            fake_mp4.write_bytes(b"0" * 1024)
            item = {
                "video_id": "cool_vid_1",
                "status": "staged_copilot",
                "output_video": str(fake_mp4),
                "metadata": {"title": "Test", "allowed_platforms": ["tiktok"]},
                "publish_all": True,
                "staged_at": datetime.now().isoformat(),
            }
            (pending_dir / "cool_vid_1.json").write_text(json.dumps(item), encoding="utf-8")

            class _FakePublisher:
                def __init__(self, *a, **kw):
                    pass

                def publish_all(self, *a, **kw):
                    return {
                        "tiktok": "En cooldown (Cooldown anti-saturación TikTok activo: última subida hace 150m (<240m, esperar 90m).)"
                    }

            before = time.time()
            with patch.object(copilot, "PENDING_DIR", pending_dir), \
                 patch("src.social_publisher.SocialPublisher", _FakePublisher):
                res = copilot.approve_and_publish_video("cool_vid_1")
                self.assertIsNone(res)

            updated = json.loads((pending_dir / "cool_vid_1.json").read_text(encoding="utf-8"))
            self.assertEqual(updated["status"], "staged_copilot")
            # Debe esperar al menos 90 + 2 = 92 minutos
            self.assertGreaterEqual(updated["retry_after"] - before, 91 * 60)


if __name__ == "__main__":
    unittest.main()
