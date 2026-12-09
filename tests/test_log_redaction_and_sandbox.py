import io
import unittest

from src import config
from src.log_redaction import RedactingStream, redact


class TestLogRedaction(unittest.TestCase):
    def test_telegram_token_in_url_is_hidden(self):
        fake = "1234567890:AAH" + "x" * 32
        line = f"[Telegram] Error 403: Request to POST /bot{fake}/sendMessage not allowed"
        out = redact(line)
        self.assertNotIn(fake, out)
        self.assertIn("/bot<TELEGRAM_TOKEN>/sendMessage", out)

    def test_google_key_bearer_and_query_params_are_hidden(self):
        g_key = "AIza" + "B" * 35
        self.assertNotIn(g_key, redact(f"https://x.googleapis.com/v3/videos?key={g_key}"))
        self.assertIn("Bearer <REDACTED>", redact("Authorization: Bearer act.abcdefghijklmnopqrstuvwxyz0123"))
        self.assertNotIn("supersecretrefresh1234", redact('{"refresh_token": "supersecretrefresh1234"}'))

    def test_normal_log_lines_are_untouched(self):
        line = "[✓✓] ¡VÍDEO SUBIDO A YOUTUBE CON ÉXITO! ID: PwgizuOjUQ0 (score=74.0, 12:30)"
        self.assertEqual(redact(line), line)

    def test_redacting_stream_wraps_writes(self):
        buf = io.StringIO()
        stream = RedactingStream(buf)
        stream.write("token 9876543210:" + "Z" * 35 + "\n")
        stream.flush()
        self.assertIn("<TELEGRAM_TOKEN>", buf.getvalue())


class TestTestSandbox(unittest.TestCase):
    def test_data_and_config_point_to_temporary_copy(self):
        self.assertTrue(config.RUNNING_TESTS)
        self.assertNotEqual(config.DATA_DIR, config.BASE_DIR / "data")
        self.assertNotEqual(config.CONFIG_DIR, config.BASE_DIR / "config")
        self.assertFalse(str(config.CHANNELS_FILE).startswith(str(config.BASE_DIR / "config")))

    def test_telegram_api_is_disabled_in_tests(self):
        from src.telegram_bot import get_api_url
        self.assertIsNone(get_api_url("sendMessage"))


if __name__ == "__main__":
    unittest.main()
