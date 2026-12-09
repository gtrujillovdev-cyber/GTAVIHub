"""
Redacción de secretos en la salida de logs.

Las excepciones de `requests` incluyen la URL completa de la petición, y en la API de
Telegram esa URL lleva el token del bot (`/bot<id>:<secreto>/sendMessage`). Como el bot
vuelca stdout a `logs/telegram_bot_stdout.log`, cualquier error de red acababa escribiendo
el token en texto plano. Este módulo envuelve stdout/stderr para ocultar esos valores
antes de que lleguen al disco, sin tener que tocar cada `print()` del proyecto.
"""
import re
import sys

_PATTERNS = [
    # Token de bot de Telegram: 123456789:AA... (35 caracteres tras los dos puntos)
    (re.compile(r"(?<![0-9])\d{6,12}:[A-Za-z0-9_-]{30,}"), "<TELEGRAM_TOKEN>"),
    # Claves de API de Google (Gemini, YouTube Data API) en URLs: AIza + 35 caracteres
    (re.compile(r"AIza[0-9A-Za-z_-]{35}"), "<GOOGLE_API_KEY>"),
    # Cabeceras Authorization: Bearer <token>
    (re.compile(r"(Bearer\s+)[A-Za-z0-9._~+/=-]{16,}", re.IGNORECASE), r"\1<REDACTED>"),
    # Parámetros de query o JSON con nombre sensible: access_token=..., "refresh_token": "..."
    (
        re.compile(
            r"""((?:access_token|refresh_token|client_secret|api_key|apikey|key)["']?\s*[=:]\s*["']?)[A-Za-z0-9._~+/-]{16,}""",
            re.IGNORECASE,
        ),
        r"\1<REDACTED>",
    ),
]


def redact(text: str) -> str:
    """Devuelve `text` con los secretos conocidos sustituidos por marcadores."""
    if not text:
        return text
    for pattern, repl in _PATTERNS:
        text = pattern.sub(repl, text)
    return text


class RedactingStream:
    """Envoltorio de un stream de texto que redacta secretos en cada `write()`."""

    def __init__(self, stream):
        self._stream = stream

    def write(self, data):
        if isinstance(data, str):
            data = redact(data)
        return self._stream.write(data)

    def __getattr__(self, name):
        # flush, fileno, isatty, encoding... se delegan al stream original
        return getattr(self._stream, name)


def install_log_redaction() -> None:
    """Envuelve sys.stdout y sys.stderr una sola vez (idempotente)."""
    if not isinstance(sys.stdout, RedactingStream):
        sys.stdout = RedactingStream(sys.stdout)
    if not isinstance(sys.stderr, RedactingStream):
        sys.stderr = RedactingStream(sys.stderr)
