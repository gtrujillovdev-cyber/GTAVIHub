# PROJECT_STATE — GTA6Channel / GTAVIHub (pipeline de clips)
Última actualización: 2026-12-11 (Muse, refactorización segura)

## Producción (contenido)
- Repo: gtrujillovdev-cyber/GTAVIHub, rama main
- Pipeline: clipper de streamers GTA VI (Twitch) para TikTok y YouTube Shorts
- Métricas reales (dic 2026): YouTube @GTAVIHubExtra ~8.600 vistas, 1 suscriptor;
  TikTok Extra techo ~224 vistas; Instagram suspendido; X manual.
- Regla: solo clips de streamers, nada de resubir guías editadas de otros
  creadores. Solo datos reales, nada de simulaciones.

## En curso
- 2026-12-10: fusionada en main la rama claude/project-thread-ccwl58 (Alfa Clipero Fase 0, merge b932993). Pendiente: crear venv de tests y pasar la suite.
- (cada agente lo actualiza al empezar y al terminar su sesión)

## Pendientes
- Cadencia de publicación estable y medir retención/vistas 2-4 semanas
- Monetización solo cuando las métricas lo permitan

## No tocar / nunca commitear
- data/ de runtime, cookies de YouTube, .env, tokens, secretos.

## Reglas anti-pisado
- Un agente = una rama. Nunca directo a main. Leer este archivo antes
  de empezar y actualizarlo al terminar.

- 2026-12-11: refactorización segura en m4 (restos de afiliados del prune 5e84e94 fuera; dudosos en docs/ORDENES.md; sesión en docs/SESIONES.md). MBP1 no tocado.
