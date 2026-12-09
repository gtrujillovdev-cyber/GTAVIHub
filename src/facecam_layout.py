"""Layout Clipero: cámara del streamer arriba, juego abajo (9:16).

Un clip de Twitch es 16:9 con la webcam pequeña en una esquina. El recorte vertical
centrado la deja fuera, y en un clip de reacción la cara es lo principal.

1. ``detect_stream_layout()`` pide a Gemini Vision (ya usado en el pipeline) la caja
   de la webcam y la franja de subtítulos quemados del streamer, si los hay.
2. ``build_stacked_vertical()`` monta 1080x1920: webcam arriba, juego abajo
   (recorte centrado que evita la webcam y la franja de subtítulos) y el crédito
   ``@streamer`` en la unión. Codifica con FFMPEG_VIDEO_CODEC (h264_videotoolbox).
"""
from __future__ import annotations

import json
import re
import statistics
import subprocess
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from .config import FFMPEG_VIDEO_CODEC, FFMPEG_BITRATE_1080P, FFMPEG_THREADS, is_quant_busy

OUT_W, OUT_H = 1080, 1920
MAX_CAM_H = 760      # la cámara nunca ocupa más del ~40 % de la pantalla
MIN_CAM_H = 480

_PROMPT = (
    "This is a frame from a Twitch livestream of a video game. Answer ONLY with JSON, no prose:\n"
    '{"facecam": {"x": 0.0, "y": 0.0, "w": 0.0, "h": 0.0} or null, '
    '"burned_captions": {"y_top": 0.0, "y_bottom": 0.0} or null}\n'
    "facecam = the streamer's webcam overlay (a real person's camera, not a game character), "
    "as fractions of the frame width/height. burned_captions = the vertical band of live "
    "subtitles already drawn over the video by the streamer, if any. Use null when absent."
)


def _probe_size(video: Path) -> Tuple[int, int]:
    out = subprocess.run(
        ["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries", "stream=width,height",
         "-of", "csv=p=0:s=x", str(video)], capture_output=True, text=True, timeout=15,
    ).stdout.strip()
    w, h = out.split("x")[:2]
    return int(w), int(h)


def _from_box_2d(box: Any) -> Optional[Dict[str, float]]:
    """Formato nativo de Gemini: [ymin, xmin, ymax, xmax] en escala 0-1000."""
    try:
        ymin, xmin, ymax, xmax = (float(v) for v in box)
    except Exception:
        return None
    scale = 1000.0 if max(ymin, xmin, ymax, xmax) > 1.5 else 1.0
    return {"x": xmin / scale, "y": ymin / scale, "w": (xmax - xmin) / scale, "h": (ymax - ymin) / scale}


def parse_layout_json(text: str) -> Dict[str, Any]:
    """Extrae y valida el JSON de Gemini. Devuelve {"facecam": dict|None, "burned_captions": dict|None}."""
    m = re.search(r"\{.*\}", text or "", re.S)
    try:
        data = json.loads(m.group(0)) if m else {}
    except Exception:
        data = {}
    out: Dict[str, Any] = {"facecam": None, "burned_captions": None}
    fc = data.get("facecam")
    if isinstance(fc, dict) and "box_2d" in fc:
        fc = _from_box_2d(fc["box_2d"])
    if isinstance(fc, dict):
        try:
            x, y, w, h = (float(fc[k]) for k in ("x", "y", "w", "h"))
            # Webcam plausible: entre el 8 % y el 50 % del ancho, dentro del fotograma.
            if 0.08 <= w <= 0.5 and 0.08 <= h <= 0.6 and x >= 0 and y >= 0 and x + w <= 1.01 and y + h <= 1.01:
                out["facecam"] = {"x": x, "y": y, "w": min(w, 1 - x), "h": min(h, 1 - y)}
        except Exception:
            pass
    bc = data.get("burned_captions")
    if isinstance(bc, dict) and "box_2d" in bc:
        _b = _from_box_2d(bc["box_2d"])
        bc = {"y_top": _b["y"], "y_bottom": _b["y"] + _b["h"]} if _b else None
    if isinstance(bc, dict):
        try:
            t, b = float(bc["y_top"]), float(bc["y_bottom"])
            if 0 <= t < b <= 1.01 and (b - t) <= 0.35:
                out["burned_captions"] = {"y_top": t, "y_bottom": min(b, 1.0)}
        except Exception:
            pass
    return out


def merge_layouts(layouts: List[Dict[str, Any]]) -> Dict[str, Any]:
    """Combina varias lecturas: mediana de las cajas válidas (Gemini varía entre llamadas)."""
    out: Dict[str, Any] = {"facecam": None, "burned_captions": None}
    fcs = [l["facecam"] for l in layouts if l.get("facecam")]
    if fcs and len(fcs) * 2 >= len(layouts):
        out["facecam"] = {k: statistics.median(f[k] for f in fcs) for k in ("x", "y", "w", "h")}
    bcs = [l["burned_captions"] for l in layouts if l.get("burned_captions")]
    if bcs and len(bcs) * 2 >= len(layouts):
        out["burned_captions"] = {k: statistics.median(b[k] for b in bcs) for k in ("y_top", "y_bottom")}
    return out


def detect_stream_layout(video: Path, samples: Tuple[float, ...] = (2.0, 0.5, 0.8)) -> Dict[str, Any]:
    """Mira 3 fotogramas (seg. 2, 50 % y 80 %) y se queda con la lectura mayoritaria."""
    try:
        dur = float(subprocess.run(["ffprobe", "-v", "quiet", "-show_entries", "format=duration", "-of", "csv=p=0",
                                    str(video)], capture_output=True, text=True, timeout=10).stdout.strip() or 0)
    except Exception:
        dur = 0.0
    times = [t if t >= 1.0 else t * dur for t in samples if (t >= 1.0 or dur > 4)]
    layouts = [_detect_one(video, t, i) for i, t in enumerate(times or [2.0])]
    layout = merge_layouts(layouts)
    print(f"[Facecam] Layout detectado: {layout}")
    return layout


def _detect_one(video: Path, at_sec: float, idx: int = 0) -> Dict[str, Any]:
    frame = video.parent / f"_layout_{video.stem}_{idx}.jpg"
    try:
        subprocess.run(["ffmpeg", "-y", "-ss", f"{at_sec:.2f}", "-i", str(video), "-vframes", "1",
                        "-q:v", "4", "-vf", "scale=960:-2", str(frame)], capture_output=True, timeout=15)
        if not frame.exists():
            return {"facecam": None, "burned_captions": None}
        from google.genai import types
        from .translator import get_gemini_client, generate_content_with_retry
        resp = generate_content_with_retry(
            client=get_gemini_client(),
            contents=[types.Part.from_bytes(data=frame.read_bytes(), mime_type="image/jpeg"), _PROMPT],
        )
        return parse_layout_json(getattr(resp, "text", "") or "")
    except Exception as e:
        print(f"[Facecam] Detección no disponible: {e}")
        return {"facecam": None, "burned_captions": None}
    finally:
        frame.unlink(missing_ok=True)


def _even(v: float) -> int:
    return max(2, int(round(v / 2.0)) * 2)


def compute_stack_geometry(src_w: int, src_h: int, layout: Dict[str, Any]) -> Optional[Dict[str, int]]:
    """Calcula los recortes. None si no hay webcam (se usa el render normal)."""
    fc = layout.get("facecam")
    if not fc:
        return None
    cam = {"x": _even(fc["x"] * src_w), "y": _even(fc["y"] * src_h),
           "w": _even(fc["w"] * src_w), "h": _even(fc["h"] * src_h)}
    cam["w"] = min(cam["w"], src_w - cam["x"])
    cam["h"] = min(cam["h"], src_h - cam["y"])
    cam_out_h = _even(min(MAX_CAM_H, max(MIN_CAM_H, OUT_W * cam["h"] / max(cam["w"], 1))))
    game_out_h = OUT_H - cam_out_h

    # Franja vertical útil del juego: sin la banda de subtítulos quemados (nos quedamos con la parte mayor).
    g_top, g_bot = 0, src_h
    bc = layout.get("burned_captions")
    if bc:
        t, b = int(bc["y_top"] * src_h), int(bc["y_bottom"] * src_h)
        g_top, g_bot = (0, t) if t >= src_h - b else (b, src_h)
    g_h = _even(g_bot - g_top)
    g_w = _even(min(src_w, g_h * OUT_W / game_out_h))
    if g_w >= src_w:  # fuente muy estrecha: recortar alto en vez de ancho
        g_w = _even(src_w)
        g_h = _even(min(g_h, g_w * game_out_h / OUT_W))
    # Centrado, pero apartándose de la webcam si se solapan en horizontal.
    gx = (src_w - g_w) // 2
    cam_l, cam_r = cam["x"], cam["x"] + cam["w"]
    if gx < cam_r and gx + g_w > cam_l:
        gx = cam_r if cam_l < src_w / 2 else cam_l - g_w
        gx = max(0, min(gx, src_w - g_w))
    return {
        "cam_x": cam["x"], "cam_y": cam["y"], "cam_w": cam["w"], "cam_h": cam["h"], "cam_out_h": cam_out_h,
        "game_x": _even(gx), "game_y": _even(g_top), "game_w": g_w, "game_h": g_h, "game_out_h": game_out_h,
        "has_burned_captions": int(bool(bc)),
    }


def render_credit_png(handle: str, out_png: Path) -> Optional[Path]:
    try:
        from PIL import Image, ImageDraw
        from .video_editor import get_best_font
        text = f"@{handle.lstrip('@')}"
        font = get_best_font(46)
        tmp = Image.new("RGBA", (10, 10))
        l, t, r, b = ImageDraw.Draw(tmp).textbbox((0, 0), text, font=font)
        pad_x, pad_y = 26, 14
        img = Image.new("RGBA", (r - l + 2 * pad_x, b - t + 2 * pad_y), (0, 0, 0, 0))
        d = ImageDraw.Draw(img)
        d.rounded_rectangle((0, 0, img.width - 1, img.height - 1), radius=img.height // 2, fill=(145, 70, 255, 215))
        d.text((pad_x - l, pad_y - t), text, font=font, fill=(255, 255, 255, 255))
        img.save(out_png)
        return out_png
    except Exception as e:
        print(f"[Facecam] Crédito no renderizado: {e}")
        return None


def build_filter(g: Dict[str, int], with_credit: bool) -> str:
    f = (
        f"[0:v]crop={g['cam_w']}:{g['cam_h']}:{g['cam_x']}:{g['cam_y']},"
        f"scale={OUT_W}:{g['cam_out_h']}:force_original_aspect_ratio=increase,crop={OUT_W}:{g['cam_out_h']}[cam];"
        f"[0:v]crop={g['game_w']}:{g['game_h']}:{g['game_x']}:{g['game_y']},"
        f"scale={OUT_W}:{g['game_out_h']}:force_original_aspect_ratio=increase,crop={OUT_W}:{g['game_out_h']}[game];"
        f"[cam][game]vstack=inputs=2,setsar=1[stack]"
    )
    if with_credit:
        f += f";[stack][1:v]overlay=36:{g['cam_out_h']}-h/2[out]"
    else:
        f += ";[stack]null[out]"
    return f


def build_stacked_vertical(video: Path, out: Path, handle: str, layout: Dict[str, Any]) -> Optional[Dict[str, int]]:
    """Genera el 9:16 apilado. Devuelve la geometría usada o None si no aplica o falla."""
    try:
        w, h = _probe_size(video)
    except Exception as e:
        print(f"[Facecam] ffprobe falló: {e}")
        return None
    if h >= w:
        return None  # ya es vertical
    g = compute_stack_geometry(w, h, layout)
    if not g:
        return None
    credit = render_credit_png(handle, video.parent / f"_credit_{video.stem}.png") if handle else None
    threads = "1" if is_quant_busy() else str(FFMPEG_THREADS)
    cmd = ["ffmpeg", "-y", "-threads", threads, "-i", str(video)]
    if credit:
        cmd += ["-i", str(credit)]
    cmd += ["-filter_complex", build_filter(g, bool(credit)), "-map", "[out]", "-map", "0:a?",
            "-c:v", FFMPEG_VIDEO_CODEC, "-b:v", FFMPEG_BITRATE_1080P, "-pix_fmt", "yuv420p",
            "-c:a", "copy", str(out)]
    try:
        res = subprocess.run(cmd, capture_output=True, text=True, timeout=600)
        if res.returncode != 0 or not out.exists():
            print(f"[Facecam] ffmpeg falló: {(res.stderr or '')[-400:]}")
            return None
        print(f"[✓ Facecam] Layout cámara arriba / juego abajo generado ({g['cam_out_h']}px + {g['game_out_h']}px).")
        return g
    finally:
        if credit:
            credit.unlink(missing_ok=True)
