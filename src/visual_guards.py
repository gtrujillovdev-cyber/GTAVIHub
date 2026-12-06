"""
src/visual_guards.py — Fuente única de verdad para detección de mapa de Leonida y reglas de auditoría visual.
Evita duplicidades y umbrales divergentes entre guide_story_compiler, thumbnail_generator y quality_gate.
"""

from pathlib import Path
from PIL import Image


VISUAL_COMPLIANCE_PROMPT_RULE = (
    'AUDITORÍA VISUAL OBLIGATORIA: marca "has_facecam": true SI aparece una webcam/cara de una persona real '
    '(streamer/youtuber) superpuesta al gameplay (NO personajes 3D de GTA 6). '
    'Marca "has_burned_english_subs": true SI el vídeo original trae textos/rótulos/subtítulos GRANDES '
    'en inglés editados por el creador o botones/banners animados de "LIKE", "SUBSCRIBE", "FOLLOW" '
    'en CUALQUIER zona de la pantalla (tercio inferior, centro o parte superior, incluidos rótulos cortados '
    'en esquinas superiores) tapando o ensuciando el gameplay '
    '(NUNCA por subtítulos pequeños nativos del propio juego GTA 6 en la parte inferior, HUD, mapa o prompts de botones como L1/R1). '
    'Marca "is_gta6_gameplay": false ÚNICAMENTE si muestra anuncios/sponsors de software (HitPaw, VPNs, apps), '
    'pantallas de escritorio/navegador o personas en vida real fuera del videojuego '
    '(NUNCA marques false por parecerse a GTA V/Online, ya que GTA 6 comparte estética y HUD similar).'
)


def frame_map_score(img_path: Path) -> float:
    """Devuelve proporción (0..1) de píxeles cian/turquesa/verde-mapa típicos del mapa de Leonida en GTA 6."""
    try:
        im = Image.open(img_path).convert("RGB").resize((120, 68), Image.Resampling.BILINEAR)
        px = list(im.getdata())
        n_px = max(1, len(px))
        cyan_green = sum(
            1 for r, g, b in px
            if (b > 115 and g > 120 and r < 95) or (g > 150 and r < 140 and b < 140)
        )
        return cyan_green / n_px
    except Exception:
        return 0.0


def is_map_or_menu_frame(img_path: Path) -> bool:
    """Detecta si un fotograma corresponde al mapa 2D/3D o barra superior de menú de pausa (MAP / BRIEF / PROGRESS)."""
    try:
        im = Image.open(img_path).convert("RGB").resize((160, 90), Image.Resampling.BILINEAR)
        px = list(im.getdata())
        n_px = max(1, len(px))
        cyan_green = sum(
            1 for r, g, b in px
            if (b > 115 and g > 120 and r < 95) or (g > 150 and r < 140 and b < 140)
        )
        ratio = cyan_green / n_px
        if ratio >= 0.28:
            return True
        top_strip = px[:160 * 10]
        top_luma = sum((r + g + b) / 3.0 for r, g, b in top_strip) / max(1, len(top_strip))
        if top_luma < 28.0 and ratio >= 0.12:
            return True
    except Exception:
        pass
    return False
