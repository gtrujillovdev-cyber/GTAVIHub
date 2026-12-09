#!/usr/bin/env python3
"""Fase 0 Alfa Clipero: exporta métricas REALES de YouTube a CSV (sin simulaciones).

Genera en data/real_metrics/:
  - yt_videos.csv          una fila por vídeo subido (Data API v3 + Analytics API v2)
  - yt_daily.csv           vistas/minutos/subs por día del canal
  - yt_traffic_sources.csv vistas por fuente de tráfico (p. ej. SHORTS = feed)

Uso (en el Mac, con token_extra.json que tenga scope yt-analytics.readonly):
  python3 scripts/export_youtube_metrics.py --account extra --days 60
"""
from __future__ import annotations

import argparse
import csv
import json
import sys
from datetime import date, timedelta
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
OUT_DIR = BASE_DIR / "data" / "real_metrics"
ANALYTICS_SCOPE = "https://www.googleapis.com/auth/yt-analytics.readonly"


def _credentials(account: str):
    from google.oauth2.credentials import Credentials
    from google.auth.transport.requests import Request

    token_path = BASE_DIR / ("token_extra.json" if account == "extra" else "token.json")
    if not token_path.exists():
        sys.exit(f"No existe {token_path.name}")
    scopes = json.loads(token_path.read_text(encoding="utf-8")).get("scopes") or []
    if ANALYTICS_SCOPE not in scopes:
        sys.exit(f"Falta scope yt-analytics.readonly en {token_path.name}: re-autoriza con scripts/auth_youtube.py")
    creds = Credentials.from_authorized_user_file(str(token_path), scopes)
    if creds.expired and creds.refresh_token:
        creds.refresh(Request())
    return creds


def _write_csv(path: Path, header: list, rows: list) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(header)
        w.writerows(rows)
    print(f"[✓] {path.relative_to(BASE_DIR)} ({len(rows)} filas)")


def _report(yta, start: str, end: str, metrics: str, dimensions: str, **extra):
    resp = yta.reports().query(
        ids="channel==MINE", startDate=start, endDate=end,
        metrics=metrics, dimensions=dimensions, **extra,
    ).execute()
    header = [h["name"] for h in resp.get("columnHeaders", [])]
    return header, resp.get("rows", []) or []


def list_uploads(yt) -> list:
    ch = yt.channels().list(part="contentDetails", mine=True).execute()
    uploads = ch["items"][0]["contentDetails"]["relatedPlaylists"]["uploads"]
    ids, token = [], None
    while True:
        r = yt.playlistItems().list(part="contentDetails", playlistId=uploads, maxResults=50, pageToken=token).execute()
        ids += [i["contentDetails"]["videoId"] for i in r.get("items", [])]
        token = r.get("nextPageToken")
        if not token:
            return ids


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--account", default="extra", choices=["extra", "main"])
    ap.add_argument("--days", type=int, default=60)
    args = ap.parse_args()

    from googleapiclient.discovery import build

    creds = _credentials(args.account)
    yt = build("youtube", "v3", credentials=creds)
    yta = build("youtubeAnalytics", "v2", credentials=creds)
    end = date.today()
    start = (end - timedelta(days=args.days)).isoformat()
    end = end.isoformat()

    # Vídeos: metadatos (Data API) + métricas (Analytics API)
    ids = list_uploads(yt)
    meta = {}
    for i in range(0, len(ids), 50):
        r = yt.videos().list(part="snippet,contentDetails,statistics", id=",".join(ids[i:i + 50])).execute()
        for v in r.get("items", []):
            meta[v["id"]] = v
    an_metrics = "views,estimatedMinutesWatched,averageViewDuration,averageViewPercentage,likes,comments,shares,subscribersGained"
    an = {}
    for i in range(0, len(ids), 50):
        header, rows = _report(yta, start, end, an_metrics, "video", filters=f"video=={','.join(ids[i:i + 50])}")
        for row in rows:
            m = dict(zip(header, row))
            an[m["video"]] = m
    cols = an_metrics.split(",")
    rows = []
    for vid in ids:
        v = meta.get(vid, {})
        sn, st = v.get("snippet", {}), v.get("statistics", {})
        rows.append([
            vid, sn.get("publishedAt", ""), sn.get("title", ""), v.get("contentDetails", {}).get("duration", ""),
            st.get("viewCount", ""), *[an.get(vid, {}).get(c, "") for c in cols],
        ])
    _write_csv(OUT_DIR / "yt_videos.csv", ["video_id", "published_at", "title", "duration", "lifetime_views", *cols], rows)

    header, rows = _report(yta, start, end, "views,estimatedMinutesWatched,subscribersGained,subscribersLost", "day", sort="day")
    _write_csv(OUT_DIR / "yt_daily.csv", header, rows)

    header, rows = _report(yta, start, end, "views,estimatedMinutesWatched", "insightTrafficSourceType", sort="-views")
    _write_csv(OUT_DIR / "yt_traffic_sources.csv", header, rows)


if __name__ == "__main__":
    main()
