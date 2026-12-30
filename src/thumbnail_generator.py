import os
import json
import hashlib
import textwrap
import subprocess
from pathlib import Path
from typing import Optional, Dict, Any
from PIL import Image, ImageDraw, ImageFont, ImageEnhance, ImageFilter

from .config import CANVAS_WIDTH, CANVAS_HEIGHT, DATA_DIR
from .emoji_renderer import (
    split_text_and_emojis,
    measure_composite_line,
    draw_composite_line,
    clean_text_preserve_emojis
)


def extract_keyframe(video_path: Path, output_frame: Path, timestamp_sec: float = 3.0) -> bool:
    """Extrae un fotograma clave del vídeo usando ffmpeg."""
    try:
        cmd = [
            "ffmpeg", "-y",
            "-ss", str(timestamp_sec),
            "-i", str(video_path),
            "-vframes", "1",
            "-q:v", "2",
            str(output_frame)
        ]
        subprocess.run(cmd, capture_output=True, text=True)
        return output_frame.exists()
    except Exception as e:
        print(f"[!] Error extrayendo fotograma: {e}")
        return False


def get_best_font(size: int = 70):
    """Obtiene tipografía oficial de marca (Montserrat Black / Anton) o fallback macOS."""
    base_fonts = Path(__file__).resolve().parent.parent / "assets" / "fonts"
    font_configs = [
        (str(base_fonts / "Montserrat-Black.ttf"), 0),
        (str(base_fonts / "Anton-Regular.ttf"), 0),
        ("/System/Library/Fonts/Supplemental/Arial Bold.ttf", 0),
        ("/System/Library/Fonts/Avenir Next.ttc", 8),
        ("/System/Library/Fonts/HelveticaNeue.ttc", 9),
        ("/System/Library/Fonts/Supplemental/Futura.ttc", 0),
        ("/System/Library/Fonts/Supplemental/DIN Alternate Bold.ttf", 0),
    ]
    for path, idx in font_configs:
        if os.path.exists(path):
            try:
                if path.endswith(".ttc"):
                    return ImageFont.truetype(path, size, index=idx)
                else:
                    return ImageFont.truetype(path, size)
            except Exception:
                continue
    return ImageFont.load_default()


def _apply_color_tone(img: Image.Image, tone: str) -> Image.Image:
    """Aplica un tono de color según la tendencia viral detectada."""
    r, g, b = img.split()
    if tone == "neon_miami":
        r = r.point(lambda i: min(255, int(i * 1.08)))
        b = b.point(lambda i: min(255, int(i * 1.12)))
    elif tone == "orange_fire":
        r = r.point(lambda i: min(255, int(i * 1.15)))
        g = g.point(lambda i: min(255, int(i * 0.95)))
    elif tone == "bright_pop":
        r = r.point(lambda i: min(255, int(i * 1.05)))
        g = g.point(lambda i: min(255, int(i * 1.05)))
        b = b.point(lambda i: min(255, int(i * 1.05)))
    # dark_cinematic: sin ajuste de canales
    return Image.merge("RGB", (r, g, b))


def _draw_hook_text(draw_or_img: Any, text: str, img_w: int, img_h: int, style: Dict[str, Any], target_img: Optional[Image.Image] = None) -> None:
    """
    Dibuja el texto del gancho viral con contorno grueso estilo YouTube trending
    y renderizado composite de emojis (cero rectángulos vacíos '[]').
    """
    if not text:
        return

    if isinstance(draw_or_img, Image.Image):
        target_img = draw_or_img
        draw = ImageDraw.Draw(target_img)
    else:
        draw = draw_or_img
        if target_img is None and hasattr(draw, "_image"):
            target_img = draw._image

    clean_text = clean_text_preserve_emojis(text)
    if not clean_text:
        return

    font_size = max(32, int(img_h * style.get("font_size_ratio", 0.07)))
    font = get_best_font(font_size)

    # Limitar a 2 líneas de ~22 chars
    wrapped = textwrap.wrap(clean_text[:80], width=22)[:2]
    line_h = font_size + 8
    total_h = len(wrapped) * line_h
    y_start = img_h - total_h - int(img_h * 0.08)

    stroke_w = style.get("text_stroke_width", 6)
    raw_stroke = style.get("text_stroke", [0, 0, 0])
    raw_fill = style.get("text_color", [255, 230, 0])
    stroke_c = tuple(raw_stroke) + (255,) if len(raw_stroke) == 3 else tuple(raw_stroke)
    fill_c = tuple(raw_fill) + (255,) if len(raw_fill) == 3 else tuple(raw_fill)

    for i, line in enumerate(wrapped):
        tokens = split_text_and_emojis(line)
        line_w, _ = measure_composite_line(tokens, font, emoji_size=font_size)
        x = (img_w - line_w) // 2
        y = y_start + i * line_h

        if target_img is not None:
            draw_composite_line(
                target_img=target_img,
                draw=draw,
                tokens=tokens,
                x=x,
                y=y,
                font=font,
                fill_color=fill_c,
                stroke_color=stroke_c,
                stroke_width=stroke_w,
                emoji_size=font_size
            )
        else:
            # Fallback seguro: solo texto alfanumérico sin emojis para no dibujar rectángulos
            cur_x = x
            for kind, content in tokens:
                if kind == "text":
                    clean_c = re.sub(r'[^\w\s\d¡!¿?,\.:\'-áéíóúÁÉÍÓÚñÑüÜ#$€%&/()+=@_\"“”«»]', '', content)
                    if not clean_c:
                        continue
                    for dx in range(-stroke_w, stroke_w + 1, 2):
                        for dy in range(-stroke_w, stroke_w + 1, 2):
                            if dx != 0 or dy != 0:
                                draw.text((cur_x + dx, y + dy), clean_c, font=font, fill=stroke_c[:3])
                    draw.text((cur_x, y), clean_c, font=font, fill=fill_c[:3])
                    bb = draw.textbbox((0, 0), clean_c, font=font)
                    cur_x += (bb[2] - bb[0])


def create_video_thumbnail(
    video_path: Path,
    output_thumb_path: Path,
    hook_text: str = "",
    creator_tag: str = "",
    is_short: bool = False,
    style: Optional[Dict[str, Any]] = None
) -> Optional[Path]:
    """
    Genera una miniatura viral adaptada al estilo tendencia actual:
    - Fotograma clave del vídeo renderizado.
    - Realce de color, contraste y saturación según perfil viral.
    - Tono de color (neon_miami, orange_fire, bright_pop, dark_cinematic).
    - Viñeta oscura inferior configurable.
    - Texto de gancho bold con contorno (estilo YouTube trending).
    """
    # Cargar perfil viral si no se pasa explícitamente
    if style is None:
        try:
            from .viral_thumbnail_style import get_viral_style
            style = get_viral_style()
        except Exception:
            style = {
                "saturation": 1.35, "contrast": 1.25, "brightness": 1.05,
                "text_color": [255, 230, 0], "text_stroke": [0, 0, 0],
                "text_stroke_width": 6, "font_size_ratio": 0.07,
                "bottom_gradient": True, "vignette_alpha": 120,
                "color_tone": "neon_miami", "text_hook": True,
            }

    temp_frame = output_thumb_path.with_suffix(".tmp_frame.jpg")

    # Multi-keyframe: extraer varios candidatos tras desaparecer el gancho (t>4s) y elegir el de mayor contraste/brillo
    best_frame = None
    best_energy = -1.0
    candidate_timestamps = [4.5, 8.0, 12.0]

    # Obtener duración total para añadir un candidato a mitad del vídeo
    try:
        dur_probe = subprocess.run(
            ["ffprobe", "-v", "quiet", "-show_entries", "format=duration", "-of", "csv=p=0", str(video_path)],
            capture_output=True, text=True, timeout=10
        )
        total_dur = float(dur_probe.stdout.strip()) if dur_probe.stdout.strip() else 0
        if total_dur > 14:
            candidate_timestamps.append(round(total_dur / 2, 1))
        elif total_dur > 4:
            candidate_timestamps = [round(total_dur * 0.25, 1), round(total_dur * 0.55, 1), round(total_dur * 0.8, 1)]
    except Exception:
        pass

    from PIL import ImageStat
    for ts in candidate_timestamps:
        cand_frame = output_thumb_path.with_suffix(f".cand_{ts:.0f}.jpg")
        if extract_keyframe(video_path, cand_frame, timestamp_sec=ts) and cand_frame.exists():
            try:
                cand_img = Image.open(cand_frame).convert("RGB").resize((320, 180), Image.Resampling.LANCZOS)
                stat = ImageStat.Stat(cand_img)
                # Energía visual nativa con Pillow: prioriza fotogramas luminosos y nítidos (penaliza planos nocturnos oscuros)
                mean_luma = sum(stat.mean) / 3.0
                dark_penalty = -150.0 if mean_luma < 45.0 else 0.0
                energy = sum(stat.stddev) * 1.8 + sum(stat.mean) * 0.9 + dark_penalty
                if energy > best_energy:
                    best_energy = energy
                    if best_frame and best_frame.exists():
                        best_frame.unlink(missing_ok=True)
                    best_frame = cand_frame
                else:
                    cand_frame.unlink(missing_ok=True)
            except Exception:
                cand_frame.unlink(missing_ok=True)

    if best_frame and best_frame.exists():
        best_frame.rename(temp_frame)
    elif not temp_frame.exists():
        extract_keyframe(video_path, temp_frame, timestamp_sec=1.0)

    target_w, target_h = (CANVAS_WIDTH, CANVAS_HEIGHT) if is_short else (1280, 720)

    if temp_frame.exists():
        img = Image.open(temp_frame).convert("RGB")
        try:
            temp_frame.unlink()
        except OSError:
            pass
    else:
        img = Image.new("RGB", (target_w, target_h), (25, 20, 30))

    img = img.resize((target_w, target_h), Image.Resampling.LANCZOS)

    # Realce según perfil viral
    img = ImageEnhance.Color(img).enhance(style.get("saturation", 1.35))
    img = ImageEnhance.Contrast(img).enhance(style.get("contrast", 1.25))
    img = ImageEnhance.Brightness(img).enhance(style.get("brightness", 1.05))

    # Tono de color tendencia
    img = _apply_color_tone(img, style.get("color_tone", "neon_miami"))

    img = img.convert("RGBA")

    # Viñeta inferior: Solo para vídeos horizontales (16:9) con texto explicativo.
    # En Shorts verticales, mantener el fotograma 100% limpio y brillante sin oscurecer la imagen.
    if not is_short and style.get("bottom_gradient", True):
        overlay = Image.new("RGBA", (target_w, target_h), (0, 0, 0, 0))
        draw_ov = ImageDraw.Draw(overlay)
        grad_h = int(target_h * 0.35)
        max_alpha = style.get("vignette_alpha", 120)
        for y in range(grad_h):
            alpha = int(max_alpha * (y / grad_h))
            y_pos = target_h - grad_h + y
            draw_ov.line([(0, y_pos), (target_w, y_pos)], fill=(0, 0, 0, alpha))
        img = Image.alpha_composite(img, overlay)

    # Texto de gancho viral: SOLO para miniaturas horizontales 16:9 (YouTube estándar).
    # En Shorts verticales 9:16, NO dibujar texto superpuesto en el tercio inferior para evitar
    # colisiones con la interfaz de TikTok/Reels/Shorts y duplicidades con el gancho del vídeo.
    if not is_short and style.get("text_hook", True) and hook_text:
        draw = ImageDraw.Draw(img)
        _draw_hook_text(draw, hook_text, target_w, target_h, style, target_img=img)

    final_rgb = img.convert("RGB")
    final_rgb.save(output_thumb_path, "JPEG", quality=95)
    tone = style.get("color_tone", "?")
    source = style.get("analysis_source", "default")
    print(f"[✓] Miniatura viral generada ({tone}, {source}) -> {output_thumb_path.name}")
    return output_thumb_path


def _classify_caspahz_cover_badge(title_text: str, category_hint: str = "") -> tuple[str, tuple[int, int, int], tuple[int, int, int]]:
    """Devuelve (texto_pildora, color_fondo_rgb, color_texto_rgb) consistente para el feed estilo Caspahz."""
    blob = f"{title_text} {category_hint}".lower()
    if any(k in blob for k in ("coche", "auto", "bugatti", "supercar", "vehic", "moto", "car", "gratis")):
        if any(k in blob for k in ("arma", "cuchillo", "pistola", "rifle", "gun", "weapon", "knife")):
            return ("ARMA OCULTA", (255, 68, 45), (255, 255, 255))
        if any(k in blob for k in ("dinero", "hora", "método", "metodo", "$", "millon", "money")):
            return ("MÉTODO $", (0, 210, 120), (12, 14, 18))
        return ("COCHE GRATIS", (255, 198, 0), (12, 14, 18))
    if any(k in blob for k in ("arma", "cuchillo", "pistola", "rifle", "gun", "weapon", "knife", "oro", "gold")):
        return ("ARMA OCULTA", (255, 68, 45), (255, 255, 255))
    if any(k in blob for k in ("dinero", "hora", "método", "metodo", "$", "millon", "money")):
        return ("MÉTODO $", (0, 210, 120), (12, 14, 18))
    return ("SECRETO GTA 6", (0, 212, 255), (12, 14, 18))


def _condense_caspahz_cover_title(title_text: str, max_chars: int = 26) -> str:
    """Condensa el título a 2-4 palabras de alto impacto visual sin hashtags ni emojis sueltos."""
    import re
    clean = re.sub(r"#\w+", "", title_text or "")
    clean = clean_text_preserve_emojis(clean)
    # Quitar signos/emojis no imprimibles en fuentes estándar para portada limpia
    clean = re.sub(r"[^\w\sáéíóúÁÉÍÓÚñÑüÜ$€!¡?¿\-]", " ", clean)
    clean = re.sub(r"\s+", " ", clean).strip().upper()
    for prefix in ("GTA 6 ", "GTA VI ", "CÓMO CONSEGUIR ", "COMO CONSEGUIR ", "DÓNDE ENCONTRAR ", "DONDE ENCONTRAR "):
        if clean.startswith(prefix) and len(clean) > len(prefix) + 4:
            clean = clean[len(prefix):].strip()
            break
    if len(clean) <= max_chars:
        return clean or "SECRETO EN LEONIDA"
    words = clean.split()
    out = []
    for w in words:
        cand = " ".join(out + [w])
        if len(cand) <= max_chars:
            out.append(w)
        else:
            break
    return " ".join(out) if out else clean[:max_chars].strip()


def _split_caspahz_two_lines(title_text: str, category_hint: str = "") -> tuple[str, str, tuple[int, int, int]]:
    """
    Genera exactamente 2 líneas cortas estilo Caspahz (Línea 1 blanca + Línea 2 color vibrante):
    Ej: ('COCHE', 'GRATIS', (255, 184, 0)), ('DINERO', '+$500K', (184, 255, 60)), ('ARMA', 'OCULTA', (255, 122, 0)).
    """
    import re
    blob = f"{title_text} {category_hint}".lower()
    # Extraer cantidad de dinero si existe ($500K, $40,000, etc.)
    money_m = re.search(r"\$\s*[\d,\.]+[kKmM]?", title_text or "")

    if any(k in blob for k in ("dinero", "hora", "método", "metodo", "$", "millon", "money", "duplicar")):
        line2 = money_m.group(0).replace(" ", "").upper() if money_m else "RÁPIDO"
        return ("DINERO", line2, (184, 255, 60))
    if re.search(r"\b(tanque|tank)\b", blob):
        return ("TANQUE", "GRATIS", (255, 184, 0))
    if re.search(r"\b(b[uú]nker|bunker)\b", blob):
        return ("BÚNKER", "OCULTO", (0, 229, 255))
    if re.search(r"\b(jet|caza|avi[oó]n|helic[oó]ptero|chopper)\b", blob):
        return ("JET", "GRATIS", (255, 184, 0))
    if any(k in blob for k in ("arma", "cuchillo", "pistola", "rifle", "gun", "weapon", "knife", "oro", "gold", "katana", "sniper")):
        line2 = "DE ORO" if ("oro" in blob or "gold" in blob) else "OCULTA"
        return ("ARMA", line2, (255, 122, 0))
    if re.search(r"\b(coche|coches|auto|autos|deportivo|deportivos|bugatti|divo|chiron|thrax|hellfire|emerus|cheetah|zorrusso|transgressor|tempesta|grotti|pegassi|charger|zentorno|adder|banshee|infernus|turismo|krieger|deveste|coquette|comet|dominator|gauntlet|vigero|buffalo|kuruma|insurgent|deluxo|ferrari|lambo|porsche|gtr|supercar|veh[ií]culo|veh[ií]culos|moto|motos|car|cars)\b", blob):
        # Intentar extraer marca/modelo concreto para máximo CTR (evitar "COCHE GRATIS" genérico)
        for model in (
            "BUGATTI", "DIVO", "CHIRON", "THRAX", "HELLFIRE", "EMERUS", "CHEETAH",
            "ZORRUSSO", "TRANSGRESSOR", "TEMPESTA", "GROTTI", "PEGASSI", "CHARGER",
            "ZENTORNO", "BANSHEE", "INFERNUS", "TURISMO", "KRIEGER", "DEVESTE",
            "COQUETTE", "COMET", "GAUNTLET", "VIGERO", "BUFFALO", "KURUMA",
            "INSURGENT", "DELUXO", "FERRARI", "LAMBO", "PORSCHE", "GTR", "ADDER",
        ):
            if model.lower() in blob:
                return (model, "GRATIS", (255, 184, 0))
        return ("SUPERCOCHE", "GRATIS", (255, 184, 0))
    return ("SECRETO", "GTA 6", (0, 229, 255))


def _generate_caspahz_cover_via_gemini(
    ref_frame_path: Path,
    output_cover_path: Path,
    line1: str,
    line2: str,
    accent_rgb: tuple[int, int, int],
    title_text: str,
    target_w: int,
    target_h: int,
) -> Optional[Path]:
    """
    Genera la portada cinematográfica 9:16 estilo Caspahz usando Gemini Image
    tomando como referencia el frame de recompensa del clip (coche/arma/dinero).
    """
    if not os.getenv("GEMINI_API_KEY", "").strip() or not ref_frame_path.exists():
        return None
    try:
        import io
        from google.genai import types
        from .translator import get_gemini_client

        accent_desc = "vibrant fiery gold-to-orange gradient"
        icon_desc = "flat bright gold car silhouette icon"
        if accent_rgb == (184, 255, 60):
            accent_desc = "vibrant neon lime-green gradient"
            icon_desc = "flat bright neon lime-green dollar/money icon"
        elif accent_rgb == (255, 122, 0):
            accent_desc = "vibrant fiery orange-to-gold gradient"
            icon_desc = "flat bright gold weapon/gun silhouette icon"
        elif accent_rgb == (0, 229, 255):
            accent_desc = "vibrant neon cyan gradient"
            icon_desc = "flat bright neon cyan pin/target icon"

        prompt = (
            f"Create an ultra-spectacular, viral 9:16 vertical YouTube Shorts cover in the exact high-CTR style of top GTA 6 creator Caspahz, "
            f"inspired by the vehicle/weapon/subject shown in this reference frame (for '{title_text}'): "
            "1. HERO SUBJECT (lower 62% of frame): Dramatic low-angle 3/4 FRONT shot of the exact same car/weapon/reward from the reference frame "
            "in a Vice City / Leonida setting at dramatic golden-hour / neon dusk, with glowing highlights, wet asphalt reflections, "
            "subtle golden rim-light outline around the subject, and subtle floating embers/sparks. Photorealistic GTA 6 RAGE 9 graphics look. "
            "2. TOP GRADIENT & ICON: Smooth dark cinematic gradient in the top 40%. At top center (y=6%), a clean " + icon_desc + ". "
            "3. MASSIVE EDGE-TO-EDGE TYPOGRAPHY (y=12% to 35%, filling ~88% of frame width, tight line spacing, bold geometric Montserrat Black font, soft drop shadow, NO ugly black outline): "
            f"Line 1 (pure bright white): {line1} | Line 2 ({accent_desc}): {line2}. "
            "4. ZERO watermarks, ZERO subtitles, ZERO extra text."
        )

        client = get_gemini_client()
        ref_part = types.Part.from_bytes(data=ref_frame_path.read_bytes(), mime_type="image/jpeg")
        cfg = types.GenerateContentConfig(
            response_modalities=["IMAGE"],
            image_config=types.ImageConfig(aspect_ratio="9:16"),
        )
        for img_model in ("gemini-3.1-flash-image-preview", "gemini-2.5-flash-image"):
            try:
                resp = client.models.generate_content(
                    model=img_model,
                    contents=[ref_part, prompt],
                    config=cfg,
                )
                for cand in (resp.candidates or []):
                    for part in (cand.content.parts or []):
                        inline = getattr(part, "inline_data", None)
                        if inline and getattr(inline, "data", None):
                            gen_img = Image.open(io.BytesIO(inline.data)).convert("RGB")
                            if gen_img.size != (target_w, target_h):
                                gen_img = gen_img.resize((target_w, target_h), Image.Resampling.LANCZOS)
                            gen_img.save(output_cover_path, "JPEG", quality=95)
                            print(f"[✓ Caspahz AI Cover] Portada generada con {img_model} ('{line1} / {line2}') -> {output_cover_path.name}")
                            return output_cover_path
            except Exception as me:
                print(f"[Caspahz AI Cover] {img_model} no disponible: {me}")
    except Exception as e:
        print(f"[Caspahz AI Cover] Fallback a Pillow: {e}")
    return None


def _cover_seed(title_text: str, line1: str, line2: str, attempt: int = 0) -> int:
    """Seed determinista por vídeo para Pollinations.

    Sin seed, Pollinations devuelve la misma imagen cacheada para el mismo
    prompt (la portada del coche amarillo deforme se repitió 4 veces el
    8-9 dic 2026). Derivarla de título + líneas hace que cada vídeo pida
    una imagen distinta, pero reproducible; `attempt` permite reintentar
    con otra imagen cuando la deduplicación detecta un fondo repetido.
    """
    material = f"{title_text}|{line1}|{line2}|{attempt}".encode("utf-8")
    return int(hashlib.sha256(material).hexdigest()[:8], 16) % 1_000_000_000


def _build_pollinations_prompt(
    title_text: str,
    line1: str,
    line2: str,
    category_hint: str = "",
    seed: int = 0,
) -> str:
    """Prompt del fondo IA, con variación determinista según la seed.

    Antes, los títulos sin categoría específica caían en un prompt por
    defecto literalmente idéntico, así que coches distintos compartían
    fondo. Ahora el prompt por defecto incluye el nombre del coche/tema
    (line1) y elige ángulo, color y escenario según la seed.
    """
    import re

    blob = f"{title_text} {category_hint} {line1} {line2}".lower()

    color_map = [
        (r"\b(azul celeste|celeste|cyan|cian)\b", "electric sky-blue"),
        (r"\b(azul|blue)\b", "vibrant cyan-blue"),
        (r"\b(verde|green)\b", "lime-green"),
        (r"\b(rojo|red)\b", "fiery crimson red"),
        (r"\b(negro|black|oscuro)\b", "stealth matte black"),
        (r"\b(amarillo|yellow|dorado|gold)\b", "metallic gold"),
        (r"\b(rosa|pink|morado|purple|lila)\b", "neon magenta-purple"),
        (r"\b(blanco|white)\b", "pearl white"),
    ]
    color_adj = ""
    for pat, desc in color_map:
        if re.search(pat, blob):
            color_adj = desc
            break
    if not color_adj:
        # Sin color en el título, la seed elige uno: dos vídeos distintos
        # ya no piden el mismo coche del mismo color.
        palette = [
            "electric sky-blue", "fiery crimson red", "lime-green",
            "neon magenta-purple", "pearl white", "stealth matte black",
            "metallic gold", "vibrant cyan-blue",
        ]
        color_adj = palette[seed % len(palette)]

    if re.search(r"\b(tanque|tank)\b", blob):
        subject = (
            "heavy armored military battle tank parked in front of a secret jungle military bunker entrance in Leonida "
            "at dramatic golden-orange dusk, volumetric dust and sparks, golden rim light"
        )
    elif re.search(r"\b(helic[oó]ptero|chopper|jet|caza|avi[oó]n)\b", blob):
        subject = (
            "stealth military attack helicopter hovering low over a glowing Miami Vice City helipad at dramatic sunset, "
            "neon skyline reflections, cinematic lens flare, golden rim lighting"
        )
    elif re.search(r"\b(b[uú]nker|bunker)\b", blob):
        subject = (
            "opened heavy rusted underground military bunker vault door revealing glowing tactical weapon crates and armored vehicle inside "
            "at twilight in Leonida, dramatic volumetric lighting, sparks"
        )
    elif re.search(r"\b(boomer|lanzagranadas|grenade|rifle|escopeta|shotgun|pistola|pistol|arma|weapon|cuchillo|knife|katana|sniper)\b", blob):
        subject = (
            "hyper-detailed custom tactical rifle and heavy grenade launcher resting on a glowing neon-lit stash table "
            "inside a gritty Vice City hideout, dramatic golden rim light, floating embers"
        )
    elif re.search(r"\b(polic[ií]a|police|cops|guarida|hideout|atraco|robo|heist|caja fuerte|safe|dinero|money|\$)\b", blob):
        subject = (
            f"{color_adj} getaway sports car parked outside a neon-lit Vice City warehouse hideout with glowing stacks of cash "
            "and dramatic red-and-blue police siren reflections on wet asphalt at night"
        )
    elif re.search(r"\b(charger|transgressor|muscle|cl[aá]sico|classic|mustang|dominator|gauntlet|vigero)\b", blob):
        subject = (
            f"dramatic low-angle 3/4 front hero shot of a {color_adj} classic American muscle car parked in front of an open secret garage "
            "in Miami Vice City at neon golden dusk, palm silhouettes, wet asphalt reflections, glowing headlights"
        )
    else:
        angles = [
            "dramatic low-angle 3/4 front hero shot",
            "dynamic rear 3/4 shot with glowing taillights",
            "side profile hero shot with motion-blurred background",
            "front head-on hero shot with flared headlights",
        ]
        scenes = [
            "a Miami Vice City palm boulevard at neon golden sunset",
            "a neon-lit Ocean Drive strip at blue-hour dusk",
            "a coastal Leonida highway overlook at fiery sunset",
            "a rain-slick downtown Vice City avenue at night",
        ]
        subject_name = (line1 or "exotic luxury supercar").strip().title()
        subject = (
            f"{angles[seed % len(angles)]} of a {color_adj} {subject_name} exotic luxury supercar parked in "
            f"{scenes[(seed // len(angles)) % len(scenes)]}, "
            "wet asphalt reflections, glowing headlights, golden rim lighting"
        )

    return (
        f"GTA 6 RAGE 9 photorealistic video game key cover art, {subject}, "
        "lower 60 percent hero composition with moody dark neon sky in upper 38 percent, "
        "ultra detailed, 8k, clean image, no text, no letters, no words, no watermark, no HUD, no map, vertical 9:16"
    )


# Umbral de deduplicación: con dHash de 64 bits, la misma imagen da
# distancia 0 y un casi-duplicado (misma escena, otro texto encima) queda
# en <= 6 bits distintos (~90 % de similitud). Escenas distintas suelen
# superar los 12 bits, así que 6 separa repetidas sin falsos positivos.
COVER_DEDUP_MAX_HAMMING = 6
COVER_HASHES_MAX = 50
COVER_DEDUP_ATTEMPTS = 3


def _dhash_image(img: Image.Image, hash_size: int = 8) -> int:
    """Hash perceptual dHash de 64 bits con PIL, sin dependencias nuevas."""
    gray = img.convert("L").resize(
        (hash_size + 1, hash_size), Image.Resampling.LANCZOS
    )
    pixels = list(gray.getdata())
    value = 0
    for row in range(hash_size):
        for col in range(hash_size):
            left = pixels[row * (hash_size + 1) + col]
            right = pixels[row * (hash_size + 1) + col + 1]
            value = (value << 1) | (1 if left > right else 0)
    return value


def _hamming_distance(a: int, b: int) -> int:
    return bin(a ^ b).count("1")


def _cover_hashes_path() -> Path:
    return DATA_DIR / "cover_hashes.json"


def _load_cover_hashes(path: Optional[Path] = None) -> list:
    """Lee el registro de hashes; si falta o está corrupto, lista vacía.

    El registro es una ayuda de deduplicación, nunca un requisito: un JSON
    dañado no debe tumbar el pipeline de publicación.
    """
    target = path or _cover_hashes_path()
    try:
        data = json.loads(target.read_text(encoding="utf-8"))
        hashes = data.get("hashes", []) if isinstance(data, dict) else data
        return [int(h) for h in hashes if isinstance(h, (int, str))]
    except Exception:
        return []


def _record_cover_hash(
    cover_hash: int,
    path: Optional[Path] = None,
    max_entries: int = COVER_HASHES_MAX,
) -> None:
    """Añade un hash al registro, conservando solo los últimos N."""
    target = path or _cover_hashes_path()
    try:
        hashes = _load_cover_hashes(target)
        hashes.append(int(cover_hash))
        hashes = hashes[-max_entries:]
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(
            json.dumps({"hashes": hashes}, indent=2), encoding="utf-8"
        )
    except Exception as e:
        print(f"[Caspahz Cover] No se pudo registrar el hash de portada: {e}")


def _is_duplicate_cover(
    cover_hash: int,
    recent_hashes: list,
    max_hamming: int = COVER_DEDUP_MAX_HAMMING,
) -> bool:
    return any(
        _hamming_distance(cover_hash, int(h)) <= max_hamming
        for h in recent_hashes
    )


def _fetch_pollinations_image(
    url: str, target_w: int, target_h: int
) -> Optional[Image.Image]:
    """Descarga y reencuadra el fondo de Pollinations. None si falla."""
    import io
    import requests

    r = requests.get(url, timeout=25)
    ctype = (r.headers.get("content-type") or "").lower()
    if r.status_code != 200 or not ctype.startswith("image/") or len(r.content) <= 15000:
        return None
    im = Image.open(io.BytesIO(r.content)).convert("RGB")
    iw, ih = im.size
    # Recortar banda inferior (8 %) donde Pollinations estampa su logo en tier gratuito
    crop_bot_h = max(100, int(ih * 0.92))
    im = im.crop((0, 0, iw, crop_bot_h))
    cw, ch = im.size
    target_ratio = target_w / target_h
    cur_ratio = cw / max(1, ch)
    if cur_ratio > target_ratio:
        new_w = int(ch * target_ratio)
        left = max(0, (cw - new_w) // 2)
        im = im.crop((left, 0, left + new_w, ch))
    elif cur_ratio < target_ratio:
        new_h = int(cw / target_ratio)
        top = max(0, (ch - new_h) // 2)
        im = im.crop((0, top, cw, top + new_h))
    return im.resize((target_w, target_h), Image.Resampling.LANCZOS)


def _generate_caspahz_bg_via_pollinations(
    title_text: str,
    line1: str,
    line2: str,
    target_w: int,
    target_h: int,
    category_hint: str = "",
) -> Optional[Image.Image]:
    """
    Genera fondo limpio 9:16 cinematográfico estilo GTA 6 RAGE 9 vía Pollinations.ai (gratis):
    - Adapta sujeto, color y ambientación exactamente al tema del vídeo (coche, arma, helicóptero, guarida/atraco).
    - Seed única por vídeo y prompt con variación: dos vídeos distintos no comparten fondo.
    - Deduplicación por dHash contra las últimas portadas: si el fondo se repite,
      reintenta con otra seed y, si sigue duplicado, devuelve None para caer
      al fotograma real del clip.
    - Valida Content-Type imagen y tamaño > 15 KB (descarta JSON 402 de límite de tasa sin errores).
    - Recorta el 8 % inferior para eliminar la marca de agua `pollinations.ai` y reencuadra a 9:16 exacto.
    """
    try:
        import urllib.parse

        recent_hashes = _load_cover_hashes()
        for attempt in range(COVER_DEDUP_ATTEMPTS):
            seed = _cover_seed(title_text, line1, line2, attempt=attempt)
            prompt = _build_pollinations_prompt(
                title_text, line1, line2,
                category_hint=category_hint, seed=seed,
            )
            url = (
                f"https://image.pollinations.ai/prompt/{urllib.parse.quote(prompt)}"
                f"?width=720&height=1280&nologo=true&enhance=true&seed={seed}"
            )
            im = _fetch_pollinations_image(url, target_w, target_h)
            if im is None:
                return None
            cover_hash = _dhash_image(im)
            if _is_duplicate_cover(cover_hash, recent_hashes):
                print(
                    f"[Caspahz Cover] Fondo IA duplicado (intento {attempt + 1}/"
                    f"{COVER_DEDUP_ATTEMPTS}), regenerando con otra seed."
                )
                continue
            _record_cover_hash(cover_hash)
            return im
        print("[Caspahz Cover] Fondo IA repetido tras los reintentos; se usará fotograma real.")
    except Exception as e:
        print(f"[Caspahz Cover] Pollinations fallback no disponible: {e}")
    return None


def render_caspahz_cover_image(
    video_path: Path,
    output_cover_path: Path,
    title_text: str,
    category_hint: str = "",
    clean_source_video: Optional[Path] = None,
    cover_line1_override: str = "",
    cover_line2_override: str = "",
    force_vertical: bool = True,
) -> Optional[Path]:
    """
    Genera una portada vertical 9:16 full-bleed estilo Caspahz para el grid 3:4 de TikTok y miniatura:
    - Muestrea `clean_source_video` (sin subtítulos quemados) a lo largo de todo el clip (6%-92%)
      y usa Gemini Vision para elegir el mejor frame de la RECOMPENSA (coche, arma, personaje) sin mapa.
    - Cuando `force_vertical=True` (default), garantiza SIEMPRE lienzo 9:16 (CANVAS_WIDTH x CANVAS_HEIGHT),
      evitando heredar dimensiones 16:9 de la fuente que provocaban bandas negras (letterboxing).
    - Protege contra escenas casi negras (luma < 40) seleccionando un frame luminoso alternativo.
    """
    import re
    target_w, target_h = CANVAS_WIDTH, CANVAS_HEIGHT
    total_dur = 25.0
    try:
        probe = subprocess.run(
            ["ffprobe", "-v", "quiet", "-select_streams", "v:0",
             "-show_entries", "stream=width,height", "-show_entries", "format=duration",
             "-of", "json", str(video_path)],
            capture_output=True, text=True, timeout=8
        )
        if probe.returncode == 0 and probe.stdout:
            pdata = json.loads(probe.stdout)
            v_st = (pdata.get("streams") or [{}])[0]
            vw = int(v_st.get("width", 0))
            vh = int(v_st.get("height", 0))
            if vw > 0 and vh > 0:
                if not force_vertical or vh > vw:
                    target_w, target_h = vw, vh
            dur_v = float((pdata.get("format") or {}).get("duration") or 0)
            if dur_v > 4.0:
                total_dur = dur_v
    except Exception:
        pass

    line1, line2, accent_rgb = _split_caspahz_two_lines(title_text, category_hint)
    # Priorizar el nombre exacto de la recompensa detectado por Gemini Vision (ej: THRAX / GRATIS, 67 TRANSGRESSOR / GRATIS)
    import re

    def _clip_word_cap(txt: str, cap: int = 18) -> str:
        t = re.sub(r"[^\wáéíóúüñÁÉÍÓÚÜÑ\$\+\-\.\s]", "", (txt or "")).strip().upper()
        if len(t) <= cap:
            return t
        cut = t[:cap].rsplit(" ", 1)[0].strip()
        return cut if len(cut) >= 4 else t[:cap].strip()

    ov1 = _clip_word_cap(cover_line1_override, 18)
    ov2 = _clip_word_cap(cover_line2_override, 18)
    title_blob_low = f"{title_text} {category_hint}".lower()
    stop_w = {"del", "las", "los", "con", "una", "uno", "para", "por", "sin", "gta", "free"}
    # Override atado al título: TODOS los tokens significativos de ambas líneas deben
    # aparecer en el título; si uno se desvía, manda el título (miniatura = promesa).
    ov_tokens = [w for w in f"{ov1} {ov2}".lower().split() if len(w) >= 3 and w not in stop_w]
    ov_matches_title = bool(ov_tokens) and all(tok in title_blob_low for tok in ov_tokens)
    if (
        ov1
        and ov1 not in ("COCHE", "AUTO", "VIDEO", "CLIP", "GUIA", "GUÍA")
        and ov_matches_title
    ):
        line1 = ov1
        if ov2:
            line2 = ov2

    enable_gemini_img = os.getenv("ENABLE_GEMINI_IMAGE_COVER", "false").lower() in ("true", "1", "yes")
    enable_pollinations = os.getenv("ENABLE_POLLINATIONS_COVER", "true").lower() in ("true", "1", "yes")

    # 1. Intentar primero generación cinematográfica vía Gemini Image solo si está habilitada (requiere facturación)
    if enable_gemini_img:
        sample_video = clean_source_video if (clean_source_video and Path(clean_source_video).exists()) else video_path
        sample_times = [round(total_dur * r, 1) for r in (0.06, 0.18, 0.34, 0.50, 0.66, 0.80, 0.92)]
        tmp_cands: list[Path] = []
        for idx, ts in enumerate(sample_times):
            cand = output_cover_path.with_suffix(f".gemref_{idx}.jpg")
            if extract_keyframe(sample_video, cand, timestamp_sec=ts) and cand.exists():
                tmp_cands.append(cand)
        from .visual_guards import is_map_or_menu_frame
        ref_pool = [c for c in tmp_cands if not is_map_or_menu_frame(c)] or tmp_cands
        if ref_pool:
            ai_cover = _generate_caspahz_cover_via_gemini(
                ref_frame_path=ref_pool[0],
                output_cover_path=output_cover_path,
                line1=line1,
                line2=line2,
                accent_rgb=accent_rgb,
                title_text=title_text,
                target_w=target_w,
                target_h=target_h,
            )
            if ai_cover and ai_cover.exists():
                for c in tmp_cands:
                    c.unlink(missing_ok=True)
                return ai_cover
        for c in tmp_cands:
            c.unlink(missing_ok=True)

    # 2. Prioridad Principal Gratuita: Póster IA cinematográfico temático 9:16 vía Pollinations (sin mapa ni caras cortadas)
    ai_bg_used = False
    img: Optional[Image.Image] = None
    if enable_pollinations:
        img = _generate_caspahz_bg_via_pollinations(
            title_text, line1, line2, target_w, target_h, category_hint=category_hint
        )
        if img is not None:
            ai_bg_used = True
            print(f"[✓ Caspahz Cover] Fondo IA cinematográfico 9:16 generado ('{line1} / {line2}').")

    # 3. Fallback visual desde fotograma 3D del clip (estrictamente filtrado contra mapas/menús/espaldas)
    if img is None:
        sample_video = clean_source_video if (clean_source_video and Path(clean_source_video).exists()) else video_path
        sample_times = [round(total_dur * r, 1) for r in (0.06, 0.18, 0.34, 0.50, 0.66, 0.80, 0.92)]
        candidates: list[Path] = []
        for idx, ts in enumerate(sample_times):
            cand = output_cover_path.with_suffix(f".caspahz_{idx}.jpg")
            if extract_keyframe(sample_video, cand, timestamp_sec=ts) and cand.exists():
                candidates.append(cand)

        from .visual_guards import is_map_or_menu_frame
        non_map_candidates = [c for c in candidates if not is_map_or_menu_frame(c)]
        pool_for_selection = non_map_candidates if non_map_candidates else []

        best_frame: Optional[Path] = None
        if pool_for_selection and os.getenv("GEMINI_API_KEY", "").strip():
            try:
                from google.genai import types
                from .translator import get_gemini_client, generate_content_with_retry, clean_srt_response
                parts = [types.Part.from_bytes(data=c.read_bytes(), mime_type="image/jpeg") for c in pool_for_selection]
                parts.append(
                    f"Te paso {len(pool_for_selection)} fotogramas de un clip de GTA 6 sobre '{title_text}'. "
                    "Elige el índice (0 a N-1) que muestre MEJOR la recompensa principal (el COCHE, arma, dinero o acción espectacular en primer plano 3D). "
                    "RECHAZA OBLIGATORIAMENTE cualquier MAPA 2D/3D (agua azul/turquesa, vista aérea de calles, barra 'MAP / BRIEF / PROGRESS / JASON & LUCIA'), "
                    "menú de pausa, pantalla oscura vacía, espaldas/caderas de personaje tapando la cámara o transiciones borrosas. "
                    'Responde SOLO JSON: {"best_idx": 0}'
                )
                resp = generate_content_with_retry(client=get_gemini_client(), contents=parts)
                data = json.loads(clean_srt_response(resp.text or "{}"))
                b_idx = int(data.get("best_idx", 0))
                if 0 <= b_idx < len(pool_for_selection):
                    best_frame = pool_for_selection[b_idx]
            except Exception as e:
                print(f"[Caspahz Cover] Fallback selector visual: {e}")

        if best_frame is not None and pool_for_selection:
            try:
                from PIL import ImageStat
                chosen_luma = float(ImageStat.Stat(Image.open(best_frame).convert("L")).mean[0])
                if chosen_luma < 40.0:
                    brightest_cand = None
                    brightest_score = -1.0
                    for cand in pool_for_selection:
                        try:
                            c_im = Image.open(cand).convert("RGB").resize((270, 480), Image.Resampling.LANCZOS)
                            st = ImageStat.Stat(c_im)
                            cl = sum(st.mean) / 3.0
                            sc = cl * 1.4 + sum(st.stddev) * 1.2
                            if cl > chosen_luma + 12.0 and sc > brightest_score:
                                brightest_score = sc
                                brightest_cand = cand
                        except Exception:
                            continue
                    if brightest_cand is not None:
                        best_frame = brightest_cand
            except Exception:
                pass

        if best_frame is None and pool_for_selection:
            from PIL import ImageStat
            best_energy = -1.0
            for cand in pool_for_selection:
                try:
                    c_img = Image.open(cand).convert("RGB").resize((270, 480), Image.Resampling.LANCZOS)
                    stat = ImageStat.Stat(c_img)
                    luma = sum(stat.mean) / 3.0
                    dark_pen = -160.0 if luma < 42.0 else 0.0
                    energy = sum(stat.stddev) * 1.8 + luma * 0.9 + dark_pen
                    if energy > best_energy:
                        best_energy = energy
                        best_frame = cand
                except Exception:
                    pass

        if best_frame and best_frame.exists():
            img = Image.open(best_frame).convert("RGB")
        else:
            img = Image.new("RGB", (target_w, target_h), (18, 22, 34))

        for cand in candidates:
            try:
                cand.unlink(missing_ok=True)
            except Exception:
                pass

    # Full-bleed center crop: asegurar relleno 9:16 limpio sin bandas laterales ni negras (omitir recorte extra en póster IA 9:16)
    if not ai_bg_used:
        iw, ih = img.size
        target_ratio = target_w / target_h
        if iw > ih:
            crop_w = int(ih * target_ratio)
            left = max(0, (iw - crop_w) // 2)
            img = img.crop((left, 0, left + crop_w, ih))
        elif ih > iw:
            crop_h = int(ih * 0.65)
            crop_w = int(crop_h * target_ratio)
            if crop_w <= iw and crop_w > 100:
                left = (iw - crop_w) // 2
                top = (ih - crop_h) // 2
                img = img.crop((left, top, left + crop_w, top + crop_h))

    if img.size != (target_w, target_h):
        img = img.resize((target_w, target_h), Image.Resampling.LANCZOS)

    # Auto-exposición + acabado cinematográfico pro (levanta escenas oscuras para que la portada brille en el feed)
    from PIL import ImageStat, ImageFilter
    cover_luma = float(ImageStat.Stat(img.convert("L")).mean[0])
    if cover_luma < 90.0:
        img = ImageEnhance.Brightness(img).enhance(1.34)
        img = ImageEnhance.Contrast(img).enhance(1.20)
        img = ImageEnhance.Color(img).enhance(1.28)
        img = ImageEnhance.Sharpness(img).enhance(1.30)
    else:
        img = ImageEnhance.Color(img).enhance(1.24)
        img = ImageEnhance.Contrast(img).enhance(1.18)
        img = ImageEnhance.Brightness(img).enhance(1.08)
        img = ImageEnhance.Sharpness(img).enhance(1.25)
    img = img.convert("RGBA")

    # Degradado cinematográfico superior + viñeta inferior sutil para dar profundidad de póster
    overlay = Image.new("RGBA", (target_w, target_h), (0, 0, 0, 0))
    draw_ov = ImageDraw.Draw(overlay)
    top_grad_h = int(target_h * 0.44)
    for y in range(top_grad_h):
        alpha = int(215 * ((1.0 - (y / top_grad_h)) ** 1.35))
        draw_ov.line([(0, y), (target_w, y)], fill=(6, 8, 14, alpha))
    bot_grad_h = int(target_h * 0.22)
    for i in range(bot_grad_h):
        y = target_h - 1 - i
        alpha = int(150 * ((1.0 - (i / bot_grad_h)) ** 1.5))
        draw_ov.line([(0, y), (target_w, y)], fill=(6, 8, 14, alpha))
    img = Image.alpha_composite(img, overlay)

    scale = target_w / 1080.0
    # Halo ambiental suave detrás del titular con el color de acento
    glow_layer = Image.new("RGBA", (target_w, target_h), (0, 0, 0, 0))
    draw_glow = ImageDraw.Draw(glow_layer)
    gx0, gy0 = int(target_w * 0.10), int(target_h * 0.14)
    gx1, gy1 = int(target_w * 0.90), int(target_h * 0.34)
    draw_glow.ellipse([gx0, gy0, gx1, gy1], fill=accent_rgb + (72,))
    glow_layer = glow_layer.filter(ImageFilter.GaussianBlur(radius=int(95 * scale)))
    img = Image.alpha_composite(img, glow_layer)

    draw = ImageDraw.Draw(img)

    def _fit_font(text: str, base_px: int):
        size = int(base_px * scale)
        max_text_w = int(target_w * 0.84)
        while size > int(68 * scale):
            f = get_best_font(size)
            bb = draw.textbbox((0, 0), text, font=f)
            if (bb[2] - bb[0]) <= max_text_w:
                return f
            size -= int(8 * scale)
        return get_best_font(max(48, size))

    # Micro-badge superior estilo guía pro dentro de la Safe Zone 3:4 (y=13.5% @ 1920h = 259px)
    badge_txt = "GUÍA GTA 6"
    badge_font = get_best_font(max(24, int(36 * scale)))
    b_bb = draw.textbbox((0, 0), badge_txt, font=badge_font)
    bw, bh = b_bb[2] - b_bb[0], b_bb[3] - b_bb[1]
    pad_x, pad_y = int(28 * scale), int(12 * scale)
    bx0 = (target_w - (bw + pad_x * 2)) // 2
    by0 = int(target_h * 0.138)
    bx1 = bx0 + bw + pad_x * 2
    by1 = by0 + bh + pad_y * 2
    draw.rounded_rectangle(
        [bx0, by0, bx1, by1],
        radius=int(24 * scale),
        fill=(12, 14, 22, 215),
        outline=accent_rgb + (235,),
        width=max(2, int(4 * scale)),
    )
    draw.text((bx0 + pad_x - b_bb[0], by0 + pad_y - b_bb[1]), badge_txt, font=badge_font, fill=accent_rgb + (255,))

    font1 = _fit_font(line1, 145)
    font2 = _fit_font(line2, 158)

    # y=18.2% (349px @ 1920h) debajo del micro-badge y 100% dentro del recorte 3:4 de TikTok
    y_cur = by1 + int(22 * scale)
    shadow_off = max(5, int(10 * scale))
    stroke_w = max(3, int(6 * scale))

    # Glow neón sutil en la línea 2 (color acento)
    txt_glow = Image.new("RGBA", (target_w, target_h), (0, 0, 0, 0))
    draw_tg = ImageDraw.Draw(txt_glow)
    positions = []
    for idx_l, (txt, fnt, col) in enumerate((
        (line1, font1, (255, 255, 255, 255)),
        (line2, font2, accent_rgb + (255,)),
    )):
        bb = draw.textbbox((0, 0), txt, font=fnt)
        tw, th = bb[2] - bb[0], bb[3] - bb[1]
        tx = (target_w - tw) // 2 - bb[0]
        ty = y_cur - bb[1]
        positions.append((idx_l, txt, fnt, col, tx, ty))
        if idx_l == 1:
            draw_tg.text((tx, ty), txt, font=fnt, fill=accent_rgb + (155,))
        y_cur += th + int(22 * scale)

    txt_glow = txt_glow.filter(ImageFilter.GaussianBlur(radius=int(22 * scale)))
    img = Image.alpha_composite(img, txt_glow)
    draw = ImageDraw.Draw(img)

    for idx_l, txt, fnt, col, tx, ty in positions:
        draw.text((tx + shadow_off, ty + shadow_off), txt, font=fnt, fill=(0, 0, 0, 220))
        draw.text(
            (tx, ty),
            txt,
            font=fnt,
            fill=col,
            stroke_width=stroke_w,
            stroke_fill=(8, 10, 16, 245),
        )

    # Marca de agua oficial del canal (VI EXTRA) vía render_brand_watermark_pill() en esquina inferior derecha dentro del crop 3:4
    if os.getenv("ENABLE_BRAND_WATERMARK", "true").lower() in ("true", "1", "yes"):
        wm_tmp = output_cover_path.with_suffix(".wm_cover.png")
        try:
            from .video_editor import render_brand_watermark_pill
            brand_handle = os.getenv("BRAND_WATERMARK_TEXT", "@GTAVIHubExtra")
            if render_brand_watermark_pill(wm_tmp, brand_text=brand_handle, scale_factor=scale) and wm_tmp.exists():
                wm_img = Image.open(wm_tmp).convert("RGBA")
                wx = max(0, target_w - wm_img.width - int(36 * scale))
                # y=85.5% - h queda justo encima del borde inferior del recorte 3:4 (y=1680 @ 1920h) y libre del contador ▷ a la izquierda
                wy = max(0, int(target_h * 0.855) - wm_img.height)
                img.alpha_composite(wm_img, dest=(wx, wy))
        except Exception as wm_err:
            print(f"[Caspahz Cover] Aviso marca de agua en portada: {wm_err}")
        finally:
            wm_tmp.unlink(missing_ok=True)

    final_rgb = img.convert("RGB")
    for q in (90, 82, 74):
        final_rgb.save(output_cover_path, "JPEG", quality=q)
        if output_cover_path.stat().st_size <= 1_800_000:
            break
    print(f"[✓ Caspahz Cover] Portada 9:16 Pro generada ('{line1} / {line2}', luma={cover_luma:.0f}, {output_cover_path.stat().st_size // 1024} KB) -> {output_cover_path.name}")
    return output_cover_path
