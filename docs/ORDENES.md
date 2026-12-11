# ORDENES — GTA6Channel

## Pendientes dudosos de refactorización (11 dic 2026, no borrar sin OK)
- `src/guide_story_compiler.py` (1.463 líneas) + tests de guías: formato viejo guías-YouTube frente al pivote Clipero/TikTok-first, pero `src/pipeline.py` aún lo invoca si `not CLIPPER_MODE` y `GUIDE_MULTI_BEAT_ENABLED` (default true). Borrar exige decidir el apagado del modo guía y verificar config de producción MBP1 (no tocada en esta sesión).
- `assets/products/*` (3 imágenes, ~1,3 MB) y `assets/watermark_variants/*` (6 PNG): 0 referencias en código; posibles assets manuales/de diseño.
- `assets/*.plist`: symlinks de retrocompatibilidad a `deploy/launchd/`; `install_daemons.sh` usa `deploy/`, 0 refs a la ruta `assets/`, pero el patrón de symlinks es intencional en el repo.
- `data/deprecated/simulation*.json`, `views_forecast_simulation.json`: 0 refs en código, pero cuarentena documentada de datos simulados (AGENTS.md §177, PLAN_CLIPERO). Borrar exige actualizar esa documentación.
- Scripts con 0 referencias internas (`build_x_long_guide`, `preflight_launch`, `set_videos_private`, `setup_*_branding/session`, `x_daily_scout`, etc.): son entrypoints manuales/cron, no muertos demostrables.
- Revisión cruzada Claude/Gemini CLI pendiente: en el m4 `claude -p` = "Not logged in" y `gemini -p` (GOOGLE_GENAI_USE_GCA=true) pide OAuth; repetir tras login.
