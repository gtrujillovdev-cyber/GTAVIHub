"""
performance_tracker.py — Bucle de feedback post-publicación (24h)

Registra cada vídeo publicado y rastrea sus métricas reales 24h después
para alimentar al Learning Engine con datos de rendimiento concretos.
"""
import os
import sys
import json
import subprocess
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Dict, Any, List, Optional

from .config import DATA_DIR

PERF_FILE = DATA_DIR / "performance_records.json"
EXPERIMENT_COHORTS = (
    "A_motion_24s_polarizing",
    "B_motion_15s_save_cta",
)
SNAPSHOT_WINDOWS = (
    ("1h", 0.9),
    ("6h", 5.5),
    ("24h", 23.0),
    ("48h", 47.0),
    ("7d", 167.0),
)


def assign_next_experiment_cohort(days: int = 7) -> str:
    """
    Alterna de forma determinista las 2 cohortes del experimento A/B de 7 días
    (máximo 2 variables: duración + CTA de cierre, manteniendo 0.0s movimiento en YT):
      - A_motion_24s_polarizing: 22-34s arco completo + pregunta polarizante en cierre/comentario.
      - B_motion_15s_save_cta:   13-16s rápido + CTA orientado a guardados.
    """
    override = (os.getenv("EXPERIMENT_COHORT_OVERRIDE", "") or "").strip()
    if override in EXPERIMENT_COHORTS:
        return override
    records = _load_records()
    cutoff = datetime.now(timezone.utc) - timedelta(days=max(1, int(days)))
    counts = {c: 0 for c in EXPERIMENT_COHORTS}
    last_cohort = None
    for r in records:
        exp = r.get("experiment") or {}
        coh = exp.get("cohort")
        if coh not in counts:
            continue
        pub = r.get("published_at") or ""
        if pub:
            try:
                dt = datetime.fromisoformat(pub.replace("Z", "+00:00"))
                if dt.tzinfo is None:
                    dt = dt.astimezone()
                if dt.astimezone(timezone.utc) < cutoff:
                    continue
            except Exception:
                pass
        counts[coh] += 1
        last_cohort = coh
    if counts[EXPERIMENT_COHORTS[0]] <= counts[EXPERIMENT_COHORTS[1]]:
        if counts[EXPERIMENT_COHORTS[0]] < counts[EXPERIMENT_COHORTS[1]]:
            return EXPERIMENT_COHORTS[0]
        return EXPERIMENT_COHORTS[1] if last_cohort == EXPERIMENT_COHORTS[0] else EXPERIMENT_COHORTS[0]
    return EXPERIMENT_COHORTS[1]


def _default_snapshots() -> Dict[str, Any]:
    return {k: None for k, _ in SNAPSHOT_WINDOWS}


def _load_records() -> List[Dict[str, Any]]:
    if not PERF_FILE.exists():
        return []
    try:
        with open(PERF_FILE, "r", encoding="utf-8") as f:
            data = json.load(f)
            return data if isinstance(data, list) else []
    except Exception as e:
        print(f"[PerformanceTracker] Error leyendo {PERF_FILE}: {e}")
        return []


def _save_records(records: List[Dict[str, Any]]) -> None:
    try:
        PERF_FILE.parent.mkdir(parents=True, exist_ok=True)
        tmp_path = PERF_FILE.with_suffix(".json.tmp")
        with open(tmp_path, "w", encoding="utf-8") as f:
            json.dump(records, f, indent=2, ensure_ascii=False)
        os.replace(tmp_path, PERF_FILE)
    except Exception as e:
        print(f"[PerformanceTracker] Error guardando registros: {e}")


def _extract_tiktok_id(url: str) -> str:
    if not url or not isinstance(url, str):
        return ""
    if "/video/" in url:
        return url.split("/video/", 1)[1].split("?", 1)[0].split("/", 1)[0].strip()
    return ""

def _is_valid_yt_id(vid: str) -> bool:
    import re
    return bool(vid and re.match(r"^[A-Za-z0-9_-]{3,20}$", vid.strip()))


def _extract_youtube_id(url: str) -> str:
    """Extrae el video ID de YouTube desde URLs youtu.be, watch?v= o /shorts/."""
    if not url or not isinstance(url, str):
        return ""
    u = url.strip()
    cand = ""
    if "youtu.be/" in u:
        cand = u.split("youtu.be/", 1)[1].split("?", 1)[0].split("&", 1)[0].strip("/")
    elif "/shorts/" in u:
        cand = u.split("/shorts/", 1)[1].split("?", 1)[0].split("&", 1)[0].strip("/")
    elif "v=" in u:
        cand = u.split("v=", 1)[1].split("&", 1)[0].strip("/")
    return cand if _is_valid_yt_id(cand) else ""


def record_published_video(
    video_id: str,
    title: str,
    youtube_url: str,
    base_score: int = 0,
    velocity_vpd: float = 0.0,
    days_old: int = 0,
    is_short: bool = True,
    target_channel: str = "main",
    **kwargs
) -> None:
    """
    Registra un vídeo recién publicado en performance_records.json
    con etiquetas A/B de experimento y estructura de snapshots 1h/6h/24h/48h/7d.
    """
    records = _load_records()
    yt_vid = _extract_youtube_id(youtube_url)
    clean_yt_url = f"https://youtu.be/{yt_vid}" if yt_vid else ""
    tt_url = kwargs.get("tiktok_url")
    tt_vid = kwargs.get("tiktok_video_id") or _extract_tiktok_id(tt_url or "")
    x_url = kwargs.get("x_url")
    dur_sec = kwargs.get("duration_sec")
    if dur_sec is not None:
        try:
            dur_sec = round(float(dur_sec), 1)
        except Exception:
            dur_sec = None

    # Evitar duplicados por video_id, youtube_video_id o tiktok_video_id
    for existing in records:
        same_id = existing.get("video_id") == video_id
        same_yt = bool(yt_vid and existing.get("youtube_video_id") == yt_vid)
        same_tt = bool(tt_vid and existing.get("tiktok_video_id") == tt_vid)
        if same_id or same_yt or same_tt:
            if title and (not existing.get("title") or existing.get("title") == existing.get("original_title")):
                existing["title"] = title
            if kwargs.get("original_title") and not existing.get("original_title"):
                existing["original_title"] = kwargs["original_title"]
            if clean_yt_url and not _extract_youtube_id(str(existing.get("youtube_url") or "")):
                existing["youtube_url"] = clean_yt_url
            if yt_vid and not existing.get("youtube_video_id"):
                existing["youtube_video_id"] = yt_vid
            if tt_url and (not existing.get("tiktok_url") or "/video/" in str(tt_url)):
                existing["tiktok_url"] = tt_url
            if tt_vid and not existing.get("tiktok_video_id"):
                existing["tiktok_video_id"] = tt_vid
            if x_url and not existing.get("x_url"):
                existing["x_url"] = x_url
            exp = existing.setdefault("experiment", {})
            if dur_sec is not None and exp.get("duration_sec") is None:
                exp["duration_sec"] = dur_sec
            if kwargs.get("upload_channel") and not exp.get("upload_channel"):
                exp["upload_channel"] = kwargs["upload_channel"]
            if kwargs.get("cohort") and not exp.get("cohort"):
                exp["cohort"] = kwargs["cohort"]
            if "has_tiktok_frame0_cover" in kwargs and "has_tiktok_frame0_cover" not in exp:
                exp["has_tiktok_frame0_cover"] = bool(kwargs["has_tiktok_frame0_cover"])
            snaps = existing.setdefault("snapshots", _default_snapshots())
            for k, _ in SNAPSHOT_WINDOWS:
                snaps.setdefault(k, None)
            _save_records(records)
            return

    now_dt = datetime.now()
    experiment = {
        "source_type": kwargs.get("source_type") or ("native_short" if is_short else "16:9_multibeat"),
        "preset": kwargs.get("preset") or "D_89%",
        "has_frame0_cover": bool(kwargs.get("has_frame0_cover", False)),
        "has_tiktok_frame0_cover": bool(kwargs.get("has_tiktok_frame0_cover", True)),
        "cohort": kwargs.get("cohort") or assign_next_experiment_cohort(),
        "duration_sec": dur_sec,
        "topic": kwargs.get("topic") or classify_clip_angle(title),
        "publish_slot": kwargs.get("publish_slot") or now_dt.strftime("%H:%M"),
        "upload_channel": kwargs.get("upload_channel") or ("playwright" if tt_url else "youtube_api"),
    }
    records.append({
        "video_id": video_id,
        "youtube_video_id": yt_vid or None,
        "tiktok_video_id": tt_vid or None,
        "title": title,
        "original_title": kwargs.get("original_title"),
        "youtube_url": clean_yt_url,
        "tiktok_url": tt_url,
        "x_url": x_url,
        "base_score": base_score,
        "velocity_vpd": velocity_vpd,
        "days_old": days_old,
        "is_short": is_short,
        "target_channel": target_channel,
        "published_at": now_dt.isoformat(),
        "metrics_fetched_at": None,
        "views_24h": None,
        "likes_24h": None,
        "comments_24h": None,
        "avg_view_percentage": None,
        "avg_view_duration_sec": None,
        "stayed_to_watch_pct": None,
        "swiped_away_pct": None,
        "experiment": experiment,
        "snapshots": _default_snapshots(),
    })
    _save_records(records)


def sync_youtube_analytics_retention(limit: int = 25) -> Dict[str, Any]:
    """
    Sincroniza métricas reales de retención desde YouTube Analytics API v2.
    Nunca inventa datos: si falta scope `yt-analytics.readonly`, lo registra explícitamente.
    """
    from .youtube_analytics import fetch_youtube_analytics_metrics

    records = _load_records()
    yt_ids = []
    for r in reversed(records):
        yid = r.get("youtube_video_id") or _extract_youtube_id(r.get("youtube_url", ""))
        if _is_valid_yt_id(yid or "") and yid not in yt_ids:
            yt_ids.append(yid)
        if len(yt_ids) >= limit:
            break

    res = fetch_youtube_analytics_metrics(yt_ids)
    try:
        from .learning_engine import load_viral_playbook, save_viral_playbook
        pb = load_viral_playbook()
        diag = pb.setdefault("channel_diagnosis", {})
        diag["yt_analytics_status"] = {
            "ok": bool(res.get("ok")),
            "status": res.get("status"),
            "reason": res.get("reason", ""),
            "checked_at": datetime.now().isoformat(),
        }
        save_viral_playbook(pb)
    except Exception as e:
        print(f"[PerformanceTracker] Aviso guardando estado YT Analytics en playbook: {e}")

    if not res.get("ok"):
        print(f"[PerformanceTracker] YT Analytics: {res.get('status')} — {res.get('reason')}")
        return res

    metrics_map = res.get("metrics") or {}
    updated = 0
    for r in records:
        yid = r.get("youtube_video_id")
        if yid and yid in metrics_map:
            m = metrics_map[yid]
            r["avg_view_percentage"] = m.get("avg_view_percentage")
            r["avg_view_duration_sec"] = m.get("avg_view_duration_sec")
            r["shares_live"] = m.get("shares")
            r["subscribers_gained"] = m.get("subscribers_gained")
            r["analytics_synced_at"] = datetime.now().isoformat()
            updated += 1
    if updated > 0:
        _save_records(records)
    return {**res, "updated": updated}


def fetch_pending_metrics(max_fetch: int = 10) -> int:
    """
    Actualiza métricas reales de YouTube Data API, TikTok, YouTube Analytics (si hay scope)
    y fallback yt-dlp para capturar snapshots 1h / 6h / 24h / 48h / 7d.
    """
    try:
        sync_live_channel_metrics(limit=max(25, max_fetch * 3))
    except Exception as e:
        print(f"[PerformanceTracker] Error en sync_live_channel_metrics: {e}")

    try:
        from .learning_engine import sync_tiktok_insights_to_playbook
        tt_res = sync_tiktok_insights_to_playbook()
        if not tt_res.get("ok"):
            print(f"[PerformanceTracker] TikTok sync aviso: {tt_res.get('reason')}")
    except Exception as e:
        print(f"[PerformanceTracker] Error en sync_tiktok_insights_to_playbook: {e}")

    try:
        sync_youtube_analytics_retention(limit=max(25, max_fetch * 3))
    except Exception as e:
        print(f"[PerformanceTracker] Error en sync_youtube_analytics_retention: {e}")

    records = _load_records()
    now = datetime.now(timezone.utc)
    now_local = datetime.now()
    updated = 0

    for rec in records:
        snaps = rec.setdefault("snapshots", _default_snapshots())
        for k, _ in SNAPSHOT_WINDOWS:
            snaps.setdefault(k, None)

        published_at_str = rec.get("published_at", "")
        if not published_at_str:
            continue
        try:
            published_at = datetime.fromisoformat(published_at_str.replace("Z", "+00:00"))
            if published_at.tzinfo is None:
                published_at = published_at.astimezone()
            published_at = published_at.astimezone(timezone.utc)
        except ValueError:
            continue

        age_hours = (now - published_at).total_seconds() / 3600
        needs_24h = age_hours >= 23.0 and not rec.get("metrics_fetched_at")
        needs_48h = age_hours >= 47.0 and snaps.get("48h") is None
        needs_7d = age_hours >= 167.0 and snaps.get("7d") is None
        if not (needs_24h or needs_48h or needs_7d):
            continue

        url = rec.get("youtube_url", "")
        if not url or "youtu" not in url:
            continue

        try:
            res = subprocess.run([
                sys.executable, "-m", "yt_dlp",
                "--impersonate", "chrome",
                "--skip-download",
                "--print", "%(view_count)s\t%(like_count)s\t%(comment_count)s",
                url
            ], capture_output=True, text=True, timeout=20)

            if res.returncode == 0 and res.stdout.strip():
                parts = res.stdout.strip().split("\t")
                v = int(parts[0]) if len(parts) > 0 and parts[0].isdigit() else None
                l = int(parts[1]) if len(parts) > 1 and parts[1].isdigit() else None
                c = int(parts[2]) if len(parts) > 2 and parts[2].isdigit() else None
                eng_rate = round(((l or 0) + (c or 0) * 3) / max(v or 0, 1), 4) if (v or 0) > 0 else 0.0
                if needs_24h:
                    rec["views_24h"] = v
                    rec["likes_24h"] = l
                    rec["comments_24h"] = c
                    rec["engagement_rate_24h"] = eng_rate
                    rec["metrics_fetched_at"] = now.isoformat()
                snap_payload = {
                    "views": v,
                    "likes": l,
                    "comments": c,
                    "vph": round((v or 0) / max(age_hours, 0.5), 1),
                    "engagement_rate": eng_rate,
                    "tiktok_views": rec.get("tiktok_views"),
                    "tiktok_likes": rec.get("tiktok_likes"),
                    "avg_view_percentage": rec.get("avg_view_percentage"),
                    "captured_at": now_local.isoformat(),
                }
                for w_key, w_hours in SNAPSHOT_WINDOWS:
                    if age_hours >= w_hours and snaps.get(w_key) is None:
                        snaps[w_key] = snap_payload
                updated += 1
                print(f"[PerformanceTracker] Métricas actualizadas: {rec.get('title','')[:40]} — {v} vistas (engagement: {eng_rate:.3f})")
        except Exception as e:
            print(f"[PerformanceTracker] Error obteniendo métricas para {url}: {e}")

        if updated >= max_fetch:
            break

    if updated > 0:
        _save_records(records)
    return updated

def get_performance_context_for_playbook() -> str:
    """
    Genera un bloque de texto inyectable en el prompt del Learning Engine
    con los top performers y bottom performers reales del canal.
    """
    records = _load_records()
    # Solo considerar registros con métricas reales
    with_metrics = [r for r in records if r.get("views_24h") is not None]
    if not with_metrics:
        return ""

    with_metrics.sort(key=lambda x: x.get("views_24h", 0), reverse=True)
    top = with_metrics[:3]
    bottom = with_metrics[-3:] if len(with_metrics) > 3 else []

    lines = ["Rendimiento real de nuestros vídeos publicados (primeras 24h):"]
    lines.append("TOP PERFORMERS:")
    for r in top:
        eng_rate = r.get("engagement_rate_24h") or 0
        angle = classify_clip_angle(r.get("title", ""))
        lines.append(
            f"  - '{r['title'][:50]}' [{angle}]: {r['views_24h']} vistas"
            f", {r.get('likes_24h', '?')} likes, engagement={eng_rate:.3f}"
        )

    if bottom:
        lines.append("BOTTOM PERFORMERS:")
        for r in bottom:
            angle = classify_clip_angle(r.get("title", ""))
            lines.append(
                f"  - '{r['title'][:50]}' [{angle}]: {r['views_24h']} vistas"
                f", {r.get('likes_24h', '?')} likes"
            )

    return "\n".join(lines)


ANGLE_CATALOG: Dict[str, tuple[str, ...]] = {
    "fisicas_motor": (
        "física", "fisica", "physics", "agua", "water", "rage", "rage 9", "colision",
        "colisión", "deformacion", "deformación", "choque", "crash", "ragdoll",
        "mecanica", "mecánica", "mecanicas", "mecánicas", "agarre", "animacion",
        "animación", "conduccion", "conducción", "disparo", "combate", "pelea",
        " ia ", "npc", "npcs", "destruccion", "destrucción"
    ),
    "reaccion_streamer": (
        "reaccion", "reacción", "reaction", "reacts", "xqc", "ibai", "rubius", "elrubius",
        "illojuan", "xokas", "elxokas", "willyrex", "auron", "auronplay", "thegrefg",
        "grefg", "vegetta", "vegetta777", "djmariio", "streamer", "streamers",
        "directo", "flipa", "alucina", "prueba", "jugando"
    ),
    "policia_caos": (
        "policia", "policía", "police", "chase", "persecucion", "persecución",
        "swat", "estrellas", "wanted", "caos", "chaos", "tiroteo", "atraco",
        "escape", "huida", "arresto"
    ),
    "historia_misiones": (
        "mision", "misión", "mission", "missions", "prologo", "prólogo", "prologue",
        "intro", "lucia", "lucía", "jason", "historia", "story", "campaña", "final",
        "walkthrough"
    ),
    "comparativa_tecnica": (
        "ps5", "ps5 pro", "xbox", "fps", " vs ", "comparativa", "comparison", "graficos",
        "gráficos", "graphics", "4k", "digital foundry", "elanalistadebits", "ray tracing", "rtx"
    ),
    "secretos_detalles": (
        "secreto", "secretos", "secret", "secrets", "oculto", "ocultos", "hidden",
        "easter egg", "easter eggs", "detalle", "detalles", "detail", "details",
        "mapa", "map", "leonida", "vice city", "curiosidad", "curiosidades",
        "loot", "ubicacion", "ubicación", "truco", "trucos", "dinero"
    ),
    "realismo_inmersion": (
        "real life", "looks real", "too real", "realistic", "realism", "realismo",
        "insane", "mindblowing", "mind blowing", "incredible", "amazing",
        "open world", "mundo abierto", "inmersion", "inmersión", "density",
        "next gen", "next-gen", "absurdly"
    ),
    "tips_guias": (
        "tip", "tips", "trick", "tricks", "guide", "how to", "where to find",
        "best weapon", "best car", "legendary weapon", "rare car", "money glitch",
        "fast cash", "loadout", "unlock", "how to get", "how to find",
        "guia", "guía", "consejo", "consejos", "mejor arma", "mejor coche",
        "arma legendaria", "coche raro", "dinero rapido", "dinero rápido",
        "como conseguir", "cómo conseguir", "como encontrar", "cómo encontrar",
        "desbloquear", "spot", "spots", "farm", "grinding"
    ),
}

ANGLE_LABELS: Dict[str, str] = {
    "fisicas_motor": "Físicas, Mecánicas y Motor RAGE 9",
    "reaccion_streamer": "Streamers y Momentos Virales",
    "policia_caos": "Persecuciones Policiales y Caos",
    "historia_misiones": "Historia, Misiones y Protagonistas",
    "comparativa_tecnica": "Comparativas Técnicas y Gráficos PS5 Pro",
    "secretos_detalles": "Secretos, Mapa y Detalles Ocultos",
    "realismo_inmersion": "Realismo, Mundo Abierto e Inmersión",
    "tips_guias": "Tips, Guías y Ubicaciones de Loot",
    "gameplay_general": "Gameplay General",
}


def classify_clip_angle(title: str, uploader: str = "") -> str:
    """Clasifica el ángulo temático de un vídeo por su título y uploader."""
    combined = f" {(title or '').lower()} {(uploader or '').lower()} "
    for angle, kws in ANGLE_CATALOG.items():
        if any(kw in combined for kw in kws):
            return angle
    return "gameplay_general"


def sync_live_channel_metrics(limit: int = 12) -> List[Dict[str, Any]]:
    """
    Consulta métricas en vivo (vistas, likes, comentarios y velocidad vistas/h)
    de los vídeos recientes de @GTAVIHubExtra vía YouTube Data API v3 y actualiza
    performance_records.json sin esperar 23h.
    """
    from .youtube_analytics import fetch_recent_videos
    from datetime import timezone

    recent = fetch_recent_videos(limit=limit)
    if not recent:
        return []

    records = _load_records()
    by_id = {r.get("video_id"): r for r in records if r.get("video_id")}
    by_yt_id = {}
    for r in records:
        yt_id = r.get("youtube_video_id") or _extract_youtube_id(r.get("youtube_url", ""))
        if yt_id:
            r["youtube_video_id"] = yt_id
            by_yt_id[yt_id] = r
    now_utc = datetime.now(timezone.utc)
    now_local = datetime.now()
    live_items: List[Dict[str, Any]] = []

    for v in recent:
        vid = v.get("id")
        if not vid:
            continue
        views = int(v.get("views") or 0)
        likes = int(v.get("likes") or 0)
        comments = int(v.get("comments") or 0)
        pub_raw = v.get("published_at") or ""
        age_hours = 1.0
        if pub_raw:
            try:
                pub_dt = datetime.fromisoformat(pub_raw.replace("Z", "+00:00"))
                if pub_dt.tzinfo is None:
                    pub_dt = pub_dt.replace(tzinfo=timezone.utc)
                age_hours = max(0.25, (now_utc - pub_dt).total_seconds() / 3600.0)
            except Exception:
                age_hours = 1.0

        vph = round(views / max(age_hours, 0.5), 1)
        eng_score = likes + (comments * 3)
        eng_rate = round(eng_score / max(views, 1), 4) if views > 0 else 0.0
        angle = classify_clip_angle(v.get("title", ""))

        entry = by_id.get(vid) or by_yt_id.get(vid)
        if entry is None:
            entry = {
                "video_id": vid,
                "youtube_video_id": vid,
                "title": v.get("title", ""),
                "youtube_url": v.get("url", f"https://youtu.be/{vid}"),
                "base_score": 0,
                "velocity_vpd": 0.0,
                "days_old": int(age_hours // 24),
                "is_short": True,
                "target_channel": "extra",
                "published_at": pub_raw or now_local.isoformat(),
                "metrics_fetched_at": None,
                "views_24h": None,
                "likes_24h": None,
                "comments_24h": None,
                "experiment": {
                    "source_type": "native_short" if (v.get("duration_sec") is None or float(v.get("duration_sec") or 0) <= 65) else "16:9_multibeat",
                    "preset": "D_89%",
                    "has_frame0_cover": False,
                    "duration_sec": v.get("duration_sec"),
                    "topic": angle,
                    "publish_slot": (pub_raw[11:16] if len(pub_raw) >= 16 else now_local.strftime("%H:%M")),
                },
                "snapshots": {"6h": None, "24h": None, "48h": None},
            }
            records.append(entry)
            by_id[vid] = entry
            by_yt_id[vid] = entry

        entry["youtube_video_id"] = vid
        if v.get("title") and (not entry.get("title") or entry.get("title") == entry.get("original_title")):
            entry["title"] = v.get("title")
        entry["views_live"] = views
        entry["likes_live"] = likes
        entry["comments_live"] = comments
        entry["engagement_rate_live"] = eng_rate
        entry["views_per_hour"] = vph
        entry["age_hours"] = round(age_hours, 2)
        entry["angle"] = angle
        entry["last_live_sync_at"] = now_local.isoformat()
        exp = entry.setdefault("experiment", {})
        if v.get("duration_sec") is not None and exp.get("duration_sec") is None:
            exp["duration_sec"] = v.get("duration_sec")

        snaps = entry.setdefault("snapshots", _default_snapshots())
        for w_key, _ in SNAPSHOT_WINDOWS:
            snaps.setdefault(w_key, None)
        snap_payload = {
            "views": views,
            "likes": likes,
            "comments": comments,
            "vph": vph,
            "engagement_rate": eng_rate,
            "tiktok_views": entry.get("tiktok_views"),
            "tiktok_likes": entry.get("tiktok_likes"),
            "avg_view_percentage": entry.get("avg_view_percentage"),
            "captured_at": now_local.isoformat(),
        }
        for w_key, w_hours in SNAPSHOT_WINDOWS:
            if age_hours >= w_hours and snaps.get(w_key) is None:
                snaps[w_key] = snap_payload

        if age_hours >= 23.0 and entry.get("views_24h") is None:
            entry["views_24h"] = views
            entry["likes_24h"] = likes
            entry["comments_24h"] = comments
            entry["engagement_rate_24h"] = eng_rate
            entry["metrics_fetched_at"] = now_local.isoformat()

        live_items.append({
            "video_id": vid,
            "title": v.get("title", ""),
            "url": v.get("url", f"https://youtu.be/{vid}"),
            "views": views,
            "likes": likes,
            "comments": comments,
            "age_hours": round(age_hours, 1),
            "views_per_hour": vph,
            "engagement_score": eng_score,
            "angle": angle,
            "launch_rank": round(vph * 2.0 + eng_score * 5.0 + views * 0.25, 2),
        })

    _save_records(records)
    live_items.sort(key=lambda x: x["launch_rank"], reverse=True)
    return live_items


def detect_and_apply_winning_angles(limit: int = 12) -> Dict[str, Any]:
    """
    Detecta qué clips y ángulos están rindiendo mejor en las últimas horas y
    actualiza data/viral_playbook.json para replicar ese ángulo en las próximas rondas.
    """
    live_items = sync_live_channel_metrics(limit=limit)
    if not live_items:
        return {"ok": False, "reason": "Sin datos recientes en YouTube Data API.", "top_clips": []}

    winner = live_items[0]
    win_angle = winner["angle"]
    # Si el #1 es gameplay_general pero hay un candidato en el top con ángulo específico y tracción relevante, considerarlo
    if win_angle == "gameplay_general":
        for cand in live_items[1:4]:
            if cand["angle"] != "gameplay_general" and cand["views"] > 0:
                win_angle = cand["angle"]
                break

    # Escudo Anti-Monocultura / Saturación de Contenido:
    # Si este ángulo ya acapara >= 2 de los últimos 4 vídeos en el canal, rotar al siguiente mejor
    # clip con un ángulo fresco para mantener la variedad editorial y no cansar a la audiencia.
    try:
        from .config import PROCESSED_FILE
        import json
        if PROCESSED_FILE.exists():
            with open(PROCESSED_FILE, "r", encoding="utf-8") as f:
                hist = json.load(f)
                recent_pub = [e for e in hist if e.get("status") in ("completed", "published_via_copilot")][-5:]
                recent_published_angles = [
                    classify_clip_angle(e.get("title") or e.get("original_title") or "", e.get("creator") or "")
                    for e in recent_pub
                ]
                if recent_published_angles.count(win_angle) >= 2:
                    for cand in live_items:
                        c_angle = cand.get("angle")
                        if c_angle != win_angle and c_angle != "gameplay_general" and recent_published_angles.count(c_angle) < 2:
                            winner = cand
                            win_angle = c_angle
                            break
    except Exception as e:
        print(f"[PerformanceTracker] Warning evaluando rotación anti-monocultura: {e}")

    priority_kws = list(ANGLE_CATALOG.get(win_angle, ()))[:10]
    angle_label = ANGLE_LABELS.get(win_angle, win_angle)

    try:
        from .learning_engine import load_viral_playbook, save_viral_playbook
        pb = load_viral_playbook()
        heur = pb.setdefault("active_heuristics", {})
        plat_alphas = pb.setdefault("platform_alphas", {})
        plat_alphas["youtube"] = {
            "priority_angle": win_angle,
            "priority_angle_label": angle_label,
            "priority_keywords": priority_kws,
            "winning_clip": {
                "video_id": winner["video_id"],
                "title": winner["title"],
                "views": winner["views"],
                "views_per_hour": winner["views_per_hour"],
                "likes": winner["likes"],
                "comments": winner["comments"],
            },
            "last_winner_sync": datetime.now().isoformat(),
        }
        heur["priority_angle"] = win_angle
        heur["priority_angle_label"] = angle_label
        tt_kws = (plat_alphas.get("tiktok") or {}).get("priority_keywords") or []
        merged_global = []
        for kw in list(priority_kws[:6]) + list(tt_kws[:6]):
            if kw not in merged_global:
                merged_global.append(kw)
        heur["priority_keywords"] = merged_global[:12] if merged_global else priority_kws
        heur["winning_clip"] = plat_alphas["youtube"]["winning_clip"]
        heur["last_winner_sync"] = plat_alphas["youtube"]["last_winner_sync"]
        save_viral_playbook(pb)
    except Exception as e:
        print(f"[PerformanceTracker] Warning actualizando playbook ganador: {e}")

    return {
        "ok": True,
        "winner": winner,
        "priority_angle": win_angle,
        "priority_angle_label": angle_label,
        "priority_keywords": priority_kws,
        "top_clips": live_items[:5],
    }


def _looks_spanish_title(title: str) -> bool:
    t = f" {(title or '').lower()} "
    return any(tok in t for tok in (" cómo ", " como ", " dónde ", " donde ", " gratis", " oculto", " oculta", " secreto", " coche", " arma", " dinero", " en gta", " de gta", " las ", " los ", " este ", " esta ", "#gta6"))


def sanitize_performance_records(save: bool = True) -> Dict[str, Any]:
    """
    Sanea data/performance_records.json eliminando datos sucios que corrompen el bucle cerrado:
    1. Purga youtube_video_id inválidos (ej. 'Omitido por límite diario').
    2. Fusiona registros duplicados por youtube_video_id (conservando título ES, retención, TikTok y snapshots).
    3. Elimina stubs huérfanos antiguos sin youtube_video_id ni vistas en YT/TT.
    4. Rellena source_type='unknown'/faltante y normaliza angle/topic.
    """
    records = _load_records()
    before_count = len(records)
    invalid_yt_fixed = 0
    stubs_removed = 0
    merged_dups = 0
    source_fixed = 0

    by_yt: Dict[str, Dict[str, Any]] = {}
    cleaned: List[Dict[str, Any]] = []

    def _merge_into(base: Dict[str, Any], extra: Dict[str, Any]) -> None:
        # Preferir título en español normalizado sobre título crudo en inglés
        t_base = base.get("title") or ""
        t_ext = extra.get("title") or ""
        if t_ext and _looks_spanish_title(t_ext) and not _looks_spanish_title(t_base):
            if t_base and not base.get("original_title"):
                base["original_title"] = t_base
            base["title"] = t_ext
        elif t_ext and not t_base:
            base["title"] = t_ext
        if extra.get("original_title") and not base.get("original_title"):
            base["original_title"] = extra["original_title"]

        for num_k in ("views_live", "views_24h", "likes_live", "likes_24h", "comments_live", "comments_24h", "tiktok_views", "tiktok_likes", "tiktok_comments", "tiktok_saves", "shares_live", "subscribers_gained"):
            ev = extra.get(num_k)
            bv = base.get(num_k)
            if ev is not None and (bv is None or float(ev) > float(bv)):
                base[num_k] = ev
        for opt_k in ("avg_view_percentage", "avg_view_duration_sec", "analytics_synced_at", "tiktok_url", "tiktok_video_id", "x_url", "youtube_url", "metrics_fetched_at", "last_live_sync_at"):
            if extra.get(opt_k) is not None and base.get(opt_k) is None:
                base[opt_k] = extra[opt_k]

        b_exp = base.setdefault("experiment", {})
        e_exp = extra.get("experiment") or {}
        for ek, ev in e_exp.items():
            if ev is None:
                continue
            if ek == "source_type" and b_exp.get(ek) in (None, "", "unknown") and ev != "unknown":
                b_exp[ek] = ev
            elif b_exp.get(ek) is None:
                b_exp[ek] = ev

        b_snaps = base.setdefault("snapshots", _default_snapshots())
        for sk, sv in (extra.get("snapshots") or {}).items():
            if sv and not b_snaps.get(sk):
                b_snaps[sk] = sv

    for raw in records:
        if not isinstance(raw, dict):
            continue
        r = dict(raw)
        yid = r.get("youtube_video_id")
        if yid and not _is_valid_yt_id(str(yid)):
            extracted = _extract_youtube_id(str(r.get("youtube_url") or ""))
            r["youtube_video_id"] = extracted or None
            if not extracted:
                r["youtube_url"] = ""
            invalid_yt_fixed += 1
        elif not yid and r.get("youtube_url"):
            extracted = _extract_youtube_id(str(r.get("youtube_url") or ""))
            if extracted:
                r["youtube_video_id"] = extracted
            else:
                r["youtube_url"] = ""
                invalid_yt_fixed += 1

        has_any_metric = any(
            r.get(k) is not None
            for k in ("views_live", "views_24h", "tiktok_views", "avg_view_percentage")
        )
        if not r.get("youtube_video_id") and not has_any_metric:
            stubs_removed += 1
            continue

        exp = r.setdefault("experiment", {})
        if exp.get("source_type") in (None, "", "unknown"):
            exp["source_type"] = "native_short" if r.get("is_short", True) else "16:9_multibeat"
            source_fixed += 1
        if not r.get("angle") or r.get("angle") == "MISSING":
            r["angle"] = classify_clip_angle(r.get("title") or "")
        if not exp.get("topic") or exp.get("topic") in ("filtracion_misterio", "gameplay_puro"):
            exp["topic"] = r["angle"]

        yid_clean = r.get("youtube_video_id")
        if yid_clean:
            if yid_clean in by_yt:
                _merge_into(by_yt[yid_clean], r)
                merged_dups += 1
                continue
            by_yt[yid_clean] = r
        cleaned.append(r)

    if save and (invalid_yt_fixed or stubs_removed or merged_dups or source_fixed):
        _save_records(cleaned)

    return {
        "before": before_count,
        "after": len(cleaned),
        "invalid_yt_fixed": invalid_yt_fixed,
        "stubs_removed": stubs_removed,
        "merged_dups": merged_dups,
        "source_fixed": source_fixed,
    }


def classify_distribution_vs_retention(rec: Dict[str, Any], p75_views: int = 350) -> str:
    """
    Distingue automáticamente si un clip falló por empaquetado/distribución, por gancho/ritmo
    o si es un ganador escalable:
      - ganador_escalable:  vistas >= max(500, p75) y retención >= 75% (o vistas >= 1000 sin dato AVP)
      - fallo_distribucion: bajas vistas (< max(150, p75)) PERO retención >= 75%
      - fallo_gancho_ritmo: retención < 50%
      - en_observacion:     resto (tracción media o sin retención todavía)
    """
    eff_views = _effective_views(rec)
    yt_views = int(rec.get("views_live") if rec.get("views_live") is not None else (rec.get("views_24h") or 0))
    avp = rec.get("avg_view_percentage")
    win_bar = max(500, int(p75_views or 0))
    low_bar = max(150, int(p75_views or 0))

    if avp is not None:
        avp_f = float(avp)
        if eff_views >= win_bar and avp_f >= 75.0:
            return "ganador_escalable"
        if avp_f >= 75.0 and (yt_views < low_bar or eff_views < low_bar):
            return "fallo_distribucion"
        if avp_f < 50.0:
            return "fallo_gancho_ritmo"
        return "en_observacion"
    if eff_views >= max(1000, win_bar):
        return "ganador_escalable"
    return "en_observacion"


def detect_outliers(min_records: int = 6) -> Dict[str, Any]:
    """
    Detecta outliers y evalúa cada ángulo por su rendimiento NETO (mediana + retención),
    garantizando que ningún ángulo aparezca a la vez en winning_angles y losing_angles
    y que clips con retención >= 75% (fallo de distribución) no marquen el tema como perdedor.
    """
    records = _load_records()
    with_metrics = [
        r for r in records
        if (r.get("views_live") is not None or r.get("views_24h") is not None)
        and int(r.get("views_live") if r.get("views_live") is not None else (r.get("views_24h") or 0)) > 0
    ]
    if len(with_metrics) < min_records:
        return {"ok": False, "reason": f"Insuficientes registros con metricas ({len(with_metrics)}/{min_records})"}

    def _yt_v(rec: Dict[str, Any]) -> int:
        return int(rec.get("views_live") if rec.get("views_live") is not None else (rec.get("views_24h") or 0))

    views_list = sorted(_yt_v(r) for r in with_metrics)
    median_views = views_list[len(views_list) // 2]
    if median_views <= 0:
        return {"ok": False, "reason": "Mediana de vistas es 0"}

    positive_outliers = [r for r in with_metrics if _yt_v(r) > median_views * 2.0]
    negative_outliers = [r for r in with_metrics if _yt_v(r) < median_views * 0.3]

    # Evaluar por ángulo usando mediana neta y retención (cero contradicciones boost vs penalize)
    by_angle: Dict[str, List[Dict[str, Any]]] = {}
    for r in with_metrics:
        ang = r.get("angle") or classify_clip_angle(r.get("title", ""))
        by_angle.setdefault(ang, []).append(r)

    winning_angles: List[str] = []
    losing_angles: List[str] = []
    for ang, grp in by_angle.items():
        if ang == "gameplay_general":
            continue
        ang_views = sorted(_yt_v(x) for x in grp)
        ang_median = ang_views[len(ang_views) // 2]
        ang_max = max(ang_views)
        avps = [float(x["avg_view_percentage"]) for x in grp if x.get("avg_view_percentage") is not None]
        mean_avp = (sum(avps) / len(avps)) if avps else None

        if ang_median > median_views * 1.5 or (ang_max >= 1000 and ang_median >= median_views):
            winning_angles.append(ang)
        elif len(grp) >= 2 and ang_median < median_views * 0.5 and ang_max < 500:
            # Si la retención media es >= 75%, el problema es distribución/empaquetado, NO tema muerto
            if mean_avp is None or mean_avp < 75.0:
                losing_angles.append(ang)

    # Invariante estricto: jamás solapar winning_angles y losing_angles
    win_set = set(winning_angles)
    losing_angles = [a for a in losing_angles if a not in win_set]

    return {
        "ok": True,
        "total_records": len(with_metrics),
        "median_views": median_views,
        "positive_outliers": len(positive_outliers),
        "negative_outliers": len(negative_outliers),
        "winning_angles": winning_angles,
        "losing_angles": losing_angles,
        "top_performer": max(with_metrics, key=_yt_v) if with_metrics else None,
        "worst_performer": min(with_metrics, key=_yt_v) if with_metrics else None,
    }


def recalibrate_scoring_weights() -> Dict[str, Any]:
    """
    Feedback Loop autonomo: analiza outliers por rendimiento neto y ajusta el playbook
    garantizando cero contradicciones entre boosted_angles y penalized_angles.
    """
    from .config import ENABLE_FEEDBACK_LOOP
    if not ENABLE_FEEDBACK_LOOP:
        return {"ok": False, "reason": "ENABLE_FEEDBACK_LOOP desactivado"}

    analysis = detect_outliers()
    if not analysis.get("ok"):
        return analysis

    winning = list(analysis.get("winning_angles", []))
    losing = [a for a in analysis.get("losing_angles", []) if a not in set(winning)]
    median = analysis.get("median_views", 0)

    if not winning and not losing:
        return {"ok": True, "action": "no_adjustment", "reason": "Sin outliers claros"}

    try:
        from .learning_engine import load_viral_playbook, save_viral_playbook
        pb = load_viral_playbook()
        fb = pb.setdefault("feedback_loop", {})
        fb["last_run"] = datetime.now().isoformat()
        fb["median_views_24h"] = median
        fb["total_records_analyzed"] = analysis["total_records"]

        # Reemplazar siempre ambas listas de forma mutuamente excluyente (nunca arrastrar contradicciones viejas)
        fb["boosted_angles"] = winning
        fb["penalized_angles"] = losing

        # Inyectar keywords de angulos ganadores en priority_keywords del playbook
        heur = pb.setdefault("active_heuristics", {})
        existing_kws = list(heur.get("priority_keywords", []))
        for angle in winning:
            angle_kws = list(ANGLE_CATALOG.get(angle, ()))[:5]
            for kw in angle_kws:
                if kw not in existing_kws:
                    existing_kws.append(kw)
        heur["priority_keywords"] = existing_kws[:15]

        # Nunca meter palabras clave nucleares de guías en español dentro de avoid_keywords
        protected_core = {
            "cómo", "como", "consigue", "conseguir", "coche", "coches", "gratis",
            "arma", "dinero", "secreto", "oculto", "oculta", "mapa", "leonida", "gta6",
        }
        cur_avoid = [
            kw for kw in (heur.get("avoid_keywords") or [])
            if str(kw).lower() not in protected_core and str(kw) not in ANGLE_LABELS.values()
        ]
        heur["avoid_keywords"] = cur_avoid[:8]

        save_viral_playbook(pb)
        action = f"boost={winning}, penalize={losing}"
        print(f"[Feedback Loop] Recalibrado: {action} (mediana={median} vistas)")
        return {"ok": True, "action": action, "median": median, "analysis": analysis}

    except Exception as e:
        print(f"[Feedback Loop] Error recalibrando: {e}")
        return {"ok": False, "reason": str(e)}


def format_winner_replication_report(summary: Dict[str, Any]) -> str:
    """Formatea el informe táctico de clips ganadores, diagnóstico A/B y réplica para Telegram."""
    if not summary.get("ok"):
        return f"⚠️ *Radar de Ganadores:* {summary.get('reason', 'Sin métricas disponibles aún.')}"

    top_clips = summary.get("top_clips", [])
    winner = summary.get("winner", {})
    label = summary.get("priority_angle_label", "Gameplay")
    lines = [
        "🏆 *RADAR DE CLIPS GANADORES & RÉPLICA AUTOMÁTICA*",
        "═" * 34,
        f"🎯 *Ángulo ganador actual:* `{label}`",
        "_(El selector IA prioriza (+22 pts) temas >=P75 y penaliza (-35 pts) temas muertos)_\n",
        "📊 *Top rendimiento reciente (@GTAVIHubExtra):*",
    ]
    for idx, c in enumerate(top_clips[:4], 1):
        medal = "🥇" if idx == 1 else ("🥈" if idx == 2 else ("🥉" if idx == 3 else "•"))
        title_clean = str(c.get("title", "")).replace("*", "").replace("`", "")[:46]
        lines.append(
            f"{medal} *{title_clean}*\n"
            f"   👁 `{c['views']}` (`{c['views_per_hour']}/h`) | ❤️ `{c['likes']}` | 💬 `{c['comments']}` | _{c['age_hours']}h_"
        )

    ab = compute_topic_and_experiment_diagnostics(days=30)
    if ab.get("ok"):
        lines.append(f"\n🧪 *Diagnóstico A/B (Mediana={ab.get('median_views',0)} | P75={ab.get('p75_views',0)}):*")
        if ab.get("by_duration"):
            lines.append("• ⏱️ Duración: " + " | ".join(f"`{k}`:{v['avg_views']}({v['clips']})" for k, v in list(ab["by_duration"].items())[:4]))
        if ab.get("by_upload_channel"):
            lines.append("• 📤 Canal: " + " | ".join(f"`{k}`:{v['avg_views']}({v['clips']})" for k, v in list(ab["by_upload_channel"].items())[:3]))
        if ab.get("penalized_topics"):
            lines.append(f"• 🚫 Temas muertos penalizados: `{', '.join(ab['penalized_topics'])}`")

    if winner.get("url"):
        lines.append(f"\n🔗 *Clip #1:* {winner['url']}")
    return "\n".join(lines)


def detect_cross_platform_opportunities(min_views_yt: int = 5000) -> List[Dict[str, Any]]:
    """
    Detecta clips que rindieron bien en YouTube pero no se publicaron en TikTok (o viceversa).
    Retorna lista de oportunidades de re-publicación cross-platform.
    """
    records = _load_records()
    opportunities = []

    for rec in records:
        views_yt = rec.get("views_24h") or 0
        tiktok_views = rec.get("tiktok_views") or 0
        title = rec.get("title", "")
        video_id = rec.get("video_id", "")
        published_at = rec.get("published_at", "")

        if not video_id or not title:
            continue

        # Clip exitoso en YouTube pero sin presencia significativa en TikTok
        if views_yt >= min_views_yt and tiktok_views < 500:
            opportunities.append({
                "video_id": video_id,
                "title": title,
                "youtube_views": views_yt,
                "tiktok_views": tiktok_views,
                "gap": "youtube_to_tiktok",
                "reason": f"YT={views_yt} vistas pero TT={tiktok_views}. Re-publicar en TikTok.",
                "published_at": published_at,
            })

        # Clip exitoso en TikTok pero bajo en YouTube
        if tiktok_views >= 10000 and views_yt < 1000:
            opportunities.append({
                "video_id": video_id,
                "title": title,
                "youtube_views": views_yt,
                "tiktok_views": tiktok_views,
                "gap": "tiktok_to_youtube",
                "reason": f"TT={tiktok_views} vistas pero YT={views_yt}. Re-publicar en YouTube.",
                "published_at": published_at,
            })

    opportunities.sort(key=lambda x: max(x["youtube_views"], x["tiktok_views"]), reverse=True)
    return opportunities[:5]


def format_cross_platform_report() -> str:
    """Genera un reporte Telegram de oportunidades cross-platform."""
    opps = detect_cross_platform_opportunities()
    if not opps:
        return "✅ *Cross-Platform:* Sin asimetrías significativas detectadas."

    lines = [
        "🔄 *OPORTUNIDADES CROSS-PLATFORM DETECTADAS*",
        "═" * 34,
    ]
    for o in opps:
        title_clean = str(o["title"]).replace("*", "").replace("`", "")[:45]
        lines.append(
            f"• *{title_clean}*\n"
            f"   📊 YT: `{o['youtube_views']}` | TT: `{o['tiktok_views']}`\n"
            f"   💡 _{o['reason']}_"
        )
    return "\n".join(lines)


def diagnose_underperformers(views_threshold: int = 500, max_diagnose: int = 4) -> Dict[str, Any]:
    """
    Auto-diagnostica clips con bajo rendimiento, identifica la causa raiz con Gemini
    y aplica correcciones al playbook para que no se repita el patron.

    Ciclo cerrado: detectar -> diagnosticar -> corregir -> continuar.
    """
    records = _load_records()
    with_metrics = [
        r for r in records
        if r.get("views_24h") is not None and r["views_24h"] >= 0
    ]
    if len(with_metrics) < 3:
        return {"ok": False, "reason": "Insuficientes registros para diagnosticar"}

    views_list = sorted([r["views_24h"] for r in with_metrics])
    median_views = views_list[len(views_list) // 2] if views_list else 0

    # Umbral dinamico: el peor entre el threshold fijo y 0.4x la mediana
    effective_threshold = min(views_threshold, int(median_views * 0.4)) if median_views > 0 else views_threshold
    underperformers = [
        r for r in with_metrics
        if r["views_24h"] < effective_threshold
        and not r.get("diagnosed")
    ]

    if not underperformers:
        return {"ok": True, "action": "no_underperformers", "median": median_views}

    # Top performers como referencia de lo que SI funciona
    top_performers = sorted(with_metrics, key=lambda r: r["views_24h"], reverse=True)[:3]
    top_context = "\n".join(
        f"  - '{r['title'][:60]}': {r['views_24h']} vistas, {r.get('likes_24h', 0)} likes"
        for r in top_performers
    )
    under_context = "\n".join(
        f"  - '{r['title'][:60]}': {r['views_24h']} vistas, {r.get('likes_24h', 0)} likes, angulo={classify_clip_angle(r.get('title', ''))}"
        for r in underperformers[:max_diagnose]
    )

    corrections = []
    try:
        from .translator import get_gemini_client, generate_content_with_retry
        client = get_gemini_client()
        if not client:
            raise ValueError("Gemini no disponible")

        prompt = (
            "Eres el analista de rendimiento del canal GTA VI Hub Spain en YouTube Shorts/TikTok.\n\n"
            f"CLIPS QUE FUNCIONARON (referencia):\n{top_context}\n\n"
            f"CLIPS QUE FRACASARON (<{effective_threshold} vistas/24h):\n{under_context}\n\n"
            f"Mediana del canal: {median_views} vistas/24h.\n\n"
            "Analiza cada clip fracasado y responde SOLO con JSON array:\n"
            '[{"title": "...", "cause": "titulo generico|hook debil|angulo saturado|timing malo|duracion inadecuada|contenido irrelevante", '
            '"fix": "correccion concreta para el playbook", '
            '"avoid_pattern": "patron a evitar en titulos futuros"}]\n'
            "Se breve y accionable. Max 1 frase por campo."
        )

        resp = generate_content_with_retry(
            client=client,
            contents=prompt,
            config={"response_mime_type": "application/json"}
        )
        raw = (getattr(resp, "text", "") or "").strip()
        corrections = json.loads(raw)
        if not isinstance(corrections, list):
            corrections = [corrections]
    except Exception as e:
        # Fallback heuristico sin Gemini
        print(f"[AutoDiagnosis] Gemini no disponible ({e}), usando heuristicas.")
        for r in underperformers[:max_diagnose]:
            title = r.get("title", "")
            dur = float(r.get("duration") or r.get("clip_duration") or 0)
            cause = "titulo generico"
            fix = "Usar titulo con dato especifico y numero"
            if dur > 45:
                cause = "duracion inadecuada"
                fix = "Priorizar clips de 18-28s para Shorts"
            elif dur < 10:
                cause = "duracion inadecuada"
                fix = "Clips demasiado cortos sin contexto"
            elif len(title) < 25:
                cause = "titulo generico"
                fix = "Titulo mas largo con detalle concreto y emoji"
            corrections.append({
                "title": title[:60],
                "cause": cause,
                "fix": fix,
                "avoid_pattern": title[:30].lower()
            })

    # Aplicar correcciones al playbook
    applied = []
    try:
        from .learning_engine import load_viral_playbook, save_viral_playbook
        pb = load_viral_playbook()
        fb = pb.setdefault("feedback_loop", {})
        diagnostics = fb.setdefault("underperformer_diagnostics", [])
        avoid_patterns = fb.get("title_avoid_patterns", [])

        for corr in corrections[:max_diagnose]:
            diag_entry = {
                "timestamp": datetime.now().isoformat(),
                "title": corr.get("title", ""),
                "cause": corr.get("cause", ""),
                "fix": corr.get("fix", ""),
            }
            diagnostics.append(diag_entry)
            applied.append(diag_entry)

            avoid = corr.get("avoid_pattern", "")
            if avoid and len(avoid) > 5 and avoid not in avoid_patterns:
                avoid_patterns.append(avoid)

        fb["title_avoid_patterns"] = avoid_patterns[-15:]
        fb["underperformer_diagnostics"] = diagnostics[-20:]
        fb["last_diagnosis"] = datetime.now().isoformat()
        save_viral_playbook(pb)
    except Exception as e:
        print(f"[AutoDiagnosis] Error actualizando playbook: {e}")

    # Marcar diagnosticados para no repetir
    ids_diagnosed = {r.get("video_id") for r in underperformers[:max_diagnose]}
    for r in records:
        if r.get("video_id") in ids_diagnosed:
            r["diagnosed"] = True
    _save_records(records)

    print(f"[AutoDiagnosis] {len(applied)} clips diagnosticados y correcciones aplicadas al playbook.")
    return {
        "ok": True,
        "action": "diagnosed_and_corrected",
        "diagnosed_count": len(applied),
        "median": median_views,
        "threshold": effective_threshold,
        "corrections": applied,
    }


def _effective_views(rec: Dict[str, Any]) -> int:
    yt_v = rec.get("views_live") if rec.get("views_live") is not None else (rec.get("views_24h") or 0)
    tt_v = rec.get("tiktok_views") or 0
    return int(yt_v or 0) + int(tt_v or 0)


def _duration_bucket(dur: Optional[float]) -> str:
    if dur is None or dur <= 0:
        return "sin_dato"
    if dur <= 15.0:
        return "12-15s"
    if dur <= 19.5:
        return "16-19s"
    if dur <= 35.0:
        return "20-35s"
    return ">35s"


def _title_hook_style(title: str) -> str:
    import re
    t = (title or "").lower()
    if re.search(r"(\$\d|\d+k|\d+\.\d+|#\d+|\d+\s*(mil|millones|minutos|segundos))", t):
        return "cifra"
    if any(k in t for k in ("dónde", "donde", "ubicación", "ubicacion", "mapa", "búnker", "bunker", "mansión", "mansion")):
        return "ubicacion"
    if any(k in t for k in ("bugatti", "ferrari", "rolls", "bravado", "emerus", "fusil", "black eagle", "cuchillo", "arma", "coche", "supercoche")):
        return "modelo_exacto"
    return "otro"


def compute_topic_and_experiment_diagnostics(days: int = 30) -> Dict[str, Any]:
    """
    Calcula mediana, p75, temas muertos (>=3 clips bajo mediana / <300 vistas o <20% retención),
    temas ganadores (>=p75) y tabla A/B por duración, canal de subida y estilo de portada/gancho.
    """
    records = _load_records()
    cutoff = datetime.now(timezone.utc) - timedelta(days=max(1, int(days)))
    scoped: List[Dict[str, Any]] = []
    for r in records:
        if r.get("views_live") is None and r.get("views_24h") is None and r.get("tiktok_views") is None:
            continue
        pub = r.get("published_at") or ""
        in_win = True
        if pub:
            try:
                dt = datetime.fromisoformat(pub.replace("Z", "+00:00"))
                if dt.tzinfo is None:
                    dt = dt.astimezone()
                if dt.astimezone(timezone.utc) < cutoff:
                    in_win = False
            except Exception:
                in_win = True
        if in_win:
            scoped.append(r)

    if not scoped:
        return {
            "ok": False,
            "median_views": 0,
            "p75_views": 0,
            "penalized_topics": [],
            "boosted_topics": [],
            "by_duration": {},
            "by_upload_channel": {},
            "by_hook_style": {},
        }

    vals = sorted(_effective_views(r) for r in scoped)
    median_views = vals[len(vals) // 2]
    p75_views = vals[min(len(vals) - 1, int(len(vals) * 0.75))]
    dead_threshold = max(300, median_views) if median_views > 0 else 300

    topic_records: Dict[str, List[Dict[str, Any]]] = {}
    for r in scoped:
        topic = (r.get("experiment") or {}).get("topic") or r.get("angle") or classify_clip_angle(r.get("title", ""))
        topic_records.setdefault(topic, []).append(r)

    penalized_topics: List[str] = []
    boosted_topics: List[str] = []
    for topic, t_recs in topic_records.items():
        avg_t = sum(_effective_views(x) for x in t_recs) / len(t_recs)
        max_t = max(_effective_views(x) for x in t_recs)
        avps_t = [float(x["avg_view_percentage"]) for x in t_recs if x.get("avg_view_percentage") is not None]
        mean_avp_t = (sum(avps_t) / len(avps_t)) if avps_t else None

        # 1. Ganador primero (media >= P75 o breakout >= 1000 con media respetable)
        if (avg_t >= p75_views and p75_views > 0) or (max_t >= 1000 and avg_t >= median_views):
            boosted_topics.append(topic)
            continue

        # 2. Tema muerto: >=3 clips bajo umbral, SIN breakouts >=500 y SIN retención alta (>=75% es fallo de empaquetado, no tema muerto)
        if len(t_recs) >= 3 and max_t < 500 and (mean_avp_t is None or mean_avp_t < 75.0):
            low_count = sum(
                1 for x in t_recs
                if _effective_views(x) < dead_threshold
                or (x.get("avg_view_percentage") is not None and float(x["avg_view_percentage"]) < 20.0)
            )
            if low_count >= 3:
                penalized_topics.append(topic)

    def _agg_ab(key_fn) -> Dict[str, Dict[str, Any]]:
        buckets: Dict[str, List[Dict[str, Any]]] = {}
        for r in scoped:
            k = key_fn(r)
            buckets.setdefault(k, []).append(r)
        out = {}
        for k, grp in buckets.items():
            v = [_effective_views(x) for x in grp]
            yt_vs = [int(x.get("views_live") if x.get("views_live") is not None else (x.get("views_24h") or 0)) for x in grp]
            tt_vs = [int(x.get("tiktok_views") or 0) for x in grp]
            avps = [float(x["avg_view_percentage"]) for x in grp if x.get("avg_view_percentage") is not None]
            out[k] = {
                "clips": len(v),
                "avg_views": round(sum(v) / len(v), 1),
                "avg_yt_views": round(sum(yt_vs) / len(yt_vs), 1),
                "avg_tt_views": round(sum(tt_vs) / len(tt_vs), 1),
                "avg_retention_pct": round(sum(avps) / len(avps), 1) if avps else None,
                "max_views": max(v),
                "breakout_1k": sum(1 for x in v if x >= 1000),
            }
        return dict(sorted(out.items(), key=lambda kv: kv[1]["avg_views"], reverse=True))

    by_duration = _agg_ab(lambda r: _duration_bucket((r.get("experiment") or {}).get("duration_sec")))
    by_upload_channel = _agg_ab(lambda r: (r.get("experiment") or {}).get("upload_channel") or ("playwright" if r.get("tiktok_views") is not None else "youtube_api"))
    by_hook_style = _agg_ab(lambda r: _title_hook_style(r.get("title") or ""))
    by_frame0_cover = _agg_ab(
        lambda r: "con_cover_f0" if (r.get("experiment") or {}).get("has_frame0_cover") else "movimiento_0s"
    )
    cohort_scoped = [r for r in scoped if (r.get("experiment") or {}).get("cohort")]
    by_cohort: Dict[str, Dict[str, Any]] = {}
    for r in cohort_scoped:
        ck = (r.get("experiment") or {}).get("cohort")
        by_cohort.setdefault(ck, {"_recs": []})["_recs"].append(r)
    for ck, box in list(by_cohort.items()):
        grp = box["_recs"]
        effs = [_effective_views(x) for x in grp]
        yts = [int(x.get("views_live") if x.get("views_live") is not None else (x.get("views_24h") or 0)) for x in grp]
        tts = [int(x.get("tiktok_views") or 0) for x in grp]
        avps = [float(x["avg_view_percentage"]) for x in grp if x.get("avg_view_percentage") is not None]
        shares = sum(int(x.get("shares_live") or 0) for x in grp)
        saves = sum(int(x.get("tiktok_saves") or 0) for x in grp)
        by_cohort[ck] = {
            "clips": len(grp),
            "avg_views": round(sum(effs) / len(effs), 1),
            "avg_yt_views": round(sum(yts) / len(yts), 1),
            "avg_tt_views": round(sum(tts) / len(tts), 1),
            "avg_retention_pct": round(sum(avps) / len(avps), 1) if avps else None,
            "shares": shares,
            "tiktok_saves": saves,
        }

    # Matriz Distribución vs. Retención
    dist_ret_counts = {
        "ganador_escalable": 0,
        "fallo_distribucion": 0,
        "fallo_gancho_ritmo": 0,
        "en_observacion": 0,
    }
    dist_ret_examples: Dict[str, List[str]] = {k: [] for k in dist_ret_counts}
    for r in scoped:
        cat = classify_distribution_vs_retention(r, p75_views=p75_views)
        dist_ret_counts[cat] += 1
        if len(dist_ret_examples[cat]) < 3:
            avp_v = r.get("avg_view_percentage")
            avp_lbl = f"{float(avp_v):.0f}%" if avp_v is not None else "n/a"
            yt_v = int(r.get("views_live") if r.get("views_live") is not None else (r.get("views_24h") or 0))
            dist_ret_examples[cat].append(f"{(r.get('title') or '?')[:32]} (YT:{yt_v}, ret:{avp_lbl})")

    return {
        "ok": True,
        "total_clips": len(scoped),
        "median_views": median_views,
        "p75_views": p75_views,
        "penalized_topics": penalized_topics,
        "boosted_topics": boosted_topics,
        "by_duration": by_duration,
        "by_upload_channel": by_upload_channel,
        "by_hook_style": by_hook_style,
        "by_frame0_cover": by_frame0_cover,
        "by_cohort": by_cohort,
        "distribution_vs_retention": {
            "counts": dist_ret_counts,
            "examples": dist_ret_examples,
        },
    }


def generate_weekly_scorecard(days: int = 7, update_playbook: bool = True) -> Dict[str, Any]:
    """
    Genera un scorecard A/B de los últimos `days` días con Top 3, Bottom 3,
    rendimiento por formato (`source_type`), por tema (`topic`/`angle`), por franja horaria
    y diagnóstico A/B (duración, canal de subida, estilo de gancho y estado de retención).
    """
    records = _load_records()
    cutoff = datetime.now(timezone.utc) - timedelta(days=max(1, int(days)))
    recent: List[Dict[str, Any]] = []

    for r in records:
        pub = r.get("published_at") or ""
        in_window = True
        if pub:
            try:
                dt = datetime.fromisoformat(pub.replace("Z", "+00:00"))
                if dt.tzinfo is None:
                    dt = dt.astimezone()
                if dt.astimezone(timezone.utc) < cutoff:
                    in_window = False
            except Exception:
                in_window = True
        if in_window and (
            r.get("views_live") is not None
            or r.get("views_24h") is not None
            or r.get("tiktok_views") is not None
        ):
            recent.append(r)

    if not recent:
        return {"ok": False, "days": days, "total_clips": 0, "top": [], "bottom": [], "by_topic": {}, "by_source": {}, "by_slot": {}}

    ranked = sorted(recent, key=_effective_views, reverse=True)
    top3 = [
        {
            "title": (r.get("title") or r.get("video_id") or "?")[:55],
            "yt_views": int(r.get("views_live") if r.get("views_live") is not None else (r.get("views_24h") or 0)),
            "tt_views": int(r.get("tiktok_views") or 0),
            "total_views": _effective_views(r),
            "topic": (r.get("experiment") or {}).get("topic") or r.get("angle") or classify_clip_angle(r.get("title", "")),
            "source_type": (r.get("experiment") or {}).get("source_type") or ("native_short" if r.get("is_short") else "16:9_multibeat"),
            "duration_sec": (r.get("experiment") or {}).get("duration_sec"),
        }
        for r in ranked[:3]
    ]
    bottom3 = [
        {
            "title": (r.get("title") or r.get("video_id") or "?")[:55],
            "yt_views": int(r.get("views_live") if r.get("views_live") is not None else (r.get("views_24h") or 0)),
            "tt_views": int(r.get("tiktok_views") or 0),
            "total_views": _effective_views(r),
            "topic": (r.get("experiment") or {}).get("topic") or r.get("angle") or classify_clip_angle(r.get("title", "")),
        }
        for r in (ranked[-3:] if len(ranked) > 3 else [])
    ]

    def _agg_bucket(key_fn) -> Dict[str, Dict[str, Any]]:
        buckets: Dict[str, List[int]] = {}
        for r in recent:
            k = key_fn(r)
            buckets.setdefault(k, []).append(_effective_views(r))
        return {
            k: {"clips": len(vals), "avg_views": round(sum(vals) / len(vals), 1), "total_views": sum(vals)}
            for k, vals in sorted(buckets.items(), key=lambda kv: sum(kv[1]) / len(kv[1]), reverse=True)
        }

    by_topic = _agg_bucket(lambda r: (r.get("experiment") or {}).get("topic") or r.get("angle") or classify_clip_angle(r.get("title", "")))
    by_source = _agg_bucket(lambda r: (r.get("experiment") or {}).get("source_type") or ("native_short" if r.get("is_short") else "16:9_multibeat"))
    by_slot = _agg_bucket(lambda r: ((r.get("experiment") or {}).get("publish_slot") or (r.get("published_at") or "")[11:13] or "??")[:2] + ":00")
    ab_diag = compute_topic_and_experiment_diagnostics(days=max(days, 30))

    yt_analytics_status = None
    try:
        from .learning_engine import load_viral_playbook
        pb = load_viral_playbook()
        yt_analytics_status = (pb.get("channel_diagnosis") or {}).get("yt_analytics_status")
    except Exception:
        pass

    scorecard = {
        "ok": True,
        "days": days,
        "generated_at": datetime.now().isoformat(),
        "total_clips": len(recent),
        "total_views": sum(_effective_views(r) for r in recent),
        "top": top3,
        "bottom": bottom3,
        "by_topic": by_topic,
        "by_source": by_source,
        "by_slot": by_slot,
        "ab_diagnostics": ab_diag,
        "yt_analytics_status": yt_analytics_status,
    }

    if update_playbook:
        try:
            from .learning_engine import load_viral_playbook, save_viral_playbook
            pb = load_viral_playbook()
            heur = pb.setdefault("active_heuristics", {})
            heur["ab_tracking_summary"] = {
                "updated_at": scorecard["generated_at"],
                "days": days,
                "total_clips": scorecard["total_clips"],
                "best_topic": next(iter(by_topic.keys()), None),
                "best_source_type": next(iter(by_source.keys()), None),
                "best_hour_slot": next(iter(by_slot.keys()), None),
                "penalized_topics": ab_diag.get("penalized_topics", []),
                "boosted_topics": ab_diag.get("boosted_topics", []),
                "median_views": ab_diag.get("median_views", 0),
                "p75_views": ab_diag.get("p75_views", 0),
            }
            save_viral_playbook(pb)
        except Exception as e:
            print(f"[PerformanceTracker] Aviso actualizando ab_tracking_summary en playbook: {e}")

    return scorecard


def format_weekly_scorecard_telegram(scorecard: Dict[str, Any]) -> str:
    """Formatea el scorecard semanal con tabla A/B accionable para Telegram."""
    if not scorecard.get("ok"):
        return f"📊 *Scorecard Tracking ({scorecard.get('days', 7)}d)*\nSin clips con métricas registradas todavía."

    lines = [
        f"📊 *Scorecard Tracking ({scorecard['days']} días)*",
        f"🎬 Clips medidos: *{scorecard['total_clips']}* | 👁️ Vistas totales (YT+TT): *{scorecard['total_views']}*",
        "",
        "🏆 *TOP 3:*",
    ]
    for i, c in enumerate(scorecard.get("top", []), 1):
        lines.append(f"{i}. {c['title']} — *{c['total_views']}* (YT:{c['yt_views']} / TT:{c['tt_views']}) `[{c['source_type']}]`")

    if scorecard.get("bottom"):
        lines.append("")
        lines.append("📉 *BOTTOM 3:*")
        for c in scorecard["bottom"]:
            lines.append(f"• {c['title']} — {c['total_views']} (YT:{c['yt_views']} / TT:{c['tt_views']})")

    if scorecard.get("by_topic"):
        best_t, st = next(iter(scorecard["by_topic"].items()))
        lines.append("")
        lines.append(f"🎯 *Mejor tema:* `{best_t}` (media {st['avg_views']} vistas en {st['clips']} clips)")
    if scorecard.get("by_source"):
        best_s, ss = next(iter(scorecard["by_source"].items()))
        lines.append(f"🎞️ *Mejor formato:* `{best_s}` (media {ss['avg_views']} vistas)")
    if scorecard.get("by_slot"):
        best_h, sh = next(iter(scorecard["by_slot"].items()))
        lines.append(f"⏰ *Mejor franja:* `{best_h}` (media {sh['avg_views']} vistas)")

    ab = scorecard.get("ab_diagnostics") or {}
    if ab.get("ok"):
        lines.append("")
        lines.append(f"🧪 *Diagnóstico A/B (30d — Mediana: {ab.get('median_views', 0)} | P75: {ab.get('p75_views', 0)}):*")
        if ab.get("by_duration"):
            dur_str = " | ".join(f"`{k}`:{v['avg_views']}({v['clips']})" for k, v in list(ab["by_duration"].items())[:4])
            lines.append(f"• ⏱️ Duración: {dur_str}")
        if ab.get("by_hook_style"):
            hook_str = " | ".join(f"`{k}`:{v['avg_views']}({v['clips']})" for k, v in list(ab["by_hook_style"].items())[:3])
            lines.append(f"• 🪝 Gancho: {hook_str}")
        if ab.get("by_upload_channel"):
            ch_str = " | ".join(f"`{k}`:{v['avg_views']}({v['clips']})" for k, v in list(ab["by_upload_channel"].items())[:3])
            lines.append(f"• 📤 Canal subida: {ch_str}")
        if ab.get("by_frame0_cover"):
            f0_str = " | ".join(
                f"`{k}`:YT {v['avg_yt_views']}/TT {v['avg_tt_views']}({v['clips']})"
                for k, v in list(ab["by_frame0_cover"].items())[:2]
            )
            lines.append(f"• 🖼️ Frame 0: {f0_str}")
        dvr = (ab.get("distribution_vs_retention") or {}).get("counts") or {}
        if dvr:
            lines.append("")
            lines.append("🔬 *Distribución vs. Retención (YT Analytics):*")
            lines.append(
                f"• 🏆 Ganador escalable (>=P75 & >=75% ret): *{dvr.get('ganador_escalable', 0)}*\n"
                f"• 📦 Fallo empaquetado/distribución (bajas vistas, >=75% ret): *{dvr.get('fallo_distribucion', 0)}*\n"
                f"• 🪝 Fallo gancho/ritmo (<50% ret): *{dvr.get('fallo_gancho_ritmo', 0)}*"
            )
        if ab.get("by_cohort"):
            lines.append("")
            lines.append("🧬 *Experimento A/B 7d (`cohort`):*")
            for ck, cv in ab["by_cohort"].items():
                ret_s = f"{cv['avg_retention_pct']}%" if cv.get("avg_retention_pct") is not None else "n/a"
                lines.append(
                    f"• `{ck}` ({cv['clips']} clips): YT `{cv['avg_yt_views']}` | TT `{cv['avg_tt_views']}` | ret `{ret_s}` | sh `{cv['shares']}`"
                )
        if ab.get("penalized_topics"):
            lines.append(f"• 🚫 Temas penalizados: `{', '.join(ab['penalized_topics'])}`")
        if ab.get("boosted_topics"):
            lines.append(f"• 🚀 Temas ganadores (>=P75): `{', '.join(ab['boosted_topics'])}`")

    yta = scorecard.get("yt_analytics_status") or {}
    if yta and not yta.get("ok"):
        lines.append("")
        lines.append(f"⚠️ _YT Analytics:_ `{yta.get('status')}` — {yta.get('reason', '')[:90]}")

    return "\n".join(lines)

