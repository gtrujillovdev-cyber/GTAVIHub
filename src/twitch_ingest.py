"""Ingesta Clipero: clips más vistos de streamers que juegan GTA VI.

Dos vías:
- Twitch Helix (si hay TWITCH_CLIENT_ID y TWITCH_CLIENT_SECRET): filtra por el
  game_id de GTA VI y ordena por vistas reales.
- Sin credenciales: yt-dlp sobre ``twitch.tv/<login>/clips?filter=clips&range=7d``
  (Twitch ya ordena por vistas). Sin dato de juego, el filtro GTA 6 del pipeline
  y el Co-Pilot descartan lo que no sea GTA VI.

Los clips de la comunidad de Twitch son momentos ya validados por los espectadores:
la señal de "qué momento funciona" que el prompt pide en la Fase 3.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional

from .clipper_policy import load_streamers

GTA6_GAME_NAME = "Grand Theft Auto VI"
PERMISSION_RANK = {"paid_campaign": 0, "explicit": 1, "unknown": 2}
MIN_CLIP_SEC = 12
MAX_CLIP_SEC = 60


# ---------------------------------------------------------------- Helix

def _helix_get(path: str, params: Dict[str, Any], token: str, client_id: str) -> Dict[str, Any]:
    url = f"https://api.twitch.tv/helix/{path}?{urllib.parse.urlencode(params, doseq=True)}"
    req = urllib.request.Request(url, headers={"Client-Id": client_id, "Authorization": f"Bearer {token}"})
    with urllib.request.urlopen(req, timeout=15) as r:
        return json.loads(r.read().decode("utf-8"))


def _helix_token(client_id: str, secret: str) -> str:
    data = urllib.parse.urlencode({"client_id": client_id, "client_secret": secret, "grant_type": "client_credentials"}).encode()
    with urllib.request.urlopen(urllib.request.Request("https://id.twitch.tv/oauth2/token", data=data), timeout=15) as r:
        return json.loads(r.read().decode("utf-8"))["access_token"]


def fetch_clips_helix(logins: List[str], hours: int, client_id: str, secret: str) -> List[Dict[str, Any]]:
    token = _helix_token(client_id, secret)
    games = _helix_get("games", {"name": GTA6_GAME_NAME}, token, client_id).get("data", [])
    if not games:
        print("[TwitchIngest] No encuentro el game_id de GTA VI en Helix.")
        return []
    game_id = games[0]["id"]
    users = _helix_get("users", {"login": logins[:100]}, token, client_id).get("data", [])
    started_at = (datetime.now(timezone.utc) - timedelta(hours=hours)).strftime("%Y-%m-%dT%H:%M:%SZ")
    out = []
    for u in users:
        clips = _helix_get("clips", {"broadcaster_id": u["id"], "started_at": started_at, "first": 20}, token, client_id).get("data", [])
        for c in clips:
            if c.get("game_id") != game_id:
                continue
            out.append({
                "id": f"twclip_{c['id']}",
                "url": c["url"],
                "title": c.get("title", ""),
                "streamer": u["login"],
                "view_count": int(c.get("view_count") or 0),
                "duration": float(c.get("duration") or 0),
                "created_at": c.get("created_at", ""),
                "game_verified": True,
                "lang": c.get("language", "es"),
            })
    return out


# ---------------------------------------------------------------- yt-dlp

def _ytdlp_flat(url: str, limit: int) -> List[Dict[str, Any]]:
    cmd = [sys.executable, "-m", "yt_dlp", "--flat-playlist", "-J", "--playlist-end", str(limit), url]
    try:
        res = subprocess.run(cmd, capture_output=True, text=True, timeout=120)
        data = json.loads(res.stdout or "{}")
    except Exception as e:
        print(f"[TwitchIngest] yt-dlp falló en {url}: {e}")
        return []
    return [e for e in (data.get("entries") or []) if isinstance(e, dict)]


def fetch_clips_ytdlp(logins: List[str], per_streamer: int = 10, range_: str = "7d") -> List[Dict[str, Any]]:
    out = []
    for login in logins:
        entries = _ytdlp_flat(f"https://www.twitch.tv/{login}/clips?filter=clips&range={range_}", per_streamer)
        for rank, e in enumerate(entries):
            slug = e.get("id") or (e.get("url") or "").rstrip("/").split("/")[-1]
            if not slug:
                continue
            out.append({
                "id": f"twclip_{slug}",
                "url": e.get("url") or f"https://clips.twitch.tv/{slug}",
                "title": e.get("title") or "",
                "streamer": login,
                # Twitch ordena por vistas; si yt-dlp no trae view_count, el puesto hace de proxy.
                "view_count": int(e.get("view_count") or 0),
                "rank_in_streamer": rank,
                "duration": float(e.get("duration") or 0),
                "created_at": "",
                "game_verified": False,
                "lang": "es",
            })
    return out


# ---------------------------------------------------------------- selección

def _duration_ok(c: Dict[str, Any]) -> bool:
    d = c.get("duration") or 0
    return d == 0 or MIN_CLIP_SEC <= d <= MAX_CLIP_SEC


def rank_candidates(clips: List[Dict[str, Any]], streamers: List[Dict[str, Any]],
                    processed_ids: Optional[set] = None, limit: int = 5) -> List[Dict[str, Any]]:
    """Ordena: permiso (campaña > explícito > desconocido), luego vistas, luego puesto.
    Como mucho un clip por streamer en cada tanda para variar."""
    processed_ids = processed_ids or set()
    perm = {s["handle"].lstrip("@").lower(): s.get("permission", "unknown") for s in streamers}
    pool = [c for c in clips if c["id"] not in processed_ids and _duration_ok(c)]
    pool.sort(key=lambda c: (
        PERMISSION_RANK.get(perm.get(c["streamer"].lower(), "unknown"), 2),
        -int(c.get("view_count") or 0),
        int(c.get("rank_in_streamer") or 0),
    ))
    chosen, seen = [], set()
    for c in pool:
        if c["streamer"].lower() in seen:
            continue
        seen.add(c["streamer"].lower())
        c["permission"] = perm.get(c["streamer"].lower(), "unknown")
        chosen.append(c)
        if len(chosen) >= limit:
            break
    return chosen


def to_pipeline_candidate(c: Dict[str, Any]) -> Dict[str, Any]:
    """Adapta un clip al formato que espera process_single_video.
    Con juego verificado por Helix se antepone 'GTA 6' para el filtro de nicho."""
    title = (c.get("title") or "").strip() or "momento en directo"
    if c.get("game_verified") and "gta" not in title.lower():
        title = f"GTA 6 | {title}"
    return {
        "id": c["id"],
        "url": c["url"],
        "title": title,
        "uploader": c["streamer"],
        "lang": c.get("lang", "es"),
        "is_short": True,
        "score": int(c.get("view_count") or 0),
    }


def fetch_streamer_clip_candidates(limit: int = 5, hours: int = 48) -> List[Dict[str, Any]]:
    streamers = [s for s in load_streamers() if s.get("enabled", True) is not False and s.get("platform", "twitch") == "twitch"]
    logins = [s["handle"].lstrip("@").lower() for s in streamers]
    if not logins:
        print("[TwitchIngest] config/streamers.json no tiene streamers activos.")
        return []
    cid, secret = os.getenv("TWITCH_CLIENT_ID", ""), os.getenv("TWITCH_CLIENT_SECRET", "")
    clips: List[Dict[str, Any]] = []
    if cid and secret:
        try:
            clips = fetch_clips_helix(logins, hours, cid, secret)
        except Exception as e:
            print(f"[TwitchIngest] Helix falló ({e}); uso yt-dlp.")
    if not clips:
        clips = fetch_clips_ytdlp(logins, range_="24hr" if hours <= 24 else "7d")
        # Sin Helix no sabemos el juego del clip: solo pasan los que dicen GTA 6 en el título.
        # (Prueba real 9 dic: de 6 clips top, 1 era de GTA 6 y otro de Wii Party.)
        from .channels import is_strictly_gta6
        clips = [c for c in clips if is_strictly_gta6(c.get("title", ""))]
    try:
        from .channels import get_processed_ids
        processed = get_processed_ids()
    except Exception:
        processed = set()
    return [to_pipeline_candidate(c) for c in rank_candidates(clips, streamers, processed, limit)]
