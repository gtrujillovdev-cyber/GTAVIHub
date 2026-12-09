#!/usr/bin/env python3
"""
Detector de clips publicados más de una vez (SOLO LECTURA).

Recorre los registros locales de publicaciones y lista, por plataforma
(YouTube, TikTok, Instagram, X), los clips que se han publicado más de una vez,
con la fecha de cada publicación.

Fuentes que lee (nunca escribe ni modifica nada):
  * data/processed.json          -> historial principal (pipeline + Co-Pilot),
                                    URLs por plataforma en `multiplatform`.
  * data/performance_records.json -> telemetría (youtube_url / tiktok_url / x_url).
  * data/upload_cooldown.json     -> últimas 20 subidas reales a YouTube (append-only).
  * data/tiktok_cooldown.json     -> últimas 20 subidas reales a TikTok (append-only).

Un mismo "clip" se identifica uniendo publicaciones que comparten id de origen,
URL de origen o título normalizado (original o publicado). Dentro de cada
plataforma, las publicaciones con la misma URL final cuentan una sola vez.

Limitación conocida: processed.json y performance_records.json hacen *upsert*
por id de origen, así que si el mismo id se republicó, la entrada antigua se
sobrescribe. Las repeticiones con el mismo id solo quedan visibles en los
ficheros *_cooldown.json (últimas 20 subidas) o si el clip entró con otro id.

Uso:
  python3 scripts/find_repeated_clips.py
  python3 scripts/find_repeated_clips.py --data-dir /ruta/a/data --json
  python3 scripts/find_repeated_clips.py --platform tiktok
"""
from __future__ import annotations

import argparse
import json
import re
import sys
import unicodedata
from dataclasses import dataclass, field, asdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional

DEFAULT_DATA_DIR = Path(__file__).resolve().parent.parent / "data"
PLATFORMS = ("youtube", "tiktok", "instagram", "x")
PUBLISHED_STATUSES = {"completed", "published_via_copilot"}
# Ventana para considerar que una entrada sin URL (cooldown) es la misma subida
# que otra con URL registrada en otro fichero.
SAME_UPLOAD_WINDOW_MIN = 30.0


@dataclass
class Publication:
    platform: str
    date: Optional[datetime]
    source: str  # fichero del que sale
    source_id: Optional[str] = None
    source_url: Optional[str] = None
    original_title: Optional[str] = None
    published_title: Optional[str] = None
    published_url: Optional[str] = None
    also_seen_in: List[str] = field(default_factory=list)


# ---------------------------------------------------------------------------
# Utilidades
# ---------------------------------------------------------------------------

def _load_json(path: Path) -> Any:
    if not path.exists():
        return None
    try:
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception as e:  # fichero corrupto o a medio escribir
        print(f"[aviso] No se pudo leer {path}: {e}", file=sys.stderr)
        return None


def _parse_date(value: Any) -> Optional[datetime]:
    if not value:
        return None
    try:
        dt = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except Exception:
        return None
    # Normalizamos a naive local para poder comparar fechas mezcladas.
    if dt.tzinfo is not None:
        dt = dt.astimezone().replace(tzinfo=None)
    return dt


def _norm_title(title: Optional[str]) -> str:
    if not title:
        return ""
    t = unicodedata.normalize("NFKD", str(title))
    t = "".join(c for c in t if not unicodedata.combining(c)).lower()
    t = re.sub(r"#\w+", " ", t)
    t = re.sub(r"[^a-z0-9 ]+", " ", t)
    return re.sub(r"\s+", " ", t).strip()


def _is_url(v: Any) -> bool:
    return isinstance(v, str) and v.startswith("http")


def _url_key(url: Optional[str]) -> str:
    """Clave canónica de una URL publicada (id de YouTube/TikTok si se puede)."""
    if not url:
        return ""
    u = url.strip()
    for marker in ("youtu.be/", "/shorts/"):
        if marker in u:
            return "yt:" + u.split(marker, 1)[1].split("?", 1)[0].split("&", 1)[0].strip("/")
    if "youtube.com" in u and "v=" in u:
        return "yt:" + u.split("v=", 1)[1].split("&", 1)[0]
    if "/video/" in u:
        return "tt:" + u.split("/video/", 1)[1].split("?", 1)[0].split("/", 1)[0]
    return u.split("?", 1)[0].rstrip("/").lower()


def _yt_url_from_id(vid: Optional[str]) -> Optional[str]:
    if not vid:
        return None
    vid = str(vid)
    return vid if vid.startswith("http") else f"https://youtu.be/{vid}"


# ---------------------------------------------------------------------------
# Lectores (solo lectura)
# ---------------------------------------------------------------------------

def read_processed(data_dir: Path) -> List[Publication]:
    data = _load_json(data_dir / "processed.json")
    if not isinstance(data, list):
        return []
    pubs: List[Publication] = []
    for e in data:
        if not isinstance(e, dict) or e.get("status") not in PUBLISHED_STATUSES:
            continue
        date = _parse_date(e.get("approved_at") or e.get("date"))
        common = dict(
            date=date,
            source="processed.json",
            source_id=e.get("id"),
            source_url=e.get("url"),
            original_title=e.get("title"),
            published_title=e.get("youtube_title"),
        )
        urls: Dict[str, str] = {}
        multi = e.get("multiplatform")
        if isinstance(multi, dict):
            for plat, url in multi.items():
                if plat in PLATFORMS and _is_url(url):
                    urls[plat] = url
        yt = e.get("youtube_uploaded_url") or _yt_url_from_id(e.get("uploaded_youtube_id"))
        if _is_url(yt) and "youtube" not in urls:
            urls["youtube"] = yt
        for plat, url in urls.items():
            pubs.append(Publication(platform=plat, published_url=url, **common))
    return pubs


def read_performance(data_dir: Path) -> List[Publication]:
    data = _load_json(data_dir / "performance_records.json")
    if not isinstance(data, list):
        return []
    pubs: List[Publication] = []
    for r in data:
        if not isinstance(r, dict):
            continue
        common = dict(
            date=_parse_date(r.get("published_at")),
            source="performance_records.json",
            source_id=r.get("video_id"),
            original_title=r.get("original_title"),
            published_title=r.get("title"),
        )
        yt = r.get("youtube_url") or _yt_url_from_id(r.get("youtube_video_id"))
        if _is_url(yt):
            pubs.append(Publication(platform="youtube", published_url=yt, **common))
        if _is_url(r.get("tiktok_url")):
            pubs.append(Publication(platform="tiktok", published_url=r["tiktok_url"], **common))
        if _is_url(r.get("x_url")):
            pubs.append(Publication(platform="x", published_url=r["x_url"], **common))
        if _is_url(r.get("instagram_url")):
            pubs.append(Publication(platform="instagram", published_url=r["instagram_url"], **common))
    return pubs


def read_cooldowns(data_dir: Path) -> List[Publication]:
    pubs: List[Publication] = []
    yt = _load_json(data_dir / "upload_cooldown.json")
    if isinstance(yt, list):
        for r in yt:
            if isinstance(r, dict):
                pubs.append(Publication(
                    platform="youtube",
                    date=_parse_date(r.get("uploaded_at")),
                    source="upload_cooldown.json",
                    published_title=r.get("title"),
                    published_url=_yt_url_from_id(r.get("video_id")),
                ))
    tt = _load_json(data_dir / "tiktok_cooldown.json")
    if isinstance(tt, list):
        for r in tt:
            if isinstance(r, dict):
                pubs.append(Publication(
                    platform="tiktok",
                    date=_parse_date(r.get("uploaded_at")),
                    source="tiktok_cooldown.json",
                    published_title=r.get("title"),
                ))
    return pubs


# ---------------------------------------------------------------------------
# Deduplicación de la misma subida vista en varios ficheros
# ---------------------------------------------------------------------------

def _titles_match(a: Publication, b: Publication) -> bool:
    ta = {_norm_title(a.published_title), _norm_title(a.original_title)} - {""}
    tb = {_norm_title(b.published_title), _norm_title(b.original_title)} - {""}
    if ta & tb:
        return True
    # tiktok_cooldown guarda el título truncado a 80 caracteres
    for x in ta:
        for y in tb:
            if len(x) >= 20 and len(y) >= 20 and (x.startswith(y) or y.startswith(x)):
                return True
    return False


def _minutes_apart(a: Publication, b: Publication) -> Optional[float]:
    if not a.date or not b.date:
        return None
    return abs((a.date - b.date).total_seconds()) / 60.0


def merge_same_uploads(pubs: List[Publication]) -> List[Publication]:
    """Fusiona registros que describen la MISMA subida física en una plataforma."""
    merged: List[Publication] = []
    for p in sorted(pubs, key=lambda x: (x.source != "processed.json", x.date or datetime.min)):
        match: Optional[Publication] = None
        for m in merged:
            if m.platform != p.platform:
                continue
            ka, kb = _url_key(m.published_url), _url_key(p.published_url)
            if ka and kb:
                if ka == kb:
                    match = m
                    break
                continue  # dos URLs distintas = dos subidas distintas
            gap = _minutes_apart(m, p)
            same_source = bool(m.source_id and p.source_id and m.source_id == p.source_id)
            if gap is not None and gap <= SAME_UPLOAD_WINDOW_MIN and (same_source or _titles_match(m, p)):
                match = m
                break
        if match is None:
            merged.append(p)
            continue
        # Completar huecos con la info del registro duplicado
        for attr in ("source_id", "source_url", "original_title", "published_title", "published_url"):
            if not getattr(match, attr) and getattr(p, attr):
                setattr(match, attr, getattr(p, attr))
        if match.date is None and p.date is not None:
            match.date = p.date
        if p.source != match.source and p.source not in match.also_seen_in:
            match.also_seen_in.append(p.source)
    return merged


# ---------------------------------------------------------------------------
# Agrupación por clip (union-find sobre identificadores compartidos)
# ---------------------------------------------------------------------------

def _clip_keys(p: Publication) -> Iterable[str]:
    if p.source_id:
        yield "id:" + str(p.source_id)
    if p.source_url:
        yield "src:" + _url_key(p.source_url)
    for t in (p.original_title, p.published_title):
        n = _norm_title(t)
        if len(n) >= 12:  # evita unir por títulos genéricos muy cortos
            yield "t:" + n


def group_by_clip(pubs: List[Publication]) -> List[List[Publication]]:
    parent = list(range(len(pubs)))

    def find(i: int) -> int:
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    first_owner: Dict[str, int] = {}
    for i, p in enumerate(pubs):
        for k in _clip_keys(p):
            if k in first_owner:
                parent[find(i)] = find(first_owner[k])
            else:
                first_owner[k] = i
    groups: Dict[int, List[Publication]] = {}
    for i, p in enumerate(pubs):
        groups.setdefault(find(i), []).append(p)
    return list(groups.values())


def find_repeats(data_dir: Path, platforms: Iterable[str] = PLATFORMS) -> Dict[str, List[Dict[str, Any]]]:
    platforms = set(platforms)
    pubs = read_processed(data_dir) + read_performance(data_dir) + read_cooldowns(data_dir)
    pubs = [p for p in pubs if p.platform in platforms]
    pubs = merge_same_uploads(pubs)

    report: Dict[str, List[Dict[str, Any]]] = {}
    for group in group_by_clip(pubs):
        by_plat: Dict[str, List[Publication]] = {}
        for p in group:
            by_plat.setdefault(p.platform, []).append(p)
        for plat, items in by_plat.items():
            if len(items) < 2:
                continue
            items.sort(key=lambda x: x.date or datetime.min)
            label = next(
                (t for p in items for t in (p.original_title, p.published_title) if t),
                next((p.source_id for p in items if p.source_id), "(sin título)"),
            )
            report.setdefault(plat, []).append({
                "clip": label,
                "source_id": next((p.source_id for p in items if p.source_id), None),
                "times": len(items),
                "publications": [
                    {
                        "date": p.date.isoformat(sep=" ", timespec="minutes") if p.date else None,
                        "published_title": p.published_title,
                        "published_url": p.published_url,
                        "source_id": p.source_id,
                        "seen_in": [p.source] + p.also_seen_in,
                    }
                    for p in items
                ],
            })
    for plat in report:
        report[plat].sort(key=lambda c: (-c["times"], c["clip"]))
    return report


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

PLATFORM_LABEL = {"youtube": "YouTube", "tiktok": "TikTok", "instagram": "Instagram", "x": "X"}


def print_report(report: Dict[str, List[Dict[str, Any]]], data_dir: Path) -> None:
    print(f"Clips repetidos (datos en {data_dir})\n")
    sources = ["processed.json", "performance_records.json", "upload_cooldown.json", "tiktok_cooldown.json"]
    missing = [s for s in sources if not (data_dir / s).exists()]
    if missing:
        print(f"[aviso] Ficheros no encontrados: {', '.join(missing)}\n")
    if not report:
        print("No se ha encontrado ningún clip publicado más de una vez en la misma plataforma.")
        return
    for plat in PLATFORMS:
        clips = report.get(plat)
        if not clips:
            continue
        print(f"== {PLATFORM_LABEL[plat]}: {len(clips)} clip(s) repetido(s) ==")
        for c in clips:
            sid = f" [origen {c['source_id']}]" if c.get("source_id") else ""
            print(f"- {c['clip']}{sid} — {c['times']} publicaciones")
            for p in c["publications"]:
                when = p["date"] or "fecha desconocida"
                url = p["published_url"] or "(sin URL registrada)"
                title = f" «{p['published_title']}»" if p.get("published_title") else ""
                print(f"    {when}  {url}{title}  ({', '.join(p['seen_in'])})")
        print()


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(description="Lista clips publicados más de una vez por plataforma (solo lectura).")
    ap.add_argument("--data-dir", type=Path, default=DEFAULT_DATA_DIR, help="Carpeta data/ a analizar")
    ap.add_argument("--platform", choices=PLATFORMS, action="append", help="Limitar a una plataforma (repetible)")
    ap.add_argument("--json", action="store_true", help="Salida JSON en lugar de texto")
    args = ap.parse_args(argv)

    report = find_repeats(args.data_dir, args.platform or PLATFORMS)
    if args.json:
        print(json.dumps(report, indent=2, ensure_ascii=False))
    else:
        print_report(report, args.data_dir)
    return 0


if __name__ == "__main__":
    sys.exit(main())
