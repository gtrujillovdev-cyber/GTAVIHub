import unittest
from unittest import mock

from src import twitch_ingest as ti


def clip(cid, streamer, views=0, rank=0, dur=30.0, verified=False, title="t"):
    return {"id": f"twclip_{cid}", "url": f"https://clips.twitch.tv/{cid}", "title": title,
            "streamer": streamer, "view_count": views, "rank_in_streamer": rank,
            "duration": dur, "game_verified": verified, "lang": "es"}


STREAMERS = [{"handle": "a", "permission": "unknown"}, {"handle": "b", "permission": "explicit"},
             {"handle": "c", "permission": "unknown"}]


class TestRanking(unittest.TestCase):
    def test_permission_first_then_views_one_per_streamer(self):
        clips = [clip("1", "a", 5000), clip("2", "a", 4000), clip("3", "b", 10), clip("4", "c", 900)]
        out = ti.rank_candidates(clips, STREAMERS, limit=5)
        self.assertEqual([c["id"] for c in out], ["twclip_3", "twclip_1", "twclip_4"])

    def test_skips_processed_and_bad_duration(self):
        clips = [clip("1", "a", 5000), clip("2", "c", 100, dur=5), clip("3", "c", 50, dur=0)]
        out = ti.rank_candidates(clips, STREAMERS, processed_ids={"twclip_1"})
        self.assertEqual([c["id"] for c in out], ["twclip_3"])

    def test_pipeline_candidate_prefixes_gta_only_when_verified(self):
        self.assertEqual(ti.to_pipeline_candidate(clip("1", "a", verified=True, title="se cae"))["title"], "GTA 6 | se cae")
        self.assertEqual(ti.to_pipeline_candidate(clip("1", "a", title="se cae"))["title"], "se cae")
        cand = ti.to_pipeline_candidate(clip("1", "a"))
        self.assertEqual(cand["uploader"], "a")
        self.assertTrue(cand["is_short"])


class TestFetch(unittest.TestCase):
    def test_ytdlp_fallback_without_credentials(self):
        entries = [{"id": "Slug1", "url": "https://clips.twitch.tv/Slug1", "title": "GTA 6 locura", "duration": 25},
                   {"id": "Wii", "url": "https://clips.twitch.tv/Wii", "title": "WII PARTY CON CASTIGO", "duration": 25}]
        streamers = [{"handle": "paache_", "platform": "twitch", "enabled": True},
                     {"handle": "off", "platform": "twitch", "enabled": False}]
        with mock.patch.dict("os.environ", {"TWITCH_CLIENT_ID": "", "TWITCH_CLIENT_SECRET": ""}), \
             mock.patch.object(ti, "load_streamers", return_value=streamers), \
             mock.patch.object(ti, "_ytdlp_flat", return_value=entries) as flat, \
             mock.patch("src.channels.get_processed_ids", return_value=set()):
            out = ti.fetch_streamer_clip_candidates(limit=3, hours=48)
        flat.assert_called_once_with("https://www.twitch.tv/paache_/clips?filter=clips&range=7d", 10)
        self.assertEqual(out[0]["id"], "twclip_Slug1")
        self.assertEqual(out[0]["uploader"], "paache_")
        self.assertEqual(len(out), 1)  # el clip sin GTA 6 en el título se descarta

    def test_helix_filters_by_gta6_game_id(self):
        def fake_get(path, params, token, cid):
            if path == "games":
                return {"data": [{"id": "999"}]}
            if path == "users":
                return {"data": [{"id": "1", "login": "roier"}]}
            return {"data": [
                {"id": "A", "url": "https://clips.twitch.tv/A", "title": "x", "view_count": 50, "duration": 20, "game_id": "999"},
                {"id": "B", "url": "https://clips.twitch.tv/B", "title": "y", "view_count": 90, "duration": 20, "game_id": "1"},
            ]}
        with mock.patch.object(ti, "_helix_token", return_value="tok"), mock.patch.object(ti, "_helix_get", side_effect=fake_get):
            out = ti.fetch_clips_helix(["roier"], 48, "cid", "sec")
        self.assertEqual([c["id"] for c in out], ["twclip_A"])
        self.assertTrue(out[0]["game_verified"])


if __name__ == "__main__":
    unittest.main()
