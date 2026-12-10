#!/usr/bin/env python3
"""
scripts/x_tech_scout.py — Scout tech de Likes de X (@GaBtc1888).

Escanea tus 'Me gusta' de X buscando tecnología, stacks y herramientas
(MCP, agentes, LLMs, frameworks, cloud, gamedev...) y guarda el patrón
en 'data/x_tech_taste_profile.json' como fuente de ideas para futuros
proyectos. No toca el perfil de GTA6 ni la cola de clips.

Uso manual (no programado por defecto):
    .venv/bin/python3 scripts/x_tech_scout.py
"""

import sys
from pathlib import Path
from datetime import datetime

# Añadir raíz al PYTHONPATH
BASE_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE_DIR))
from src.log_redaction import install_log_redaction  # noqa: E402

from src.x_scout import scan_x_tech_likes
from src.telegram_bot import send_telegram_alert


def run_tech_scout():
    now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    print(f"[{now_str}] Iniciando X Tech Scout de Likes...")

    try:
        liked_tech = scan_x_tech_likes(max_scrolls=8)
        topics = ""
        try:
            from src.x_scout import load_x_tech_taste_profile
            prof = load_x_tech_taste_profile()
            topics = ", ".join(prof.get("preferred_topics", []))
        except Exception:
            pass

        msg = (
            "🐦 *X TECH SCOUT*\n"
            "━━━━━━━━━━━━━━━━━━━━━━\n"
            f"❤️ *Likes tech encontrados:* `{len(liked_tech)}`\n"
            f"🎯 *Temas del perfil tech:* `{topics or 'sin datos'}`\n"
            "\n_Perfil guardado en data/x_tech_taste_profile.json._"
        )
        print(f"[X Tech Scout] Resultado: {len(liked_tech)} likes tech, temas: {topics or '-'}")
        send_telegram_alert(msg)

    except Exception as e:
        err_msg = f"⚠️ [X Tech Scout] Error en la ejecución: {e}"
        print(err_msg)
        try:
            send_telegram_alert(err_msg)
        except Exception:
            pass


if __name__ == "__main__":
    install_log_redaction()
    run_tech_scout()
