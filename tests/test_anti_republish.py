import os
import unittest
from unittest import mock

from src.channels import (
    _extract_subject_tokens,
    exclude_already_published,
    filter_repetitive_candidates,
    load_published_fingerprints,
    published_platforms_for_candidate,
)

ALL_ON = {
    "MAX_DAILY_UPLOADS_YOUTUBE": "2",
    "MAX_DAILY_UPLOADS_TIKTOK": "2",
    "ENABLE_INSTAGRAM": "false",
    "MAX_DAILY_UPLOADS_X": "0",
}

HISTORY = [
    {
        "id": "-mzJSlSHK-A",
        "title": "GTA 6 Free Hidden Bugatti Divo Location Guide",
        "youtube_title": "Cómo conseguir este Bugatti Divo gratis en GTA 6 🏎️",
        "status": "published_via_copilot",
        "uploaded_youtube_id": "AbCdEfGhIjK",
        "multiplatform": {"youtube": "https://youtu.be/AbCdEfGhIjK", "tiktok": "https://www.tiktok.com/@x/video/1"},
    },
    {
        "id": "2124937168854437888",
        "title": "Zyro - HOW TO GET THE BEST EXOTIC CAR (Emerus) IN GTA 6!",
        "youtube_title": "Cómo conseguir este supercoche Emerus gratis en GTA 6",
        "status": "completed",
        "youtube_uploaded_url": "https://youtu.be/ZzZzZzZzZzZ",
        "multiplatform": {"youtube": "https://youtu.be/ZzZzZzZzZzZ", "tiktok": "⏳ cooldown"},
    },
    {
        "id": "staged1",
        "title": "GTA 6 Free Pegassi Zentorno Location",
        "status": "staged_copilot",
    },
]


@mock.patch.dict(os.environ, ALL_ON)
class TestAntiRepublish(unittest.TestCase):
    def setUp(self):
        self.fps = load_published_fingerprints(processed_entries=HISTORY, performance_records=[])

    def test_subject_tokens_ignore_guide_words(self):
        self.assertEqual(_extract_subject_tokens("How to get the Bugatti Divo for FREE in GTA 6 (Secret Location)"), {"bugatti", "divo"})
        self.assertEqual(_extract_subject_tokens("GTA 6 - Bugatti Divo gratis: ubicación secreta"), {"bugatti", "divo"})

    def test_same_reward_other_creator_blocked_everywhere_published(self):
        for title in (
            "How to get the Bugatti Divo for FREE in GTA 6 (Secret Location)",
            "GTA 6 - Bugatti Divo gratis: ubicación secreta",
        ):
            res = exclude_already_published([{"id": "new1", "title": title, "score": 90}], self.fps)
            self.assertEqual(res, [], title)

    def test_partial_publication_keeps_only_missing_platforms(self):
        # Emerus salió solo en YouTube (TikTok estaba en cooldown) → otro vídeo de Emerus solo puede ir a TikTok
        cand = {"id": "new2", "title": "GTA 6 Emerus secret spawn location", "score": 80}
        res = exclude_already_published([cand], self.fps)
        self.assertEqual(len(res), 1)
        self.assertEqual(res[0]["allowed_platforms"], ["tiktok", "instagram", "x"])
        self.assertEqual(res[0]["published_on"], ["youtube"])
        self.assertNotIn("block_instagram", res[0])
        self.assertEqual(cand.get("allowed_platforms"), None)  # no muta el original

    def test_partial_publication_dropped_if_no_active_platform_left(self):
        with mock.patch.dict(os.environ, {"MAX_DAILY_UPLOADS_TIKTOK": "0"}):
            res = exclude_already_published([{"id": "new3", "title": "Emerus GTA 6 free", "score": 80}], self.fps)
        self.assertEqual(res, [])

    def test_source_reached_via_youtube_url_is_matched(self):
        cand = {"id": "tweet999", "url": "https://www.youtube.com/watch?v=-mzJSlSHK-A", "title": "Something else"}
        self.assertIn("youtube", published_platforms_for_candidate(cand, self.fps))

    def test_new_reward_untouched(self):
        cand = {"id": "new4", "title": "GTA 6 Free Grotti Cheetah Classic Location", "score": 70}
        res = exclude_already_published([cand], self.fps)
        self.assertEqual(res, [cand])

    def test_staged_not_published_does_not_block(self):
        cand = {"id": "new5", "title": "Pegassi Zentorno for free in GTA 6", "score": 70}
        self.assertEqual(exclude_already_published([cand], self.fps), [cand])

    def test_legacy_entry_without_platform_info_blocks_all(self):
        legacy = [{"id": "old", "title": "GTA 6 Hidden Shark Card Glitch Pelican Key", "status": "completed"}]
        fps = load_published_fingerprints(processed_entries=legacy, performance_records=[])
        self.assertEqual(exclude_already_published([{"id": "n", "title": "Pelican key location GTA 6"}], fps), [])

    def test_performance_records_count_as_published(self):
        recs = [{"video_id": "ownYT000001", "youtube_video_id": "ownYT000001", "tiktok_video_id": "7",
                 "title": "Cómo conseguir el Ocelot Pariah gratis en GTA 6"}]
        fps = load_published_fingerprints(processed_entries=[], performance_records=recs)
        self.assertEqual(exclude_already_published([{"id": "n", "title": "GTA 6 Ocelot Pariah location"}], fps), [])

    def test_filter_repetitive_candidates_uses_full_history(self):
        # 50 entradas de relleno: el Bugatti queda fuera de la ventana de 40 del filtro temático
        filler = [{"id": f"f{i}", "title": f"Filler topic number {i} unique words{i}", "status": "rejected_by_operator"} for i in range(50)]
        hist = HISTORY[:1] + filler
        cands = [{"id": "new6", "title": "How to get the Bugatti Divo for FREE in GTA 6", "score": 90}]
        self.assertEqual(filter_repetitive_candidates(cands, processed_entries=hist), [])


if __name__ == "__main__":
    unittest.main()
