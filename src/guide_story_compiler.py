"""
src/guide_story_compiler.py — Compilador Multi-Beat de Guías desde Vídeos Largos 16:9
====================================================================================
Transforma guías largas horizontales (2–15 min) en Shorts estilo Caspahz de 4 actos:
  1. REWARD HOOK (4–6s): Muestra la recompensa/coche/arma en acción desde el segundo 0.
  2. MAP LOCATION (6–9s): Corte al mapa mostrando la ubicación exacta en Leonida.
  3. ACTION STEPS (10–16s): 1–2 cortes rápidos de llegada/entrada/acción clave.
  4. CLAIM & PAYOFF (8–12s): Recogida o conducción final + cierre limpio.
"""

import json
import os
import re
import sys
import subprocess
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from .config import DEFAULT_TTS_RATE, TEMP_DIR, get_yt_dlp_cookie_args, get_yt_dlp_fallback_args, notify_yt_dlp_cookie_alert
from .visual_guards import VISUAL_COMPLIANCE_PROMPT_RULE, frame_map_score as _frame_map_score
from .translator import (
    clean_srt_response,
    generate_content_with_retry,
    get_gemini_client,
    sanitize_banned_words,
)
from .video_editor import is_quant_busy


class VisualComplianceRejectedError(RuntimeError):
    """Error bloqueante lanzado cuando el Escudo Visual detecta facecam, textos EN quemados o contenido no-GTA6."""
    pass


def _parse_vtt_to_segments(vtt_path: Path) -> List[Dict[str, Any]]:
    """Convierte un archivo .vtt de yt-dlp en segmentos [{start, end, text}]."""
    if not vtt_path.exists():
        return []
    raw = vtt_path.read_text(encoding="utf-8", errors="ignore")
    blocks = re.split(r"\n\s*\n", raw)
    segments: List[Dict[str, Any]] = []
    time_re = re.compile(r"(\d{2}:)?(\d{2}):(\d{2})[\.,](\d{3})\s*-->\s*(\d{2}:)?(\d{2}):(\d{2})[\.,](\d{3})")

    def _to_sec(h: Optional[str], m: str, s: str, ms: str) -> float:
        hh = int(h.rstrip(":")) if h else 0
        return hh * 3600 + int(m) * 60 + int(s) + int(ms) / 1000.0

    last_txt = ""
    for blk in blocks:
        lines = [ln.strip() for ln in blk.splitlines() if ln.strip()]
        if not lines:
            continue
        m = None
        txt_lines = []
        for ln in lines:
            if not m:
                tm = time_re.search(ln)
                if tm:
                    m = tm
                    continue
            else:
                clean_ln = re.sub(r"<[^>]+>", "", ln).strip()
                if clean_ln:
                    txt_lines.append(clean_ln)
        if not m or not txt_lines:
            continue
        start_s = _to_sec(m.group(1), m.group(2), m.group(3), m.group(4))
        end_s = _to_sec(m.group(5), m.group(6), m.group(7), m.group(8))
        txt = " ".join(txt_lines)
        txt = re.sub(r"\s+", " ", txt).strip()
        if not txt or txt == last_txt:
            continue
        last_txt = txt
        segments.append({"start": round(start_s, 2), "end": round(end_s, 2), "text": txt})
    return segments


def fetch_long_guide_context(url: str, video_id: str, work_dir: Path = TEMP_DIR) -> Dict[str, Any]:
    """Obtiene metadatos, capítulos y transcripción con timestamps vía yt-dlp."""
    work_dir.mkdir(parents=True, exist_ok=True)
    sub_prefix = work_dir / f"guide_ctx_{video_id}"
    cmd = [
        sys.executable, "-m", "yt_dlp", *get_yt_dlp_cookie_args(),
        "--impersonate", "chrome",
        "--no-check-certificates",
        "--skip-download",
        "--write-auto-sub", "--write-sub",
        "--sub-lang", "en,es",
        "--sub-format", "vtt",
        "--dump-single-json",
        "-o", str(sub_prefix),
        url,
    ]
    res = subprocess.run(cmd, capture_output=True, text=True, timeout=45)
    if res.returncode != 0 or not res.stdout.strip():
        cmd_fb = [
            sys.executable, "-m", "yt_dlp", *get_yt_dlp_fallback_args(),
            "--force-ipv4", "--no-check-certificates", "--skip-download",
            "--write-auto-sub", "--write-sub", "--sub-lang", "en,es",
            "--sub-format", "vtt", "--dump-single-json",
            "-o", str(sub_prefix), url,
        ]
        res = subprocess.run(cmd_fb, capture_output=True, text=True, timeout=45)
    info = {}
    if res.returncode == 0 and res.stdout.strip():
        try:
            info = json.loads(res.stdout.strip().splitlines()[-1])
        except Exception:
            info = {}

    vtt_files = sorted(work_dir.glob(f"guide_ctx_{video_id}*.vtt"))
    segments: List[Dict[str, Any]] = []
    for vf in vtt_files:
        segments = _parse_vtt_to_segments(vf)
        try:
            vf.unlink(missing_ok=True)
        except Exception:
            pass
        if segments:
            break

    return {
        "title": info.get("title", ""),
        "duration": float(info.get("duration") or 0),
        "uploader": info.get("uploader") or info.get("channel") or "",
        "chapters": info.get("chapters") or [],
        "segments": segments,
    }


def select_contiguous_chapter_windows(
    duration: float,
    chapters: List[Dict[str, Any]],
    title: str = "",
    max_single_topic_dur: float = 240.0,
    max_chapter_window: float = 120.0,
) -> List[Tuple[float, float, str]]:
    """
    Regla P0 de Coherencia Narrativa (FIN a los Frankensteins de 20 minutos):
    - Prioridad 1 (guía de tema único, 45s-240s): devuelve toda la ventana [0, duration].
    - Prioridad 2 (vídeo largo >240s con capítulos): devuelve ventanas contiguas de 1 SOLO capítulo
      [cap_start, min(cap_end, cap_start + 120s)] ordenadas por relevancia de guía.
    - Si >240s y no hay capítulos: devuelve ventanas contiguas de 120s (nunca mezcla extremos del vídeo).
    """
    dur = max(0.0, float(duration or 0.0))
    if dur <= 0.0:
        return []
    if dur <= max_single_topic_dur:
        return [(0.0, dur, title or "single_topic")]

    skip_kw = ("intro", "outro", "subscribe", "sponsor", "patreon", "merch", "ending", "recap")
    guide_kw = (
        "free", "gratis", "location", "ubicación", "ubicacion", "secret", "secreto",
        "hidden", "oculto", "money", "dinero", "car", "coche", "weapon", "arma",
        "tank", "tanque", "unlock", "desbloquear", "bunker", "búnker", "glitch", "heist",
    )

    candidates: List[Tuple[int, float, float, str]] = []
    for ch in (chapters or []):
        try:
            cs = max(0.0, float(ch.get("start_time", 0.0)))
            ce = min(dur, float(ch.get("end_time", 0.0)))
        except (TypeError, ValueError):
            continue
        ctitle = str(ch.get("title") or "").strip()
        clow = ctitle.lower()
        if ce - cs < 20.0:
            continue
        if any(sk in clow for sk in skip_kw):
            continue
        win_end = min(ce, cs + max_chapter_window)
        score = sum(2 for kw in guide_kw if kw in clow)
        if cs >= 5.0:
            score += 1
        candidates.append((score, round(cs, 2), round(win_end, 2), ctitle or f"chapter_{cs:.0f}"))

    if candidates:
        candidates.sort(key=lambda x: (-x[0], x[1]))
        return [(cs, ce, ct) for _, cs, ce, ct in candidates]

    # Vídeo largo >240s sin capítulos: particionar en ventanas contiguas de max_chapter_window (máx 3)
    windows: List[Tuple[float, float, str]] = []
    cur = 0.0
    idx = 1
    while cur + 35.0 <= dur and idx <= 3:
        w_end = min(dur, cur + max_chapter_window)
        windows.append((round(cur, 2), round(w_end, 2), f"contiguous_block_{idx}"))
        cur = w_end
        idx += 1
    return windows or [(0.0, min(dur, max_chapter_window), "contiguous_block_1")]


def extract_visual_storyboard_frames(
    source_video: Path,
    duration: float,
    num_frames: int = 14,
    work_dir: Path = TEMP_DIR,
    window_start: Optional[float] = None,
    window_end: Optional[float] = None,
) -> List[Tuple[float, Path]]:
    """
    Extrae `num_frames` fotogramas ligeros (480x270) dentro de [window_start, window_end]
    con su timestamp exacto para que Gemini Vision VEA el vídeo real antes de planificar los cortes.
    """
    if not source_video or not Path(source_video).exists() or duration < 10.0:
        return []
    work_dir.mkdir(parents=True, exist_ok=True)
    w_start = max(0.0, float(window_start)) if window_start is not None else 0.0
    w_end = min(duration, float(window_end)) if window_end is not None else duration
    w_span = max(8.0, w_end - w_start)

    frames: List[Tuple[float, Path]] = []
    start_t = min(round(w_start + 0.8, 1), round(max(w_start + 0.5, w_end - 2.5), 1))
    end_t = round(max(start_t + 2.0, w_end - max(0.5, w_span * 0.03)), 1)
    step = (end_t - start_t) / max(1, num_frames - 1)
    for i in range(num_frames):
        ts = round(start_t + i * step, 1)
        out_jpg = work_dir / f"_sb_{os.getpid()}_{i:02d}.jpg"
        try:
            subprocess.run(
                [
                    "ffmpeg", "-y", "-loglevel", "error",
                    "-ss", f"{ts:.2f}", "-i", str(source_video),
                    "-frames:v", "1", "-vf", "scale=480:270:force_original_aspect_ratio=decrease",
                    "-q:v", "5", str(out_jpg),
                ],
                capture_output=True,
                timeout=8,
            )
            if out_jpg.exists() and out_jpg.stat().st_size > 1000:
                frames.append((ts, out_jpg))
        except Exception:
            continue

    # Escaneo ultrarrápido de mapa SOLO dentro de [w_start, w_end] (jamás salta a otro capítulo)
    if w_span > 25.0:
        try:
            scan_start = max(1.0, w_start + 1.0)
            scan_end = min(w_end - 1.5, scan_start + 240.0)
            n_probes = 18
            probe_step = max(1.5, (scan_end - scan_start) / max(1, n_probes))
            map_hits: List[Tuple[float, float]] = []
            for idx_f in range(n_probes):
                ts_hit = round(scan_start + idx_f * probe_step, 1)
                if ts_hit >= scan_end:
                    break
                tmp_fp = work_dir / f"_ms_{os.getpid()}_{idx_f:02d}.jpg"
                try:
                    subprocess.run(
                        [
                            "ffmpeg", "-y", "-loglevel", "error", "-threads", "1",
                            "-ss", f"{ts_hit:.2f}", "-i", str(source_video),
                            "-frames:v", "1", "-vf", "scale=120:68", "-q:v", "8", str(tmp_fp),
                        ],
                        capture_output=True,
                        timeout=4,
                    )
                    if tmp_fp.exists():
                        ratio = _frame_map_score(tmp_fp)
                        if ratio >= 0.16:
                            map_hits.append((ratio, ts_hit))
                except Exception:
                    continue
                finally:
                    tmp_fp.unlink(missing_ok=True)

            map_hits.sort(key=lambda x: x[0], reverse=True)
            existing_ts = [t for t, _ in frames]
            added_maps = 0
            for ratio, ts_hit in map_hits:
                if added_maps >= 2:
                    break
                if any(abs(ts_hit - et) < 8.0 for et in existing_ts):
                    continue
                out_map = work_dir / f"_sb_{os.getpid()}_map{added_maps}.jpg"
                subprocess.run(
                    [
                        "ffmpeg", "-y", "-loglevel", "error",
                        "-ss", f"{ts_hit:.2f}", "-i", str(source_video),
                        "-frames:v", "1", "-vf", "scale=480:270:force_original_aspect_ratio=decrease",
                        "-q:v", "5", str(out_map),
                    ],
                    capture_output=True,
                    timeout=8,
                )
                if out_map.exists() and out_map.stat().st_size > 1000:
                    frames.append((ts_hit, out_map))
                    existing_ts.append(ts_hit)
                    added_maps += 1
            if added_maps > 0:
                frames.sort(key=lambda x: x[0])
                print(f"[✓ GuideCompiler] Radar de mapa ({w_start:.0f}s-{w_end:.0f}s) inyectó {added_maps} fotograma(s) reales.")
        except Exception:
            pass

    return frames


def plan_multi_beat_guide(
    title: str,
    duration: float,
    chapters: List[Dict[str, Any]],
    segments: List[Dict[str, Any]],
    source_video: Optional[Path] = None,
    work_dir: Path = TEMP_DIR,
    profile: str = "short",
    window_start: Optional[float] = None,
    window_end: Optional[float] = None,
    chapter_title: str = "",
    duration_cohort: str = "A_motion_24s_polarizing",
) -> Optional[Dict[str, Any]]:
    """
    Usa Gemini Vision (cuando `source_video` está disponible) para diseñar un storyboard
    100% alineado visualmente dentro de una ÚNICA ventana contigua [window_start, window_end]:
    - `profile="short"` + `A_motion_24s_polarizing`: 4 actos con arco completo (22-32s) + cierre polarizante.
    - `profile="short"` + `B_motion_15s_save_cta`: 4 actos rápidos (13-16s) + CTA de guardado.
    - `profile="x_long"` (X / Twitter): 5-6 actos completos, 45-70s totales en 16:9 nativo.
    """
    if not os.getenv("GEMINI_API_KEY", "").strip():
        return None

    is_x_long = (profile or "short").lower() == "x_long"
    is_long_arc_short = (not is_x_long) and ("15s" not in (duration_cohort or "").lower())
    w_start = max(0.0, float(window_start)) if window_start is not None else 0.0
    w_end = min(float(duration or 0.0), float(window_end)) if window_end is not None else float(duration or 0.0)
    if w_end <= w_start + 8.0:
        w_start, w_end = 0.0, float(duration or 0.0)

    scoped_segments = [
        s for s in (segments or [])
        if float(s.get("end", 0.0)) >= w_start and float(s.get("start", 0.0)) <= w_end
    ]
    if not scoped_segments and segments:
        scoped_segments = segments

    # Compactar transcripción para el prompt (máx ~140 líneas)
    max_lines = 140 if is_x_long else 120
    step = max(1, len(scoped_segments) // max_lines) if scoped_segments else 1
    sampled = scoped_segments[::step][:max_lines]
    transcript_txt = "\n".join(f"[{s['start']:.1f}s-{s['end']:.1f}s] {s['text']}" for s in sampled)
    chapter_scope_label = chapter_title or title
    chapters_txt = f"[{w_start:.1f}s-{w_end:.1f}s] {chapter_scope_label} (VENTANA ÚNICA CONTIGUA OBLIGATORIA)"

    storyboard_frames: List[Tuple[float, Path]] = []
    if source_video and Path(source_video).exists():
        n_frames = 18 if is_x_long else 14
        storyboard_frames = extract_visual_storyboard_frames(
            source_video, duration, num_frames=n_frames, work_dir=work_dir,
            window_start=w_start, window_end=w_end,
        )

    if is_x_long:
        prompt = f"""Eres editor jefe de mini-guías virales para X (Twitter) de GTA 6.
Tienes un vídeo de guía titulado: "{title}" (duración total: {duration:.0f}s).

CAPÍTULOS:
{chapters_txt or "(Sin capítulos)"}

TRANSCRIPCIÓN CON TIMESTAMPS:
{transcript_txt or "(Sin transcripción; guíate directamente por los fotogramas reales adjuntos)"}

TAREA (FORMATO X LONG GUIDE — 45 a 68 segundos totales):
Construye una GUÍA COMPLETA Y DETALLADA de 6 actos (6 cortes reales del vídeo) que sumen entre 48 y 66 segundos totales (NUNCA menos de 45s ni más de 70s).
CADA ACTO DEBE COINCIDIR 100% VISUALMENTE CON LOS FOTOGRAMAS REALES ADJUNTOS:

1. Acto 1 "reward_hook" (5.0-7.0s): Muestra la recompensa principal en acción (coche/arma/dinero) en gameplay 3D. Anuncia directamente qué consigues y por qué merece la pena (14-20 palabras, sin preguntas).
2. Acto 2 "map_location" (3.5-5.0s): Muestra el MAPA con la ubicación exacta y una referencia de la zona (10-14 palabras).
3. Acto 3 "approach_route" (8.0-12.0s): Llegada exacta a la calle, edificio o entrada de la zona (22-30 palabras).
4. Acto 4 "action_steps" (11.0-15.0s): Ejecución paso a paso de lo que ocurre en pantalla (guardias, acceso, truco, interacción) (28-38 palabras).
5. Acto 5 "claim_payoff" (10.0-14.0s): Recogida o conducción de la recompensa + cómo guardarla, registrarla o sacarle el máximo provecho (25-35 palabras).
6. Acto 6 "bonus_cta" (6.0-9.0s): Consejo práctico extra o aviso importante + CTA natural para guardar el post en marcadores ("Guarda este post en marcadores para cuando juegues.").

REGLAS ESTRICTAS:
- OBLIGATORIO: Todos los beats deben estar ESTRICTAMENTE dentro de la ventana contigua [{w_start:.1f}s, {w_end:.1f}s] ({w_start:.1f} <= start_sec < end_sec <= {max(w_start + 5.0, w_end - 0.3):.1f}). JAMÁS mezcles timestamps de otro capítulo fuera de esa ventana.
- COHERENCIA DE ENTIDAD ÚNICA Y TÍTULO: Los actos 1, 3, 4, 5 y 6 deben seguir UN ÚNICO vehículo/arma/ubicación/mecánica (jamás mezcles coches o puntos distintos de una recopilación) y mostrar físicamente lo que promete `short_title_es` (PROHIBIDO heredar plurales como "4 zonas" o "todas" si solo compilas 1 ubicación).
- Prioriza siempre tramos con acción dinámica (disparos, persecuciones, conducción rápida o interacción directa) siempre que coincidan con la guía real y lo que se narra.
- PROHIBIDO elegir menús de pausa, pantallas de estadísticas/tablas o interfaz móvil de red social en lugar de mapa o gameplay en los actos 1, 3, 4, 5, 6.
- PROHIBIDO elegir tramos con subtítulos/captions GRANDES en inglés quemados por el creador (en tercio inferior, centro o superior), rótulos cortados en esquinas superiores ("OCEAN BEACH", etc.), botones animados "LIKE"/"SUBSCRIBE"/"FOLLOW" o transiciones desenfocadas (blur).
- Para Acto 2 ("map_location"), elige el mapa más limpio y descubierto posible (evita mapas tapados por niebla de guerra si hay otro más claro en la ventana).
- Español neutro gamer (apto para LatAm y España), directo, fiel a lo que sale en pantalla, sin palabras prohibidas (usa "recompensa" o "mercancía" solo para sustituir drogas/cocaína).
- {VISUAL_COMPLIANCE_PROMPT_RULE}

Responde SOLO JSON válido:
{{
  "has_facecam": false,
  "has_burned_english_subs": false,
  "is_gta6_gameplay": true,
  "short_title_es": "TÍTULO DIRECTO PARA X SIN HASHTAGS",
  "cover_line1": "1 PALABRA BLANCA",
  "cover_line2": "1-2 PALABRAS ACENTO",
  "beats": [
    {{"act": "reward_hook", "start_sec": 0.0, "end_sec": 6.0, "narration_es": "..."}},
    {{"act": "map_location", "start_sec": 0.0, "end_sec": 4.2, "narration_es": "..."}},
    {{"act": "approach_route", "start_sec": 0.0, "end_sec": 10.0, "narration_es": "..."}},
    {{"act": "action_steps", "start_sec": 0.0, "end_sec": 13.0, "narration_es": "..."}},
    {{"act": "claim_payoff", "start_sec": 0.0, "end_sec": 12.0, "narration_es": "..."}},
    {{"act": "bonus_cta", "start_sec": 0.0, "end_sec": 7.5, "narration_es": "..."}}
  ]
}}"""
    elif is_long_arc_short:
        prompt = f"""Eres editor jefe de Shorts de GTA 6 con máxima retención y distribución algorítmica (22 a 32 segundos con arco completo).
Tienes un vídeo de guía titulado: "{title}" (duración total: {duration:.0f}s).

CAPÍTULOS:
{chapters_txt or "(Sin capítulos)"}

TRANSCRIPCIÓN CON TIMESTAMPS:
{transcript_txt or "(Sin transcripción; guíate directamente por los fotogramas reales adjuntos)"}

TAREA (COHORTE A — ARCO COMPLETO 22-32s):
Construye una GUÍA COMPLETA Y DINÁMICA de 4 actos (4 cortes reales del vídeo) que sumen entre 22 y 32 segundos totales (la franja donde el algoritmo da más distribución y guardados).
CADA ACTO DEBE COINCIDIR 100% VISUALMENTE CON LOS FOTOGRAMAS REALES ADJUNTOS:

1. Acto 1 "reward_hook" (3.5-4.5s): Muestra la recompensa/secreto COMPLETA y reconocible en acción 3D pura (cero menús, cero ruedas de armas borrosas, cero zoom abstracto a una rejilla, cero botones LIKE/SUBSCRIBE y cero subtítulos ingleses quemados). Primera frase directa nombrando el MODELO/ARMA/CIFRA EXACTA desde la primera palabra (10-14 palabras, prohibido empezar con "Cómo conseguir este coche").
2. Acto 2 "action_steps" (7.5-10.0s): Muestra el recorrido/entrada/ejecución paso a paso en gameplay 3D activo del MISMO objeto/ubicación del Acto 1 (mantiene gameplay 3D espectacular en el centro del vídeo y evita que YouTube extraiga el mapa en la miniatura automática `oar2.jpg`). Explica claramente barrio, requisito previo y qué hacer (18-25 palabras).
3. Acto 3 "map_location" (2.2-2.8s MÁXIMO): Muestra el MAPA real de Leonida descubierto (sin niebla de guerra si hay uno limpio, NUNCA interfaz de red social en móvil) con la ubicación exacta y barrio (7-10 palabras). Al ir en Acto 3 (~65-78% del clip), nunca frena el arranque ni contamina la miniatura automática de Shorts.
4. Acto 4 "claim_payoff" (7.5-10.0s): Recogida/prueba real de la MISMA recompensa + consejo extra útil y cierre con pregunta polarizante corta ligada a la mecánica + llamada a suscribirse como serie (ej: "¿La usarías en tu partida? Suscríbete para el próximo secreto de GTA 6.").

REGLAS ESTRICTAS:
- OBLIGATORIO: Todos los beats deben estar ESTRICTAMENTE dentro de la ventana contigua [{w_start:.1f}s, {w_end:.1f}s] ({w_start:.1f} <= start_sec < end_sec <= {max(w_start + 5.0, w_end - 0.3):.1f}). JAMÁS mezcles timestamps de otro capítulo fuera de esa ventana.
- COHERENCIA DE ENTIDAD ÚNICA Y TÍTULO: Actos 1, 2 y 4 deben seguir UN ÚNICO vehículo/arma/ubicación/mecánica (jamás mezcles dos coches o zonas distintas) y mostrar físicamente la mecánica prometida. `short_title_es` debe reflejar SOLO la única recompensa/zona compilada (PROHIBIDO copiar plurales "4 ZONAS" o "TODAS" si el Short solo enseña 1).
- Acto 3 ("map_location") DEBE durar entre 2.2s y 2.8s (NUNCA más de 3.0s) y colocarse DESPUÉS de `action_steps` (nunca en el 25-55% central). Actos 2 y 4 deben durar 7.0-10.5s cada uno para completar el arco 22-32s.
- Prioriza siempre tramos con acción dinámica (disparos, persecuciones, conducción rápida o interacción directa).
- PROHIBIDO elegir menús de pausa, pantallas de estadísticas/tablas, interfaz de móvil o pantallas de carga en los actos 1, 2 y 4.
- PROHIBIDO elegir tramos con transiciones desenfocadas (blur), flashes quemados, rótulos cortados en esquinas superiores ("OCEAN BEACH", etc.), subtítulos/captions GRANDES en inglés quemados por el creador (tercio inferior, centro o superior) o botones/banners ajenos ('LIKE', 'SUBSCRIBE', 'FOLLOW').
- Español neutro gamer (apto para LatAm y España, sin jerga local), tono de jugador real, sin palabras prohibidas (usa "recompensa" o "mercancía" SOLO en vez de drogas/cocaína, NUNCA para armas limpias visibles en HUD).

- {VISUAL_COMPLIANCE_PROMPT_RULE}

Responde SOLO JSON válido:
{{
  "has_facecam": false,
  "has_burned_english_subs": false,
  "is_gta6_gameplay": true,
  "short_title_es": "TÍTULO NATURAL ESPECÍFICO SIN PLANTILLA REPETITIVA NI HASHTAGS",
  "cover_line1": "NOMBRE EXACTO DE LA RECOMPENSA (1-2 PALABRAS, PROHIBIDO 'COCHE' GENÉRICO — ej: THRAX, HELLFIRE, CHEETAH, BANSHEE, TANQUE, RAILGUN, KATANA, BÚNKER)",
  "cover_line2": "1-2 PALABRAS ACENTO (ej: GRATIS, OCULTO, +$1.5M, SIN PAGAR)",
  "beats": [
    {{"act": "reward_hook", "start_sec": 0.0, "end_sec": 4.0, "narration_es": "..."}},
    {{"act": "action_steps", "start_sec": 0.0, "end_sec": 9.0, "narration_es": "..."}},
    {{"act": "map_location", "start_sec": 0.0, "end_sec": 2.5, "narration_es": "..."}},
    {{"act": "claim_payoff", "start_sec": 0.0, "end_sec": 9.0, "narration_es": "..."}}
  ]
}}"""
    else:
        prompt = f"""Eres editor jefe de Shorts virales de GTA 6 estilo Caspahz (ingeniería inversa exacta de edición).
Tienes un vídeo de guía titulado: "{title}" (duración total: {duration:.0f}s).

CAPÍTULOS:
{chapters_txt or "(Sin capítulos)"}

TRANSCRIPCIÓN CON TIMESTAMPS:
{transcript_txt or "(Sin transcripción; guíate directamente por los fotogramas reales adjuntos)"}

TAREA:
Construye una MINI-GUÍA ULTRA-RÁPIDA de 4 actos (4 cortes reales del vídeo) que sumen entre 14 y 18 segundos totales (máxima tasa de completado y retención en TikTok y Shorts).
CADA ACTO DEBE COINCIDIR 100% VISUALMENTE CON LOS FOTOGRAMAS REALES ADJUNTOS (el guion SOLO puede describir lo que realmente ocurre en ese timestamp):

1. Acto 1 "reward_hook" (2.5-3.2s): Elige el timestamp donde se ve CLARAMENTE la recompensa principal (coche de cuerpo entero, tanque, arma o dinero) en primer plano 3D (cero ruedas de armas borrosas, cero botones LIKE/SUBSCRIBE y cero subtítulos ingleses quemados). Guion: 1 frase fulminante (7-10 palabras, PROHIBIDO preguntas y PROHIBIDO frases genéricas como "Cómo conseguir este coche"): nombra el MODELO/OBJETO/CIFRA EXACTA desde la primera palabra (ej: "Consigue este tanque gratis en el búnker militar.", "Bugatti Divo gratis sin pagar un dólar.").
2. Acto 2 "action_steps" (4.5-6.0s): Elige el timestamp donde el jugador entra o ejecuta la acción clave del MISMO objeto/ubicación en gameplay 3D activo (mantiene acción 3D pura en el 25-55% central donde YouTube extrae la portada automática de Shorts). Narra barrio, requisito y qué hace el jugador (12-16 palabras).
3. Acto 3 "map_location" (2.0-2.5s MÁXIMO ESTRICTO): Elige el timestamp exacto donde aparece el MAPA real de Leonida descubierto (sin niebla de guerra si hay uno limpio; NUNCA interfaz de red social en móvil). Si no hay mapa en ningún fotograma, usa la llegada a la zona. Al ir en Acto 3 (~65-78%), NUNCA frena el arranque ni contamina la miniatura automática de Shorts. Guion ultra-corto (6-8 palabras máximo, ej: "Guarda este punto exacto en Ocean Beach.").
4. Acto 4 "claim_payoff" (4.0-5.0s): Elige el timestamp donde recoge/sube/conduce esa MISMA recompensa, cerrando con CTA corto orientado a SUSCRIPCIÓN en formato serie (ej: "Suscríbete para la próxima ubicación secreta de GTA 6.").

REGLAS ESTRICTAS:
- OBLIGATORIO: Todos los beats deben estar ESTRICTAMENTE dentro de la ventana contigua [{w_start:.1f}s, {w_end:.1f}s] ({w_start:.1f} <= start_sec < end_sec <= {max(w_start + 5.0, w_end - 0.3):.1f}). JAMÁS mezcles timestamps de otro capítulo fuera de esa ventana.
- COHERENCIA DE ENTIDAD ÚNICA Y TÍTULO: Actos 1, 2 y 4 deben seguir UN ÚNICO vehículo/arma/ubicación/mecánica (jamás mezcles dos coches o puntos distintos) y mostrar físicamente la mecánica prometida. `short_title_es` debe reflejar SOLO la única recompensa/zona compilada (PROHIBIDO heredar plurales como "4 ZONAS" o "TODAS" si el Short solo enseña 1).
- Ritmo de cortes: cada acto entre 2.2s y 5.5s (total 14-19s). Acto 3 ("map_location") DEBE durar entre 2.0s y 2.5s (NUNCA más de 2.8s) y colocarse DESPUÉS de `action_steps`.
- Prioriza siempre tramos con acción dinámica (disparos, persecuciones, conducción rápida o interacción directa) siempre que coincidan con la guía real y lo que se narra.
- PROHIBIDO elegir tramos con menús de pausa, pantallas de estadísticas/tablas de vehículos, sliders horizontales, interfaz de móvil o pantallas de carga en los actos 1, 2 y 4; esos 3 actos deben ser SIEMPRE gameplay 3D en movimiento.
- PROHIBIDO elegir tramos con transiciones desenfocadas (blur), flashes quemados, rótulos cortados en esquinas superiores ("OCEAN BEACH", etc.), subtítulos/captions GRANDES en inglés quemados por el creador (tercio inferior, centro o superior) o botones/banners ajenos ('LIKE', 'SUBSCRIBE', 'FOLLOW').
- El texto `narration_es` debe ser español neutro gamer (apto para LatAm y España), fiel a lo que sale en pantalla, y sin palabras prohibidas (usa "recompensa" o "mercancía" SOLO en vez de drogas/cocaína, NUNCA para armas limpias visibles en HUD).

- {VISUAL_COMPLIANCE_PROMPT_RULE}

Responde SOLO JSON válido:
{{
  "has_facecam": false,
  "has_burned_english_subs": false,
  "is_gta6_gameplay": true,
  "short_title_es": "TÍTULO VIRAL EN MAYÚSCULAS SIN HASHTAGS",
  "cover_line1": "NOMBRE EXACTO DE LA RECOMPENSA (1-2 PALABRAS, PROHIBIDO 'COCHE' GENÉRICO — ej: THRAX, HELLFIRE, CHEETAH, BANSHEE, TANQUE, RAILGUN, KATANA, BÚNKER)",
  "cover_line2": "1-2 PALABRAS ACENTO (ej: GRATIS, OCULTO, +$1.5M, SIN PAGAR)",
  "beats": [
    {{"act": "reward_hook", "start_sec": 0.0, "end_sec": 3.5, "narration_es": "..."}},
    {{"act": "action_steps", "start_sec": 0.0, "end_sec": 5.5, "narration_es": "..."}},
    {{"act": "map_location", "start_sec": 0.0, "end_sec": 2.4, "narration_es": "..."}},
    {{"act": "claim_payoff", "start_sec": 0.0, "end_sec": 5.0, "narration_es": "..."}}
  ]
}}"""

    client = get_gemini_client()
    try:
        if storyboard_frames:
            from google.genai import types
            contents: Any = [prompt]
            for ts, jpg_path in storyboard_frames:
                contents.append(f"[Fotograma en t={ts:.1f}s]")
                contents.append(types.Part.from_bytes(data=jpg_path.read_bytes(), mime_type="image/jpeg"))
            print(f"[GuideCompiler] Planificando 4 actos con Gemini Vision ({len(storyboard_frames)} fotogramas reales)...")
        else:
            contents = prompt

        resp = generate_content_with_retry(
            client=client,
            contents=contents,
            config={"response_mime_type": "application/json"},
        )
    finally:
        for _, jpg_path in storyboard_frames:
            jpg_path.unlink(missing_ok=True)

    data = json.loads(clean_srt_response(resp.text or "{}"))
    if (
        data.get("has_facecam") is True
        or data.get("has_burned_english_subs") is True
        or data.get("is_gta6_gameplay") is False
    ):
        reason = (
            f"has_facecam={data.get('has_facecam')} | "
            f"has_burned_english_subs={data.get('has_burned_english_subs')} | "
            f"is_gta6_gameplay={data.get('is_gta6_gameplay', True)}"
        )
        print(f"[✗ Visual Compliance Shield] Vídeo rechazado en origen (ABORT): {reason}")
        raise VisualComplianceRejectedError(reason)
    beats = data.get("beats") or []
    valid_beats: List[Dict[str, Any]] = []
    win_cap = max(w_start + 3.0, w_end - 0.2)
    for b in beats:
        act_name = str(b.get("act", "step")).lower()
        is_map = "map" in act_name
        raw_s = float(b.get("start_sec", w_start))
        # Si Gemini devolvió un timestamp fuera de la ventana contigua, rechazar o clamar estrictamente dentro de [w_start, w_end]
        if raw_s < w_start - 1.0 or raw_s > win_cap:
            continue
        s = max(w_start, min(win_cap - 1.9, raw_s))
        if is_x_long:
            default_len = 4.2 if is_map else 10.0
            e = min(win_cap, float(b.get("end_sec", s + default_len)))
            if is_map:
                if e - s < 3.0:
                    e = min(win_cap, s + 3.8)
                if e - s > 5.5:
                    e = s + 5.0
            else:
                if e - s < 4.5:
                    e = min(win_cap, s + 6.0)
                if e - s > 18.0:
                    e = s + 16.0
        elif is_long_arc_short:
            default_len = 2.6 if is_map else 8.0
            e = min(win_cap, float(b.get("end_sec", s + default_len)))
            if is_map:
                if e - s < 2.0:
                    e = min(win_cap, s + 2.6)
                if e - s > 3.2:
                    e = s + 3.0
            else:
                if e - s < 3.0:
                    e = min(win_cap, s + 4.0)
                if e - s > 11.5:
                    e = s + 10.5
        else:
            default_len = 2.5 if is_map else 4.2
            e = min(win_cap, float(b.get("end_sec", s + default_len)))
            if is_map:
                if e - s < 2.0:
                    e = min(win_cap, s + 2.5)
                if e - s > 3.0:
                    e = s + 2.8
            else:
                if e - s < 2.5:
                    e = min(win_cap, s + 3.5)
                if e - s > 6.5:
                    e = s + 5.5
        nar = sanitize_banned_words(str(b.get("narration_es", "")).strip())
        if nar and e > s + 1.8:
            valid_beats.append({
                "act": b.get("act", "step"),
                "start_sec": round(s, 2),
                "end_sec": round(e, 2),
                "narration_es": nar,
            })
    if len(valid_beats) < 3:
        return None
    # En Shorts, sacar siempre `map_location` del 25-55% central (ventana donde YouTube auto-extrae oar2.jpg)
    if (
        not is_x_long
        and len(valid_beats) == 4
        and "map" in str(valid_beats[1].get("act", "")).lower()
        and "action" in str(valid_beats[2].get("act", "")).lower()
    ):
        valid_beats[1], valid_beats[2] = valid_beats[2], valid_beats[1]
    data["beats"] = ensure_series_closing(valid_beats)
    data["short_title_es"] = sanitize_banned_words(str(data.get("short_title_es") or title))
    return data


SERIES_CLOSING = "Suscríbete, que mañana te enseño el siguiente secreto de GTA 6."
_SERIES_CLOSING_MARKERS = ("suscríbete", "suscribete", "sígueme", "sigueme", "próximo secreto", "proximo secreto", "siguiente secreto")


def ensure_series_closing(beats: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Garantiza de forma determinista el cierre de serie en el último acto con narración.

    Los prompts ya piden CTA de suscripción, pero el modelo no siempre lo entrega;
    sin cierre no hay motivo para suscribirse y la tanda de prueba no convierte.
    """
    for beat in reversed(beats or []):
        nar = str(beat.get("narration_es") or "").strip()
        if not nar:
            continue
        if not any(marker in nar.lower() for marker in _SERIES_CLOSING_MARKERS):
            sep = "" if nar.endswith((".", "!", "?")) else "."
            beat["narration_es"] = f"{nar}{sep} {SERIES_CLOSING}"
        break
    return beats


def compile_multi_beat_video(
    source_video: Path,
    beats: List[Dict[str, Any]],
    compiled_video_path: Path,
    srt_output_path: Path,
) -> Tuple[bool, Optional[Path]]:
    """
    Corta los N tramos de `source_video` y los concatena en `compiled_video_path`,
    generando también el archivo `.srt` sincronizado con la narración por acto.
    """
    if not source_video.exists() or not beats:
        return False, None

    threads = "1" if is_quant_busy() else "2"
    vcodec = "h264_videotoolbox" if os.uname().sysname == "Darwin" else "libx264"

    # Detectar dimensiones exactas y si tiene audio
    probe = subprocess.run(
        ["ffprobe", "-v", "quiet", "-select_streams", "a", "-show_entries", "stream=index", "-of", "csv=p=0", str(source_video)],
        capture_output=True, text=True, timeout=8,
    )
    has_audio = bool(probe.stdout.strip())
    v_probe = subprocess.run(
        ["ffprobe", "-v", "quiet", "-select_streams", "v:0", "-show_entries", "stream=width,height", "-of", "csv=p=0:s=x", str(source_video)],
        capture_output=True, text=True, timeout=8,
    )
    src_w, src_h = 0, 0
    if "x" in (v_probe.stdout or ""):
        try:
            src_w, src_h = [int(x) for x in v_probe.stdout.strip().splitlines()[0].split("x")[:2]]
        except Exception:
            src_w, src_h = 0, 0

    inputs: List[str] = []
    v_filters: List[str] = []
    concat_inputs: List[str] = []
    srt_lines: List[str] = []
    cur_t = 0.0

    def _fmt_srt(sec: float) -> str:
        ms = int(round((sec % 1) * 1000))
        tot = int(sec)
        return f"{tot // 3600:02d}:{(tot % 3600) // 60:02d}:{tot % 60:02d},{ms:03d}"

    for idx, b in enumerate(beats):
        s = float(b["start_sec"])
        e = float(b["end_sec"])
        dur = e - s
        act_name = str(b.get("act") or "").lower()
        inputs.extend(["-ss", f"{s:.2f}", "-t", f"{dur + 0.25:.2f}", "-i", str(source_video)])
        if "map" in act_name and src_w > 0 and src_h > 0:
            zw = int(round(src_w * 1.08))
            zh = int(round(src_h * 1.08))
            zw += zw % 2
            zh += zh % 2
            # Paneo/zoom suave + CFR 30fps + trim exacto para cero saltos/frames congelados entre cortes
            v_filters.append(
                f"[{idx}:v]fps=30,trim=duration={dur:.3f},setpts=PTS-STARTPTS,"
                f"scale={zw}:{zh},"
                f"crop={src_w}:{src_h}:({zw}-{src_w})/2*(1-min(1\\,t/{max(dur, 1.0):.2f})):({zh}-{src_h})/2,"
                f"format=yuv420p,setsar=1[v{idx}]"
            )
        else:
            v_filters.append(
                f"[{idx}:v]fps=30,trim=duration={dur:.3f},setpts=PTS-STARTPTS,format=yuv420p,setsar=1[v{idx}]"
            )
        if has_audio:
            v_filters.append(
                f"[{idx}:a]atrim=duration={dur:.3f},asetpts=PTS-STARTPTS,aresample=48000[a{idx}]"
            )
            concat_inputs.append(f"[v{idx}][a{idx}]")
        else:
            concat_inputs.append(f"[v{idx}]")

        srt_lines.append(f"{idx + 1}\n{_fmt_srt(cur_t)} --> {_fmt_srt(cur_t + dur)}\n{b['narration_es']}\n")
        cur_t += dur

    n = len(beats)
    if has_audio:
        fc = ";".join(v_filters) + f";{''.join(concat_inputs)}concat=n={n}:v=1:a=1[vout][aout]"
        maps = ["-map", "[vout]", "-map", "[aout]", "-c:v", vcodec, "-b:v", "22M", "-c:a", "aac", "-b:a", "192k"]
    else:
        fc = ";".join(v_filters) + f";{''.join(concat_inputs)}concat=n={n}:v=1:a=0[vout]"
        maps = ["-map", "[vout]", "-c:v", vcodec, "-b:v", "22M"]

    cmd = ["ffmpeg", "-y", "-threads", threads, *inputs, "-filter_complex", fc, *maps, "-movflags", "+faststart", str(compiled_video_path)]
    res = subprocess.run(cmd, capture_output=True, text=True, timeout=180)
    if res.returncode != 0 or not compiled_video_path.exists():
        print(f"[GuideCompiler] Error FFmpeg concat: {res.stderr[-300:]}")
        return False, None

    srt_output_path.write_text("\n".join(srt_lines), encoding="utf-8")
    print(f"[✓ GuideCompiler] Compilado Multi-Beat ({n} actos, {cur_t:.1f}s) -> {compiled_video_path.name}")
    return True, srt_output_path


def sync_beats_with_voiceover(
    beats: List[Dict[str, Any]],
    source_duration: float,
    output_audio_path: Path,
    work_dir: Path = TEMP_DIR,
    profile: str = "short",
) -> Tuple[List[Dict[str, Any]], bool]:
    """
    Sintetiza la locución de cada acto por separado y ajusta la duración de cada corte
    de vídeo para que coincida exactamente con su voz (cero huecos mudos al final o en medio).
    """
    import asyncio
    from .dubber import DEFAULT_TTS_VOICE, VOICE_ENHANCER_CHAIN, _probe_audio_duration, _synthesize_async

    if not beats:
        return beats, False
    beats = ensure_series_closing(beats)

    tts_rate = DEFAULT_TTS_RATE
    tts_pitch = os.getenv("TTS_PITCH", "+2Hz")
    enable_enhancer = os.getenv("ENABLE_VOICE_ENHANCER", "true").lower() in ("true", "1", "yes")
    tmp_parts: List[Path] = []
    synced_beats: List[Dict[str, Any]] = []

    try:
        for idx, b in enumerate(beats):
            nar = str(b.get("narration_es") or "").strip()
            if not nar:
                continue
            raw_mp3 = work_dir / f"_beat_tts_{idx}_{output_audio_path.stem}.mp3"
            trimmed_mp3 = work_dir / f"_beat_trim_{idx}_{output_audio_path.stem}.mp3"
            padded_mp3 = work_dir / f"_beat_pad_{idx}_{output_audio_path.stem}.mp3"
            try:
                asyncio.run(_synthesize_async(nar, raw_mp3, DEFAULT_TTS_VOICE, rate=tts_rate, pitch=tts_pitch))
                raw_dur = _probe_audio_duration(raw_mp3)
                if raw_dur <= 0.4:
                    continue

                # Recortar silencio inicial, pausas muertas internas y cola muda ANTES de medir la duración real
                trim_chain = (
                    "silenceremove=start_periods=1:start_duration=0.02:start_threshold=-45dB:"
                    "stop_periods=-1:stop_duration=0.28:stop_threshold=-42dB,"
                    "areverse,silenceremove=start_periods=1:start_duration=0.02:start_threshold=-45dB,areverse"
                )
                trim_af = f"{VOICE_ENHANCER_CHAIN},{trim_chain}" if enable_enhancer else trim_chain
                cmd_trim = [
                    "ffmpeg", "-y", "-i", str(raw_mp3),
                    "-af", trim_af,
                    "-c:a", "libmp3lame", "-b:a", "192k", str(trimmed_mp3),
                ]
                r_trim = subprocess.run(cmd_trim, capture_output=True, timeout=30)
                trimmed_dur = (
                    _probe_audio_duration(trimmed_mp3)
                    if (r_trim.returncode == 0 and trimmed_mp3.exists())
                    else 0.0
                )
                if trimmed_dur > 0.4:
                    src_for_pad = trimmed_mp3
                    tts_dur = trimmed_dur
                else:
                    src_for_pad = raw_mp3
                    tts_dur = raw_dur

                is_x_long = (profile or "short").lower() == "x_long"
                act_name = str(b.get("act") or "").lower()
                is_map_act = "map" in act_name
                if idx == len(beats) - 1:
                    pad_tail = 0.25 if is_x_long else 0.05
                elif is_map_act:
                    pad_tail = 0.22 if is_x_long else 0.12
                else:
                    pad_tail = 0.28 if is_x_long else (0.12 if idx == 0 else 0.15)

                # Tope para mapa: 2.0-3.0s en Short, 3.0-5.2s en X Long Guide
                atempo_prefix = ""
                if is_map_act:
                    map_cap = 5.2 if is_x_long else 3.0
                    map_min = 3.0 if is_x_long else 2.0
                    if tts_dur > (map_cap - 0.15):
                        spd = min(1.35, round((tts_dur + 0.12) / (map_cap - 0.10), 2))
                        atempo_prefix = f"atempo={spd},"
                        tts_dur = tts_dur / spd
                    target_dur = max(map_min, min(map_cap, tts_dur + pad_tail))
                else:
                    min_act = 4.5 if is_x_long else 2.2
                    target_dur = max(min_act, tts_dur + pad_tail)
                s = float(b["start_sec"])
                max_avail = max(2.5, float(source_duration or 600.0) - s - 0.2)
                if target_dur > max_avail:
                    target_dur = max_avail

                af = f"{atempo_prefix}apad=whole_dur={target_dur:.3f}"
                if src_for_pad == raw_mp3 and enable_enhancer:
                    af = f"{VOICE_ENHANCER_CHAIN},{af}"
                cmd_p = [
                    "ffmpeg", "-y", "-i", str(src_for_pad),
                    "-af", af, "-t", f"{target_dur:.3f}",
                    "-c:a", "libmp3lame", "-b:a", "192k", str(padded_mp3),
                ]
                r = subprocess.run(cmd_p, capture_output=True, timeout=30)
                if r.returncode != 0 or not padded_mp3.exists():
                    cmd_p2 = [
                        "ffmpeg", "-y", "-i", str(src_for_pad),
                        "-af", f"apad=whole_dur={target_dur:.3f}", "-t", f"{target_dur:.3f}",
                        "-c:a", "libmp3lame", "-b:a", "192k", str(padded_mp3),
                    ]
                    subprocess.run(cmd_p2, capture_output=True, timeout=30)
                if padded_mp3.exists():
                    tmp_parts.append(padded_mp3)
                    synced_beats.append({
                        **b,
                        "start_sec": round(s, 2),
                        "end_sec": round(s + target_dur, 2),
                    })
            finally:
                raw_mp3.unlink(missing_ok=True)
                trimmed_mp3.unlink(missing_ok=True)

        if not tmp_parts:
            return beats, False

        concat_inputs = []
        filter_parts = []
        for i, p in enumerate(tmp_parts):
            concat_inputs.extend(["-i", str(p)])
            filter_parts.append(f"[{i}:a]")
        fc = f"{''.join(filter_parts)}concat=n={len(tmp_parts)}:v=0:a=1[aout]"
        cmd_cat = [
            "ffmpeg", "-y", *concat_inputs, "-filter_complex", fc,
            "-map", "[aout]", "-c:a", "libmp3lame", "-b:a", "192k", str(output_audio_path),
        ]
        res_cat = subprocess.run(cmd_cat, capture_output=True, timeout=45)
        ok = res_cat.returncode == 0 and output_audio_path.exists()
        if ok:
            total_d = sum(float(x["end_sec"]) - float(x["start_sec"]) for x in synced_beats)
            print(f"[✓ GuideCompiler] Voz sincronizada por acto ({len(synced_beats)} actos, {total_d:.1f}s continuos sin huecos mudos).")
        return synced_beats, ok
    finally:
        for p in tmp_parts:
            p.unlink(missing_ok=True)


def _measure_segment_motion_and_ui(
    source_video: Path,
    start_sec: float,
    dur_sec: float,
    work_dir: Path = TEMP_DIR,
) -> Tuple[float, float]:
    """
    Mide rápidamente (en ~40ms) el movimiento medio entre dos fotogramas del tramo
    y la proporción de píxeles planos/muy claros típicos de tablas o menús estáticos 16:9.
    Devuelve (motion_score 0..255, flat_ui_ratio 0..1).
    """
    from PIL import Image, ImageChops, ImageStat

    t1 = max(0.0, start_sec + min(0.5, dur_sec * 0.2))
    t2 = max(t1 + 0.4, start_sec + min(2.2, dur_sec * 0.65))
    f1 = work_dir / f"_ui_chk_{os.getpid()}_1.jpg"
    f2 = work_dir / f"_ui_chk_{os.getpid()}_2.jpg"
    try:
        for ts, out_p in ((t1, f1), (t2, f2)):
            subprocess.run(
                [
                    "ffmpeg", "-y", "-loglevel", "error",
                    "-ss", f"{ts:.2f}", "-i", str(source_video),
                    "-frames:v", "1", "-vf", "scale=160:90", str(out_p),
                ],
                capture_output=True,
                timeout=8,
            )
        if not (f1.exists() and f2.exists()):
            return 20.0, 0.0
        im1 = Image.open(f1).convert("L")
        im2 = Image.open(f2).convert("L")
        diff = ImageChops.difference(im1, im2)
        motion = float(ImageStat.Stat(diff).mean[0])

        # Detectar menús/tablas con barras horizontales muy claras o fondos planos uniformes
        hist = im1.histogram()
        total_px = max(1, sum(hist))
        bright_flat = sum(hist[210:]) / total_px
        return round(motion, 2), round(bright_flat, 3)
    except Exception:
        return 20.0, 0.0
    finally:
        f1.unlink(missing_ok=True)
        f2.unlink(missing_ok=True)


def ensure_map_location_beat(
    source_video: Path,
    beats: List[Dict[str, Any]],
    duration: float,
    work_dir: Path = TEMP_DIR,
    window_start: Optional[float] = None,
    window_end: Optional[float] = None,
) -> List[Dict[str, Any]]:
    """
    Regla obligatoria de guía: el Acto `map_location` DEBE mostrar un mapa real de ubicación
    dentro de la MISMA ventana contigua [window_start, window_end] (nunca salta a otro capítulo).
    Si ese capítulo no tiene mapa real dentro de su propio rango, aborta con VisualComplianceRejectedError.
    """
    if not beats or not source_video or not Path(source_video).exists():
        return beats

    w_start = max(0.0, float(window_start)) if window_start is not None else 0.0
    w_end = min(float(duration or 0.0), float(window_end)) if window_end is not None else float(duration or 0.0)
    if w_end <= w_start + 5.0:
        w_start, w_end = 0.0, float(duration or 0.0)

    map_idx = next((i for i, b in enumerate(beats) if str(b.get("act") or "").lower() == "map_location"), None)
    if map_idx is None:
        return beats

    mb = beats[map_idx]
    s = float(mb.get("start_sec", 0.0))
    e = float(mb.get("end_sec", s + 2.4))
    best_cur = 0.0
    if w_start <= s and e <= w_end:
        mid_ts = [round(s + max(0.2, (e - s) * r), 2) for r in (0.3, 0.7)]
        for idx_c, ts in enumerate(mid_ts):
            tmp_f = work_dir / f"_mapchk_{os.getpid()}_{idx_c}.jpg"
            try:
                subprocess.run(
                    ["ffmpeg", "-y", "-loglevel", "error", "-ss", f"{ts:.2f}", "-i", str(source_video),
                     "-frames:v", "1", "-vf", "scale=120:68", str(tmp_f)],
                    capture_output=True, timeout=8,
                )
                if tmp_f.exists():
                    best_cur = max(best_cur, _frame_map_score(tmp_f))
            except Exception:
                pass
            finally:
                tmp_f.unlink(missing_ok=True)

        if best_cur >= 0.14:
            return beats

    # No había mapa en el timestamp elegido -> escaneo rápido SOLO dentro de [w_start, w_end]
    best_ts = None
    best_ratio = 0.0
    scan_start = max(0.5, w_start + 0.5)
    scan_end = max(scan_start + 2.0, min(w_end - 1.5, scan_start + 240.0))
    n_probes = 20
    probe_step = max(1.0, (scan_end - scan_start) / max(1, n_probes))
    for idx_f in range(n_probes):
        ts_p = round(scan_start + idx_f * probe_step, 1)
        if ts_p >= scan_end:
            break
        tmp_f = work_dir / f"_mapenf_{os.getpid()}_{idx_f:02d}.jpg"
        try:
            subprocess.run(
                ["ffmpeg", "-y", "-loglevel", "error", "-threads", "1",
                 "-ss", f"{ts_p:.2f}", "-i", str(source_video),
                 "-frames:v", "1", "-vf", "scale=120:68", "-q:v", "8", str(tmp_f)],
                capture_output=True, timeout=4,
            )
            if tmp_f.exists():
                sc = _frame_map_score(tmp_f)
                if sc > best_ratio:
                    best_ratio = sc
                    best_ts = ts_p
        except Exception:
            continue
        finally:
            tmp_f.unlink(missing_ok=True)

    if best_ts is not None and best_ratio >= 0.16:
        new_s = max(w_start, min(best_ts, max(w_start, w_end - 2.8)))
        new_e = round(min(w_end - 0.2, new_s + 2.5), 2)
        updated = list(beats)
        updated[map_idx] = {**mb, "start_sec": round(new_s, 2), "end_sec": new_e}
        print(f"[✓ Map Gate] Acto 'map_location' re-encajado dentro del capítulo ({w_start:.0f}s-{w_end:.0f}s): {s:.1f}s -> {new_s:.1f}s-{new_e:.1f}s (score={best_ratio:.2f}).")
        return updated

    raise VisualComplianceRejectedError(
        f"Capítulo sin mapa real en [{w_start:.0f}s-{w_end:.0f}s] (score_act2={best_cur:.2f}, max_cap={best_ratio:.2f})"
    )


def sanitize_gameplay_beats_against_menus(
    source_video: Path,
    beats: List[Dict[str, Any]],
    source_duration: float,
    work_dir: Path = TEMP_DIR,
    min_motion: float = 6.5,
    max_bright_ui_ratio: float = 0.42,
    window_start: Optional[float] = None,
    window_end: Optional[float] = None,
) -> List[Dict[str, Any]]:
    """
    Verifica visualmente cada acto de gameplay (no 'map_location') para evitar que
    entren menús de pausa o tablas de estadísticas recortadas lateralmente.
    Mantiene todo desplazamiento estrictamente dentro de [window_start, window_end].
    """
    if not beats or not source_video or not Path(source_video).exists():
        return beats

    cleaned: List[Dict[str, Any]] = []
    w_start = max(0.0, float(window_start)) if window_start is not None else 0.0
    w_end = min(float(source_duration or 0.0), float(window_end)) if window_end is not None else float(source_duration or 0.0)
    max_dur = w_end if w_end > w_start else float(source_duration or 0.0)
    map_ranges = [
        (float(mb.get("start_sec", 0.0)), float(mb.get("end_sec", 0.0)))
        for mb in beats if "map" in str(mb.get("act") or "").lower()
    ]

    for b in beats:
        act = str(b.get("act") or "").lower()
        s = float(b.get("start_sec", 0.0))
        e = float(b.get("end_sec", s + 4.0))
        beat_dur = max(2.5, e - s)

        if "map" in act:
            cleaned.append(b)
            continue

        motion, bright_ui = _measure_segment_motion_and_ui(source_video, s, beat_dur, work_dir)
        is_menu_or_table = (motion < min_motion) or (bright_ui >= max_bright_ui_ratio and motion < 14.0)
        if not is_menu_or_table:
            cleaned.append(b)
            continue

        best_s = s
        best_motion = motion
        for delta in (5.0, 10.0, -5.0, 16.0, -10.0, 24.0):
            cand_s = s + delta
            if cand_s < w_start or (max_dur > 0 and cand_s + beat_dur > max_dur - 0.3):
                continue
            # Nunca desplazar un acto de gameplay sobre el rango del mapa
            if any(cand_s < me + 2.0 and (cand_s + beat_dur) > ms - 2.0 for ms, me in map_ranges):
                continue
            c_mot, c_ui = _measure_segment_motion_and_ui(source_video, cand_s, beat_dur, work_dir)
            if c_mot >= min_motion and not (c_ui >= max_bright_ui_ratio and c_mot < 14.0):
                best_s = cand_s
                best_motion = c_mot
                break
            if c_mot > best_motion:
                best_s = cand_s
                best_motion = c_mot

        if abs(best_s - s) >= 0.5:
            print(
                f"[✓ GuideCompiler] Acto '{act or 'gameplay'}' desplazado {s:.1f}s -> {best_s:.1f}s "
                f"(menú/tabla estática evitada: motion {motion:.1f} -> {best_motion:.1f})"
            )
            cleaned.append({**b, "start_sec": round(best_s, 2), "end_sec": round(best_s + beat_dur, 2)})
        else:
            cleaned.append(b)

    return cleaned


def _extract_beat_aligned_transcript(
    segments: List[Dict[str, Any]],
    beats: List[Dict[str, Any]],
    window_start: float,
    window_end: float,
    max_chars: int = 1800,
) -> str:
    """
    Extrae contexto VTT alineado con la apertura del capítulo (para modelo/requisito)
    y los alrededores de cada beat compilado (incluidos Actos 3 y 4 tardíos),
    preservando presupuesto por tramo para que los actos finales nunca queden truncados.
    """
    if not segments:
        return ""

    w_start = max(0.0, float(window_start or 0.0))
    w_end = max(w_start, float(window_end or 0.0))
    opening_end = min(w_end, w_start + 18.0) if w_end > w_start else w_start + 18.0

    selected: List[Dict[str, Any]] = []
    seen_keys = set()
    used_chars = 0

    def _collect_window(win_s: float, win_e: float, char_budget: int) -> None:
        nonlocal used_chars
        bucket_chars = 0
        for seg in segments:
            st = float(seg.get("start", 0.0))
            en = float(seg.get("end", 0.0))
            if en < win_s or st > win_e:
                continue
            txt = str(seg.get("text") or "").strip()
            if not txt:
                continue
            key = (round(st, 2), txt)
            if key in seen_keys:
                continue
            line_len = len(f"[{st:.1f}s] {txt}") + 1
            if used_chars + line_len > max_chars or bucket_chars + line_len > char_budget:
                continue
            seen_keys.add(key)
            selected.append({"start": st, "text": txt})
            used_chars += line_len
            bucket_chars += line_len

    opening_budget = min(550, max(200, max_chars // 3))
    _collect_window(max(0.0, w_start - 2.0), opening_end, opening_budget)

    n_beats = max(1, len(beats or []))
    for idx_b, b in enumerate(beats or []):
        bs = float(b.get("start_sec", 0.0))
        be = float(b.get("end_sec", bs + 3.0))
        rem_beats = max(1, n_beats - idx_b)
        rem_chars = max(0, max_chars - used_chars)
        beat_budget = max(220, rem_chars // rem_beats)
        _collect_window(max(0.0, bs - 4.0), be + 4.0, beat_budget)

    selected.sort(key=lambda x: x["start"])
    return "\n".join(f"[{s['start']:.1f}s] {s['text']}" for s in selected)


def narrate_compiled_beats_from_video(
    source_video: Path,
    beats: List[Dict[str, Any]],
    title: str,
    profile: str = "short",
    work_dir: Path = TEMP_DIR,
    duration_cohort: str = "A_motion_24s_polarizing",
    transcript_context: str = "",
) -> List[Dict[str, Any]]:
    """
    Fase 2 (Alineación Visual 100%):
    1. Compila un proxy ligero (480p, 10fps, sin audio, ~1-2 MB) con los cortes YA definitivos
       (después del filtro anti-menús).
    2. Envía ese vídeo real a Gemini Vision (inline video/mp4) con los rangos exactos de cada acto.
    3. Verifica que el proxy no tenga overlays extranjeros ni incoherencia mecánica y reescribe
       `narration_es` anclado al HUD visible y al VTT real sin huecos mudos.
    """
    if not beats or not source_video or not Path(source_video).exists() or not os.getenv("GEMINI_API_KEY", "").strip():
        return beats

    proxy_mp4 = work_dir / f"_vision_proxy_{os.getpid()}.mp4"
    try:
        is_x_long = (profile or "short").lower() == "x_long"
        raw_rate = DEFAULT_TTS_RATE
        m_rate = re.search(r"([+-]?\d+)", raw_rate)
        rate_pct = int(m_rate.group(1)) if m_rate else 0
        if is_x_long:
            wps_min, wps_max = (2.4, 2.8)
        elif rate_pct >= 10:
            wps_min, wps_max = (2.6, 3.0)
        else:
            wps_min, wps_max = (2.3, 2.7)

        inputs: List[str] = []
        v_filters: List[str] = []
        concat_v: List[str] = []
        act_ranges: List[str] = []
        cur_t = 0.0
        for idx, b in enumerate(beats):
            s = float(b["start_sec"])
            e = float(b["end_sec"])
            d = max(1.8, e - s)
            min_w = max(5, int(round(d * wps_min)))
            max_w = max(min_w + 2, int(round(d * wps_max)))
            inputs.extend(["-ss", f"{s:.2f}", "-t", f"{d + 0.2:.2f}", "-i", str(source_video)])
            v_filters.append(
                f"[{idx}:v]fps=10,trim=duration={d:.3f},scale=480:272:force_original_aspect_ratio=decrease,"
                f"pad=480:272:(ow-iw)/2:(oh-ih)/2,setpts=PTS-STARTPTS,format=yuv420p,setsar=1[v{idx}]"
            )
            concat_v.append(f"[v{idx}]")
            act_ranges.append(
                f"- Acto {idx + 1} (`{b.get('act', 'step')}`): {cur_t:.1f}s a {cur_t + d:.1f}s "
                f"(duración {d:.1f}s, {min_w}-{max_w} palabras)"
            )
            cur_t += d

        fc = ";".join(v_filters) + f";{''.join(concat_v)}concat=n={len(beats)}:v=1:a=0[vout]"
        vcodec = "h264_videotoolbox" if os.uname().sysname == "Darwin" else "libx264"
        cmd = [
            "ffmpeg", "-y", "-loglevel", "error", "-threads", "1",
            *inputs, "-filter_complex", fc,
            "-map", "[vout]", "-c:v", vcodec, "-b:v", "450k", "-pix_fmt", "yuv420p", "-an",
            "-movflags", "+faststart", str(proxy_mp4),
        ]
        res = subprocess.run(cmd, capture_output=True, text=True, timeout=60)
        if (res.returncode != 0 or not proxy_mp4.exists()) and vcodec == "h264_videotoolbox":
            proxy_mp4.unlink(missing_ok=True)
            cmd_sw = [
                "ffmpeg", "-y", "-loglevel", "error", "-threads", "1",
                *inputs, "-filter_complex", fc,
                "-map", "[vout]", "-c:v", "libx264", "-preset", "ultrafast", "-crf", "30",
                "-pix_fmt", "yuv420p", "-an", "-movflags", "+faststart", str(proxy_mp4),
            ]
            res = subprocess.run(cmd_sw, capture_output=True, text=True, timeout=60)
        if res.returncode != 0 or not proxy_mp4.exists() or proxy_mp4.stat().st_size > 18 * 1024 * 1024:
            print(f"[GuideCompiler] Aviso proxy re-narración omitido (rc={res.returncode}): {(res.stderr or '')[:140]}")
            return beats

        from google.genai import types
        is_polarizing = (not is_x_long) and ("polarizing" in (duration_cohort or "").lower())
        if is_x_long:
            cta_rule = 'El último acto debe cerrar con "Guarda este post en marcadores para cuando juegues."'
        elif is_polarizing:
            cta_rule = (
                'Acto 1 en pirámide invertida: nombra el objeto/coche/arma/cifra/peligro EXACTO en <1.5s '
                '(cero intros genéricas ni preguntas retóricas), y Acto 4 cierra con UNA pregunta corta ligada '
                'a la mecánica vista + llamada a suscribirse como serie '
                '(ej: "¿Lo usarías en tu partida? Suscríbete para el próximo secreto de GTA 6.").'
            )
        else:
            cta_rule = (
                'Acto 1 en pirámide invertida: nombra el objeto/coche/arma/cifra/peligro EXACTO en <1.5s '
                '(cero intros genéricas ni preguntas retóricas), y Acto 4 cierra invitando a suscribirse como serie '
                '(ej: "Suscríbete para la próxima ubicación secreta de GTA 6.").'
            )
        clean_transcript_ctx = (transcript_context or "").strip()
        transcript_block = (
            f"\nTRANSCRIPCIÓN REAL DEL CREADOR ORIGINAL (úsa­la para extraer datos factuales exactos):\n"
            f"{clean_transcript_ctx}\n"
            if clean_transcript_ctx
            else ""
        )
        prompt = (
            f'Eres el narrador oficial de GTA 6 para una guía titulada "{title}".\n'
            "Te adjunto el VÍDEO YA MONTADO Y RECORTADO. Estos son los cortes exactos que vas a ver:\n"
            + "\n".join(act_ranges) + "\n"
            + transcript_block + "\n"
            "INSPECCIÓN PREVIA DE CALIDAD DEL PROXY (OBLIGATORIA):\n"
            '- Marca "compiled_has_foreign_overlay": true SOLO si el vídeo montado trae subtítulos/captions GRANDES en inglés editados por el creador, rótulos cortados en esquinas ("OCEAN BEACH", etc.) o botones animados "LIKE"/"SUBSCRIBE" (NUNCA por subtítulos pequeños nativos del juego, HUD o L1/R1).\n'
            '- Marca "compiled_mechanic_coherent": false SOLO si el montaje mezcla dos coches/objetos distintos o omite por completo la mecánica/recompensa prometida en el título.\n'
            '- Si rechazas, indica el motivo breve en "reject_reason".\n\n'
            "REGLA DE ORO (OBLIGATORIA):\n"
            "- LEE LITERALMENTE EL HUD Y TEXTOS DEL JUEGO EN PANTALLA (ej. `BOOMER LAUNCHER`, `BINOCULARS`, `MARKED BILLS`, nombres de barrios en el mapa como `Port Gellhorn`, `Ocean Beach`, `Vice-Dale County`) y escríbelos correctamente para que la voz no los deforme.\n"
            "- PROHIBIDO sustituir armas, equipamiento u objetos limpios visibles en el HUD por 'mercancía' o 'recompensa' (reserva 'mercancía'/'recompensa' SOLO para palabras prohibidas de drogas/contrabando).\n"
            "- EXTRAE DATOS REALES ACCIONABLES de la transcripción original (modelo exacto, barrio/zona de Leonida, capítulo o requisito previo de desbloqueo y recompensa en dinero/estadísticas) en Actos 2 y 3 en lugar de describir fotogramas obvios.\n"
            "- NUNCA inventes ni ordenes acciones que NO ocurran en el clip ('salta para planear', 'robar' si solo toma foto, 'recoger' si dispara, 'asegurar la mercancía' si saca binoculares).\n"
            "- PROHIBIDO decir 'en el mapa' si Acto 2 NO muestra un mapa de Leonida real, y PROHIBIDO usar clichés falsos tipo 'antes de que lo parcheen' en ubicaciones fijas.\n"
            "- Español neutro gamer (apto para LatAm y España, segunda persona directa, sin 'amigos' ni 'yo mismo conseguí', sin repetir 'bólido' ni repetir ningún sustantivo >2 veces).\n"
            f"- CUMPLE EL RANGO EXACTO DE PALABRAS DE CADA ACTO (no te quedes corto para evitar silencios muertos) y termina la última palabra pegada al cierre. {cta_rule}\n\n"
            f'Responde SOLO JSON válido con exactamente {len(beats)} elementos en "narrations":\n'
            '{"compiled_has_foreign_overlay": false, "compiled_mechanic_coherent": true, "reject_reason": "", "narrations": ["texto acto 1", "texto acto 2", ...]}'
        )
        client = get_gemini_client()
        resp = generate_content_with_retry(
            client=client,
            contents=[
                types.Part.from_bytes(data=proxy_mp4.read_bytes(), mime_type="video/mp4"),
                prompt,
            ],
            config={"response_mime_type": "application/json"},
        )
        data = json.loads(clean_srt_response(resp.text or "{}"))
        if isinstance(data, dict):
            has_foreign = data.get("compiled_has_foreign_overlay") is True
            mech_ok = data.get("compiled_mechanic_coherent", True) is not False
            if has_foreign or not mech_ok:
                rej_reason = str(data.get("reject_reason") or "").strip()
                raise VisualComplianceRejectedError(
                    f"Proxy compilado rechazado: foreign_overlay={has_foreign} | "
                    f"mechanic_coherent={mech_ok} | reason={rej_reason or 'sin detalle'}"
                )
            narrs = data.get("narrations") or []
        elif isinstance(data, list):
            narrs = [
                (item.get("narration_es") or item.get("text") or "") if isinstance(item, dict) else str(item or "")
                for item in data
            ]
        else:
            narrs = []
        if len(narrs) == len(beats):
            updated = []
            for b, new_n in zip(beats, narrs):
                clean_n = sanitize_banned_words(str(new_n or "").strip())
                updated.append({**b, "narration_es": clean_n or b.get("narration_es", "")})
            print(f"[✓ GuideCompiler] Guion re-narrado viendo el vídeo montado ({len(updated)} actos 100% alineados).")
            return updated
    except VisualComplianceRejectedError:
        raise
    except Exception as exc:
        print(f"[GuideCompiler] Aviso en re-narración sobre vídeo montado: {exc}")
    finally:
        proxy_mp4.unlink(missing_ok=True)
    return beats


def _compile_from_contiguous_windows(
    source_video: Path,
    video_id: str,
    ctx: Dict[str, Any],
    work_dir: Path,
    profile: str,
    duration_cohort: str = "A_motion_24s_polarizing",
) -> Optional[Tuple[Path, Path, Path, Dict[str, Any]]]:
    """
    Ejecuta la compilación Multi-Beat encerrada en UNA SOLA ventana contigua (tema único o 1 capítulo).
    Si un capítulo no tiene mapa real dentro de su propio rango, se descarta ese capítulo y se prueba
    el siguiente (máx 3); jamás mezcla timestamps entre capítulos distintos.
    """
    dur = float(ctx.get("duration") or 0)
    title = str(ctx.get("title") or "")
    chapters = ctx.get("chapters") or []
    segments = ctx.get("segments") or []
    windows = select_contiguous_chapter_windows(dur, chapters, title=title)
    if not windows:
        return None

    tag = "xlong" if profile == "x_long" else "mb"
    last_vis_err: Optional[VisualComplianceRejectedError] = None

    for w_idx, (w_start, w_end, ch_title) in enumerate(windows[:3]):
        print(f"[GuideCompiler] Ventana contigua #{w_idx + 1}: '{ch_title}' [{w_start:.1f}s - {w_end:.1f}s] (cohorte={duration_cohort})")
        plan = plan_multi_beat_guide(
            title,
            dur,
            chapters,
            segments,
            source_video=source_video,
            work_dir=work_dir,
            profile=profile,
            window_start=w_start,
            window_end=w_end,
            chapter_title=ch_title,
            duration_cohort=duration_cohort,
        )
        if not plan or not plan.get("beats"):
            continue

        clean_beats = sanitize_gameplay_beats_against_menus(
            source_video, plan["beats"], dur, work_dir, window_start=w_start, window_end=w_end
        )
        try:
            clean_beats = ensure_map_location_beat(
                source_video, clean_beats, dur, work_dir, window_start=w_start, window_end=w_end
            )
        except VisualComplianceRejectedError as vis_err:
            # Si hay más capítulos candidatos y el rechazo es por falta de mapa en este capítulo, probar el siguiente
            if "sin mapa real" in str(vis_err).lower() and w_idx + 1 < min(3, len(windows)):
                print(f"[GuideCompiler] Capítulo '{ch_title}' descartado ({vis_err}); probando siguiente capítulo...")
                last_vis_err = vis_err
                continue
            raise

        win_transcript = _extract_beat_aligned_transcript(segments, clean_beats, w_start, w_end)
        try:
            grounded_beats = narrate_compiled_beats_from_video(
                source_video,
                clean_beats,
                title,
                profile=profile,
                work_dir=work_dir,
                duration_cohort=duration_cohort,
                transcript_context=win_transcript,
            )
        except VisualComplianceRejectedError as vis_err:
            if w_idx + 1 < min(3, len(windows)):
                print(f"[GuideCompiler] Proxy de '{ch_title}' rechazado ({vis_err}); probando siguiente capítulo...")
                last_vis_err = vis_err
                continue
            raise

        dub_mp3 = work_dir / f"{video_id}_{tag}_dub.mp3"
        synced_beats, ok_tts = sync_beats_with_voiceover(grounded_beats, dur, dub_mp3, work_dir, profile=profile)
        if not ok_tts or not synced_beats:
            continue

        comp_mp4 = work_dir / f"{video_id}_{tag}_compiled.mp4"
        srt_path = work_dir / f"{video_id}_{tag}_es.srt"
        ok_vid, _ = compile_multi_beat_video(source_video, synced_beats, comp_mp4, srt_path)
        if not ok_vid or not comp_mp4.exists():
            continue

        plan["chapter_window"] = {"start_sec": w_start, "end_sec": w_end, "chapter_title": ch_title}
        return comp_mp4, srt_path, dub_mp3, plan

    if last_vis_err is not None:
        raise last_vis_err
    return None


def build_multi_beat_guide_package(
    url: str,
    video_id: str,
    source_video: Path,
    work_dir: Path = TEMP_DIR,
    profile: str = "short",
) -> Optional[Tuple[Path, Path, Path, Dict[str, Any]]]:
    """
    Pipeline completo de compilación Multi-Beat (2 fases visualmente alineadas, 1 solo capítulo contiguo):
    - profile="short": 14-19s para YouTube Shorts y TikTok (9:16).
    - profile="x_long": 45-70s para X (Twitter) en 16:9 nativo.
    """
    try:
        ctx = fetch_long_guide_context(url, video_id, work_dir)
        dur = float(ctx.get("duration") or 0)
        min_src = 65.0 if profile == "x_long" else 45.0
        if dur < min_src:
            return None
        return _compile_from_contiguous_windows(source_video, video_id, ctx, work_dir, profile)
    except VisualComplianceRejectedError:
        raise
    except Exception as e:
        print(f"[GuideCompiler] Aviso fallback a flujo estándar: {e}")
        return None


def build_multi_beat_guide_package_from_url(
    url: str,
    video_id: str,
    work_dir: Path = TEMP_DIR,
    profile: str = "short",
    duration_cohort: str = "A_motion_24s_polarizing",
) -> Optional[Tuple[Path, Path, Path, Dict[str, Any]]]:
    """
    Descarga y compila una guía Multi-Beat directamente desde URL (YouTube o X)
    con coherencia estricta por capítulo único y cadena de fallbacks anti-bot de 3 niveles.
    """
    if "/shorts/" in (url or "").lower():
        return None
    tag = "xlong" if profile == "x_long" else "mb"
    src_mp4 = work_dir / f"{video_id}_{tag}_src.mp4"
    try:
        ctx = fetch_long_guide_context(url, video_id, work_dir)
        dur = float(ctx.get("duration") or 0)
        min_src = 65.0 if profile == "x_long" else 45.0
        if dur < min_src:
            print(f"[GuideCompiler] Omitido ({video_id}): duración {dur:.1f}s < mínimo {min_src:.0f}s.")
            return None

        max_h = 720 if dur > 900.0 else (1080 if dur > 300.0 else 3840)
        dl_timeout = 300 if dur > 900.0 else 180
        fmt_sel = (
            f"bestvideo[height<={max_h}][ext=mp4]+bestaudio[ext=m4a]/"
            f"bestvideo[height<={max_h}]+bestaudio/best[height<={max_h}][ext=mp4]/best"
        )
        if max_h < 3840:
            print(f"[GuideCompiler] Vídeo largo ({dur:.0f}s > 300s): descargando en {max_h}p (timeout={dl_timeout}s) para evitar timeout 4K.")
        dl_res = subprocess.run([
            sys.executable, "-m", "yt_dlp", *get_yt_dlp_cookie_args(), "--impersonate", "chrome", "--no-check-certificates",
            "-f", fmt_sel, "--merge-output-format", "mp4", "-o", str(src_mp4), url
        ], capture_output=True, text=True, timeout=dl_timeout)
        if dl_res.returncode != 0 or not src_mp4.exists():
            notify_yt_dlp_cookie_alert(dl_res.stderr or "")
            print(f"[GuideCompiler] Reintentando descarga con fallback tv_embedded/android_vr ({video_id}, rc={dl_res.returncode})...")
            src_mp4.unlink(missing_ok=True)
            dl_res = subprocess.run([
                sys.executable, "-m", "yt_dlp", *get_yt_dlp_fallback_args(), "--force-ipv4", "--no-check-certificates",
                "-f", fmt_sel, "--merge-output-format", "mp4", "-o", str(src_mp4), url
            ], capture_output=True, text=True, timeout=dl_timeout)
        if dl_res.returncode != 0 or not src_mp4.exists():
            print(f"[GuideCompiler] Tier-3 fallback ios/mweb sin cookies ({video_id}, rc={dl_res.returncode})...")
            src_mp4.unlink(missing_ok=True)
            deno_only = [a for a in get_yt_dlp_fallback_args() if "player_client" not in a and a != "--extractor-args"]
            dl_res = subprocess.run([
                sys.executable, "-m", "yt_dlp", *deno_only,
                "--extractor-args", "youtube:player_client=ios,mweb,web_safari",
                "--impersonate", "chrome", "--force-ipv4", "--no-check-certificates",
                "-f", fmt_sel, "--merge-output-format", "mp4", "-o", str(src_mp4), url
            ], capture_output=True, text=True, timeout=dl_timeout)
        if dl_res.returncode != 0 or not src_mp4.exists():
            err_tail = (dl_res.stderr or "").strip().splitlines()[-1:] or ["unknown"]
            print(f"[GuideCompiler] Falló descarga origen ({video_id}, rc={dl_res.returncode}): {err_tail[0]}")
            return None

        return _compile_from_contiguous_windows(
            src_mp4, video_id, ctx, work_dir, profile, duration_cohort=duration_cohort
        )
    except VisualComplianceRejectedError:
        raise
    except Exception as e:
        print(f"[GuideCompiler] Aviso fallback desde URL: {e}")
        return None
    finally:
        for leftover in work_dir.glob(f"{video_id}_{tag}_src*"):
            try:
                leftover.unlink(missing_ok=True)
            except Exception:
                pass
