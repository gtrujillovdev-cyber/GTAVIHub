import os
import sys
import json
from pathlib import Path
from typing import Optional, Dict, List
from google.oauth2.credentials import Credentials
from google.auth.transport.requests import Request
from googleapiclient.discovery import build
from googleapiclient.http import MediaFileUpload

from .config import BASE_DIR, DATA_DIR
from .translator import truncate_on_word_boundary

SCOPES = [
    "https://www.googleapis.com/auth/youtube.upload",
    "https://www.googleapis.com/auth/youtube.readonly",
    "https://www.googleapis.com/auth/youtube.force-ssl",
    "https://www.googleapis.com/auth/youtube",
    "https://www.googleapis.com/auth/yt-analytics.readonly",
]

TOKEN_FILE = BASE_DIR / "token.json"
TOKEN_EXTRA_FILE = BASE_DIR / "token_extra.json"
BOOST_STATE_FILE = DATA_DIR / "engagement_boost.json"
UPLOAD_COOLDOWN_FILE = DATA_DIR / "upload_cooldown.json"
YOUTUBE_PAUSE_FILE = DATA_DIR / "youtube_cooldown_until.txt"


def _is_youtube_upload_blocked_by_cooldown(title: str, privacy_status: str) -> tuple[bool, str]:
    """Evita ráfagas en YouTube: pausa temporal 24h, máx. 3 vídeos/24h, espaciado >=4h y títulos duplicados."""
    if privacy_status != "public":
        return False, ""
    try:
        from datetime import datetime
        now = datetime.now()
        if YOUTUBE_PAUSE_FILE.exists():
            raw_until = YOUTUBE_PAUSE_FILE.read_text(encoding="utf-8").strip()
            if raw_until:
                try:
                    pause_until = datetime.fromisoformat(raw_until)
                    if now < pause_until:
                        return True, f"Enfriamiento temporal de YouTube activo hasta {pause_until.strftime('%Y-%m-%d %H:%M')}."
                    YOUTUBE_PAUSE_FILE.unlink(missing_ok=True)
                except Exception:
                    pass
        if not UPLOAD_COOLDOWN_FILE.exists():
            return False, ""
        import difflib
        import re
        records = json.loads(UPLOAD_COOLDOWN_FILE.read_text(encoding="utf-8"))
        if not isinstance(records, list) or not records:
            return False, ""
        norm_new = re.sub(r"[^a-z0-9 ]", "", (title or "").lower()).strip()
        uploads_24h = 0
        for rec in records[-15:]:
            ts_str = rec.get("uploaded_at")
            if not ts_str:
                continue
            try:
                prev_dt = datetime.fromisoformat(ts_str)
            except Exception:
                continue
            elapsed_min = (now - prev_dt).total_seconds() / 60.0
            if elapsed_min < 0:
                continue
            if elapsed_min < 1440.0:
                uploads_24h += 1
            prev_norm = re.sub(r"[^a-z0-9 ]", "", (rec.get("title") or "").lower()).strip()
            sim = difflib.SequenceMatcher(None, norm_new, prev_norm).ratio() if (norm_new and prev_norm) else 0.0
            if elapsed_min < 180.0 and sim >= 0.82:
                return True, f"Título casi idéntico subido hace {elapsed_min:.0f}m (sim={sim:.2f})."
            if elapsed_min < 165.0:
                return True, f"Cooldown anti-spam activo: último vídeo subido hace {elapsed_min:.0f}m (<165m)."
        max_yt_24h = int(os.getenv("MAX_DAILY_UPLOADS_YOUTUBE", "4"))
        if uploads_24h >= max_yt_24h:
            return True, f"Límite diario YouTube alcanzado: {uploads_24h}/{max_yt_24h} subidas en las últimas 24h."
    except Exception:
        return False, ""
    return False, ""


def _record_youtube_upload(video_id: str, title: str, privacy_status: str) -> None:
    if privacy_status != "public" or not video_id:
        return
    try:
        from datetime import datetime
        UPLOAD_COOLDOWN_FILE.parent.mkdir(parents=True, exist_ok=True)
        records = []
        if UPLOAD_COOLDOWN_FILE.exists():
            try:
                data = json.loads(UPLOAD_COOLDOWN_FILE.read_text(encoding="utf-8"))
                if isinstance(data, list):
                    records = data
            except Exception:
                records = []
        safe_title = truncate_on_word_boundary(title, 100)
        records.append({
            "video_id": video_id,
            "title": safe_title,
            "uploaded_at": datetime.now().isoformat()
        })
        UPLOAD_COOLDOWN_FILE.write_text(json.dumps(records[-20:], indent=2, ensure_ascii=False), encoding="utf-8")
    except Exception:
        pass


def should_toggle_engagement_boost() -> bool:
    """
    Cadencia 1 de cada 2 (50% alternado):
    Determina si este Short recibe el impulso inicial (primer like + comentario fijado)
    o si se publica en modo puramente orgánico para no generar patrones repetitivos.
    """
    BOOST_STATE_FILE.parent.mkdir(parents=True, exist_ok=True)
    state = {"apply_boost": True, "count": 0}
    if BOOST_STATE_FILE.exists():
        try:
            with open(BOOST_STATE_FILE, "r", encoding="utf-8") as f:
                state = json.load(f)
        except Exception:
            state = {"apply_boost": True, "count": 0}

    should_apply = state.get("apply_boost", True)
    # Alternar para el próximo vídeo
    state["apply_boost"] = not should_apply
    state["count"] = state.get("count", 0) + (1 if should_apply else 0)

    try:
        with open(BOOST_STATE_FILE, "w", encoding="utf-8") as f:
            json.dump(state, f, indent=2)
    except Exception as e:
        print(f"[Warning] No se pudo persistir estado de engagement boost: {e}")

    return should_apply

BANNED_LEGACY_CHANNEL_IDS = {"UCBOl2KuaHEoUWYWJqb7ID9Q"}
BANNED_LEGACY_HANDLES = {"@gtavihubspain"}

def get_authenticated_youtube_service(account: str = "extra"):
    """Obtiene el cliente autenticado de YouTube usando token_extra.json (por defecto @GTAVIHubExtra)."""
    is_extra = account in ("extra", "youtube_extra")
    if is_extra:
        if TOKEN_EXTRA_FILE.exists():
            chosen_file = TOKEN_EXTRA_FILE
        else:
            print(
                "[YouTube Uploader] 🚨 BLOQUEO DE SEGURIDAD: No existe 'token_extra.json' para @GTAVIHubExtra.\n"
                "                   Se ha bloqueado el fallback a 'token.json' (@GTAVIHubSpain) para evitar subir al canal penalizado.\n"
                "                   Ejecuta primero: ./.venv/bin/python3 scripts/auth_youtube.py --extra"
            )
            return None
    else:
        chosen_file = TOKEN_FILE

    if not chosen_file.exists():
        print(f"[!] No se encontró {chosen_file.name}. Ejecuta primero: ./.venv/bin/python3 scripts/auth_youtube.py --extra")
        return None

    try:
        try:
            creds = Credentials.from_authorized_user_file(str(chosen_file))
        except Exception:
            creds = Credentials.from_authorized_user_file(str(chosen_file), SCOPES)

        if creds and creds.expired and creds.refresh_token:
            creds.refresh(Request())
            with open(chosen_file, "w", encoding="utf-8") as token:
                token.write(creds.to_json())
        return build("youtube", "v3", credentials=creds)
    except Exception as e:
        print(f"[!] Error cargando credenciales de YouTube ({chosen_file.name}): {e}")
        return None

def _get_or_create_series_playlist(youtube, series_id: str) -> Optional[str]:
    """Busca o crea una lista de reproducción oficial en YouTube para la serie dada."""
    playlist_titles = {
        "coches_gratis": "Coches Secretos & Gratis en GTA 6",
        "armas_legendarias": "Armas Secretas y Legendarias de GTA 6",
        "dinero_rapido": "Trucos y Métodos de Dinero en GTA 6",
        "secretos_leonida": "Secretos y Misterios del Mapa de GTA 6",
        "detalles_enfermizos": "Detalles Ocultos de GTA 6",
        "mitos_a_prueba": "Mitos a Prueba en GTA 6",
    }
    target_title = playlist_titles.get(series_id)
    if not target_title:
        return None
    try:
        resp = youtube.playlists().list(part="snippet", mine=True, maxResults=25).execute()
        for item in resp.get("items", []):
            if item.get("snippet", {}).get("title", "").strip().lower() == target_title.lower():
                return item.get("id")
        created = youtube.playlists().insert(
            part="snippet,status",
            body={
                "snippet": {
                    "title": target_title,
                    "description": f"Guías, secretos y clips diarios de la serie {target_title} en GTA VI.",
                },
                "status": {"privacyStatus": "public"},
            },
        ).execute()
        return created.get("id")
    except Exception as e:
        print(f"[Info] No se pudo obtener/crear playlist '{target_title}': {e}")
        return None


def upload_to_youtube(
    video_path: Path,
    title: str,
    description: str,
    tags: Optional[List[str]] = None,
    privacy_status: str = "private",
    is_short: bool = False,
    thumbnail_path: Optional[Path] = None,
    pinned_comment: Optional[str] = None,
    target_account: str = "extra",
    series_id: Optional[str] = None,
) -> Optional[str]:
    """
    Sube un vídeo a YouTube mediante la API v3 exclusivamente al canal autorizado (@GTAVIHubExtra).
    Retorna el ID del vídeo subido o None si falla.
    """
    youtube = get_authenticated_youtube_service(account=target_account)
    if not youtube:
        return None

    # Cortafuegos de identidad de canal: impedir subidas accidentales a @GTAVIHubSpain
    if os.getenv("ALLOW_LEGACY_MAIN_CHANNEL", "false").lower() not in ("true", "1", "yes"):
        try:
            ch_resp = youtube.channels().list(part="snippet", mine=True).execute()
            items = ch_resp.get("items", [])
            if items:
                ch_id = items[0].get("id", "")
                ch_snippet = items[0].get("snippet", {})
                ch_handle = str(ch_snippet.get("customUrl", "")).lower()
                ch_title = ch_snippet.get("title", "")
                if ch_id in BANNED_LEGACY_CHANNEL_IDS or ch_handle in BANNED_LEGACY_HANDLES:
                    err_msg = (
                        f"🚨 [Bloqueo de Seguridad YouTube] El token activo pertenece al canal antiguo "
                        f"'{ch_title}' ({ch_handle} / {ch_id}). Subida ABORTADA. "
                        f"Autoriza @GTAVIHubExtra con: ./.venv/bin/python3 scripts/auth_youtube.py --extra"
                    )
                    print(err_msg)
                    try:
                        from .telegram_bot import send_telegram_alert
                        send_telegram_alert(err_msg)
                    except Exception:
                        pass
                    return None
                print(f"[✓ YouTube Destino Verificado] Canal activo: {ch_title} ({ch_handle or ch_id})")
        except Exception as e:
            print(f"[YouTube Uploader] Info verificación de canal: {e}")

    if not video_path.exists():
        print(f"[!] Archivo de vídeo no encontrado: {video_path}")
        return None

    blocked, block_reason = _is_youtube_upload_blocked_by_cooldown(title, privacy_status)
    if blocked:
        print(f"🛡️ [YouTube Cooldown] Subida abortada para proteger alcance: {block_reason}")
        return None

    if tags is None:
        tags = [
            "GTA 6", "Grand Theft Auto VI", "Rockstar Games",
            "GTA VI", "Vice City", "GTA 6 español", "Gaming", "Videojuegos"
        ]
        if is_short:
            tags.extend(["Shorts", "GTAShorts"])

    body = {
        "snippet": {
            "title": truncate_on_word_boundary(title, 100),  # YouTube limita títulos a 100 caracteres sin cortar palabras
            "description": description[:5000],
            "tags": tags,
            "categoryId": "20",  # Categoría 20 = Gaming
            "defaultLanguage": "es",
            "defaultAudioLanguage": "es"
        },
        "status": {
            "privacyStatus": privacy_status,  # "private", "public", o "unlisted"
            "selfDeclaredMadeForKids": False
        }
    }

    print(f"[*] Subiendo '{video_path.name}' a YouTube ({privacy_status.upper()})...")
    media = MediaFileUpload(
        str(video_path),
        mimetype="video/mp4",
        resumable=True,
        chunksize=1024*1024*4  # 4MB chunks para estabilidad
    )

    try:
        request = youtube.videos().insert(
            part="snippet,status",
            body=body,
            media_body=media
        )

        import time
        response = None
        chunk_retries = 0
        while response is None:
            try:
                status, response = request.next_chunk()
                chunk_retries = 0
                if status:
                    print(f"  -> Progreso de subida: {int(status.progress() * 100)}%")
            except Exception as chunk_err:
                chunk_retries += 1
                err_txt = str(chunk_err).lower()
                is_transient = any(tok in err_txt for tok in ("500", "502", "503", "504", "timeout", "timed out", "connection", "reset"))
                if not is_transient or chunk_retries > 3:
                    raise
                backoff = min(30, 2 ** chunk_retries)
                print(f"[!] Error transitorio en subida ({chunk_retries}/3): {chunk_err}. Reintentando en {backoff}s...")
                time.sleep(backoff)

        video_id = response.get("id")
        _record_youtube_upload(video_id, title, privacy_status)
        yt_url = f"https://youtu.be/{video_id}"
        print(f"[✓✓] ¡VÍDEO SUBIDO A YOUTUBE CON ÉXITO!")
        print(f"    ID: {video_id}")
        print(f"    Enlace: {yt_url}")

        if thumbnail_path and thumbnail_path.exists():
            try:
                # Esperar a que YouTube finalice el procesado antes de thumbnails.set()
                # para evitar que descarte la miniatura personalizada en Shorts/HD.
                for _attempt in range(12):
                    try:
                        proc_resp = youtube.videos().list(part="processingDetails", id=video_id).execute()
                        if not isinstance(proc_resp, dict):
                            break
                        proc_items = proc_resp.get("items")
                        if not isinstance(proc_items, list) or not proc_items:
                            break
                        pdet = proc_items[0].get("processingDetails") if isinstance(proc_items[0], dict) else None
                        if not isinstance(pdet, dict):
                            break
                        p_status = pdet.get("processingStatus")
                        if p_status in ("succeeded", "failed", "terminated"):
                            break
                        if p_status == "processing":
                            time.sleep(5)
                            continue
                        break
                    except Exception:
                        break

                print(f"[*] Subiendo miniatura personalizada para {video_id}...")
                youtube.thumbnails().set(
                    videoId=video_id,
                    media_body=MediaFileUpload(str(thumbnail_path), mimetype="image/jpeg")
                ).execute()
                print(f"[✓] Miniatura asignada con éxito.")
            except Exception as e:
                print(f"[Info] Miniatura personalizada no asignada (límite API Shorts o verificación telefónica): {e}")

        # Comentario automático en CADA publicación (solo si ENABLE_AUTO_PINNED_COMMENT=true;
        # desactivado por defecto en canales nuevos anti-spam). La API de YouTube inserta el
        # comentario pero NO permite fijarlo: el fijado sigue siendo manual en Studio.
        auto_engage_enabled = os.getenv("ENABLE_AUTO_PINNED_COMMENT", "false").strip().lower() in ("1", "true", "yes")
        apply_boost = auto_engage_enabled
        if apply_boost:
            print(f"[*] [Comentario automático] Activado para {video_id}: Primer Like + comentario de debate...")
            # 1. Primer Like automático para romper el 0
            try:
                youtube.videos().rate(id=video_id, rating="like").execute()
                print(f"[✓ Boost Algorítmico] Primer Like automático asignado a {video_id}.")
            except Exception as e:
                print(f"[Info] Like automático omitido: {e}")

            # 2. Comentario de llamada a la acción y debate
            if pinned_comment:
                try:
                    youtube.commentThreads().insert(
                        part="snippet",
                        body={
                            "snippet": {
                                "videoId": video_id,
                                "topLevelComment": {
                                    "snippet": {
                                        "textOriginal": pinned_comment
                                    }
                                }
                            }
                        }
                    ).execute()
                    print(f"[✓ Comentario automático] Comentario insertado (la API no lo fija; fijarlo en Studio si se quiere).")
                except Exception as e:
                    print(f"[Info] Comentario automático omitido: {e}")
        else:
            print(f"[*] [Comentario automático] Omitido para {video_id}: ENABLE_AUTO_PINNED_COMMENT desactivado.")

        # Asignar automáticamente a su Playlist oficial de YouTube si pertenece a una serie
        if series_id and privacy_status == "public":
            try:
                pl_id = _get_or_create_series_playlist(youtube, series_id)
                if pl_id:
                    youtube.playlistItems().insert(
                        part="snippet",
                        body={
                            "snippet": {
                                "playlistId": pl_id,
                                "resourceId": {"kind": "youtube#video", "videoId": video_id},
                            }
                        },
                    ).execute()
                    print(f"[✓ Playlist Serie] Vídeo {video_id} añadido a playlist oficial ({series_id}).")
            except Exception as pl_err:
                print(f"[Info] Playlist de serie omitida: {pl_err}")

        return video_id
    except Exception as e:
        print(f"[!] Error subiendo a YouTube: {e}")
        return None
