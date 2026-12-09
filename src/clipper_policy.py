"""Política "Alfa Clipero" (docs/PROMPT_SESION_ALFA.md).

Pivote del canal: de resubir guías editadas por YouTubers con voz TTS a clipear
directos de streamers que juegan GTA VI, con su audio original y crédito visible.

Mientras CLIPPER_MODE esté activo:
- Solo se procesan fuentes de streaming en directo (Twitch / Kick) o creadores
  marcados como streamers en ``config/streamers.json``.
- Nada de doblaje TTS, compilador de guías Multi-Beat ni portadas IA.
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Dict, List, Tuple
from urllib.parse import urlparse

from .config import BASE_DIR

STREAMERS_FILE = BASE_DIR / "config" / "streamers.json"

STREAM_HOSTS = ("twitch.tv", "kick.com")


def load_streamers(path: Path = STREAMERS_FILE) -> List[Dict[str, Any]]:
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except Exception:
        return []
    items = data.get("streamers", []) if isinstance(data, dict) else []
    return [s for s in items if isinstance(s, dict) and s.get("handle")]


def _is_stream_host(url: str) -> bool:
    host = (urlparse(url or "").hostname or "").lower()
    return any(host == h or host.endswith("." + h) for h in STREAM_HOSTS)


def _norm(name: str) -> str:
    return (name or "").strip().lstrip("@").lower()


def is_streamer_source(url: str, creator_name: str = "", path: Path = STREAMERS_FILE) -> Tuple[bool, str]:
    """Devuelve (permitido, motivo). Permitido si la URL es de Twitch/Kick o el
    creador está en la lista de streamers con ``enabled`` distinto de False."""
    if _is_stream_host(url):
        return True, "stream_host"
    creator = _norm(creator_name)
    if creator:
        for s in load_streamers(path):
            if s.get("enabled", True) is False:
                continue
            names = {_norm(s.get("handle", ""))} | {_norm(a) for a in s.get("aliases", []) or []}
            if creator in names:
                return True, "streamer_allowlist"
    return False, "no_streamer_source"
