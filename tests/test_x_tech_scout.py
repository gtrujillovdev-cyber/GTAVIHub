import unittest

from src import x_scout


class TestIsTechTweet(unittest.TestCase):
    def test_tech_keywords_match(self):
        self.assertTrue(x_scout._is_tech_tweet("Un videojuego hecho con IA donde luchan tus amigos, stack MCP + Magnific"))
        self.assertTrue(x_scout._is_tech_tweet("Mi API en FastAPI con Docker y GitHub Actions"))
        self.assertTrue(x_scout._is_tech_tweet("LangChain agents con RAG y embeddings"))

    def test_gta_tweets_are_not_tech(self):
        # Los perfiles son disjuntos: un tweet de GTA6 no contamina el perfil tech.
        self.assertFalse(x_scout._is_tech_tweet("GTA 6 gameplay en Vice City con Lucia y Jason"))
        self.assertFalse(x_scout._is_tech_tweet("Nuevo trailer de Grand Theft Auto VI"))

    def test_unrelated_tweets_are_not_tech(self):
        self.assertFalse(x_scout._is_tech_tweet("Qué buen día de playa"))
        self.assertFalse(x_scout._is_tech_tweet(""))


class TestTechTasteProfile(unittest.TestCase):
    def test_update_writes_profile_to_configured_file(self):
        import json
        import tempfile
        from pathlib import Path

        tmp = Path(tempfile.mkdtemp()) / "x_tech_taste_profile.json"
        with unittest.mock.patch.object(x_scout, "X_TECH_TASTE_PROFILE_FILE", tmp):
            liked = [
                {"title": "Agentes con MCP y LangGraph en producción", "uploader": "@dev1"},
                {"title": "Docker y Kubernetes en AWS, guía completa", "uploader": "@dev2"},
                {"title": "Mi API FastAPI con pytest y Playwright", "uploader": "@dev1"},
            ]
            prof = x_scout.update_x_tech_taste_profile(liked)
            self.assertEqual(prof["liked_samples"], 3)
            self.assertIn("ia_agentes", prof["preferred_topics"])
            self.assertTrue(tmp.exists())
            saved = json.loads(tmp.read_text(encoding="utf-8"))
            self.assertEqual(saved["liked_samples"], 3)
            # El perfil de GTA6 no se toca desde aquí.
            self.assertNotEqual(tmp, x_scout.X_TASTE_PROFILE_FILE)

    def test_update_empty_keeps_existing(self):
        prof = x_scout.update_x_tech_taste_profile([])
        self.assertIn("preferred_topics", prof)


if __name__ == "__main__":
    unittest.main()
