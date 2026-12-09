# Plan Alfa Clipero: respuesta de arranque (9 dic 2026)

Respuesta al prompt `docs/PROMPT_SESION_ALFA.md`, en el formato que pide.

## Decisiones tomadas (9 dic 2026, con tu aprobación)

1. **Streamers:** empezamos con streamers medianos que juegan GTA VI (djmariio, elmariana, imantado, paache_, roier, folagorlives) porque hay menos competencia de cliperos. Los grandes (illojuan, rubius, auronplay, juansguarnizo, thegrefg, vegetta777) quedan en `config/streamers.json` pero desactivados. Fuente: el ranking de TwitchMetrics de canales en español, que muestra a esos 12 con Grand Theft Auto VI como juego (consultado el 9 dic). Ninguno tiene permiso público confirmado todavía (`permission: unknown`), así que cada clip pasa por tu aprobación en Telegram.
2. **Campañas pagadas:** las de Content Rewards y Whop que se encuentran son de streamers anglosajones (Kai Cenat, Lacy, Dasgasd3m, Dylan Page, Boeshi…) y no hay ninguna en español. No encajan con un canal hispano, así que quedan para la Fase 5. Ojo: según esas guías, Rockstar retira cinemáticas sueltas, el final, montajes de historia, filtraciones y exploits; el valor del clip tiene que estar en la reacción del streamer.
3. **Red principal:** solo TikTok, sin la voz de Gabriel (elegido el 9 dic tras ver las normas de cada red). YouTube Shorts e Instagram no reciben clips; X queda para publicación manual. Se reabre si se añade opinión propia.
4. **Twitch API:** la ingesta funciona sin credenciales con yt-dlp, pero así no se sabe de qué juego es cada clip y solo pasan los que dicen GTA 6 en el título. En la prueba real del 9 dic, de los 6 clips más vistos solo 1 era de GTA 6 y otro era de Wii Party. **Recomendado:** crear credenciales en dev.twitch.tv (5 minutos) y poner `TWITCH_CLIENT_ID` y `TWITCH_CLIENT_SECRET` en el `.env`; con ellas se filtra por el juego GTA VI y entran todos los clips válidos.
5. **Token de YouTube:** `token_extra.json` ya tiene el scope de Analytics; no hay que regenerarlo.
6. **Capturas de TikTok y YouTube Studio:** opcionales. Si no llegan, la Fase 0 se queda con los datos de YouTube Analytics.

## 1. Preguntas imprescindibles (respondidas arriba)

1. **Streamers:** ¿tienes ya alguno en mente que permita clips o con el que tengas contacto? Si no, los saco del benchmark de la Fase 1.
2. **Red principal:** ¿TikTok o YouTube Shorts? Mi recomendación por defecto es **TikTok como principal y YouTube como espejo**, porque el feed de Shorts de @GTAVIHubExtra cayó de 7.788 a 80 vistas tras las guías dobladas. Lo confirmo con los datos de la Fase 0.
3. **Twitch API:** para la ingesta necesito un `TWITCH_CLIENT_ID` y un `TWITCH_CLIENT_SECRET` (se crean gratis en dev.twitch.tv/console, tarda unos 3 minutos). Van al `.env` del Mac, nunca al repo.
4. **TikTok Studio:** 4 capturas de la cuenta Extra (Resumen 28 días, Fuentes de tráfico, y los 2 vídeos con más vistas).
5. **YouTube Studio:** una captura de Monetización y otra de Avisos/Estado de la cuenta, por si hay algún aviso de contenido reutilizado.

## 2. Plan de Fase 0 y Fase 1

### Fase 0: verdad y limpieza (día 1)

| Paso | Cómo | Estado |
|---|---|---|
| Métricas reales de YouTube a CSV | `python3 scripts/export_youtube_metrics.py --account extra --days 60` en el Mac. Genera `data/real_metrics/yt_videos.csv`, `yt_daily.csv` y `yt_traffic_sources.csv` (la fuente `SHORTS` es el feed) | Script hecho; falta ejecutarlo en el Mac |
| Si falta el scope de Analytics | `python3 scripts/auth_youtube.py` (ya pide `yt-analytics.readonly`) | Solo si el script lo pide |
| TikTok Studio | Tus capturas, que paso a `data/real_metrics/tiktok_studio.csv` | Pendiente de capturas |
| Datos inventados fuera | Simulaciones movidas a `data/deprecated/`; el fallback de `traffic_sentinel` con `demand_score` escritos a mano queda desactivado y el radar dice `data_source` | Hecho |
| Avisos de monetización o contenido reutilizado | Captura de YouTube Studio | Pendiente de captura |

### Fase 1: benchmark (días 1 y 2)

Búsquedas exactas (TikTok y YouTube, filtro de las últimas 2 semanas):

- `clips gta 6 streamer`, `gta 6 rubius clip`, `gta 6 westcol`, `gta 6 ibai momentos`, `illojuan gta 6`, `gta 6 auronplay`, `gta 6 spreen`, `gta 6 momentos graciosos stream`
- Inglés: `gta 6 kai cenat clip`, `gta 6 xqc clip`, `gta 6 stream highlights`
- Campañas pagadas: buscar `GTA` y `Grand Theft Auto` en Whop Content Rewards y en otras plataformas de campañas de clipping, y revisar los paneles de Twitch y las bios de cada streamer de la lista por "clips permitidos" o "clippers".
- Twitch: `GET https://api.twitch.tv/helix/games?name=Grand Theft Auto VI` para el `game_id`, luego `GET /helix/streams?game_id=…&language=es&first=100` para ver qué streamers hispanos lo juegan ahora mismo, y `GET /helix/clips?game_id=…&started_at=<hace 48 h>` para los clips más vistos.

Para cada canal: streamers que clipea, frecuencia, duración, layout, estilo de subtítulos, plantilla de título, gancho, vistas medias y si tiene acuerdo con el streamer. Resultado en `data/benchmark/canales.csv` y `data/benchmark/streamers.csv`; los streamers con permiso pasan a `config/streamers.json` (`permission: explicit | paid_campaign`).

## 3. Módulos de `src/`

| Módulo | Decisión | Motivo |
|---|---|---|
| `downloader.py` | Reaprovechar | yt-dlp ya descarga Twitch y Kick; hay que quitar la lógica de capítulos de guías |
| `video_editor.py` | Reaprovechar y adaptar | Render, karaoke y marca de agua sirven; falta el layout facecam arriba / gameplay abajo |
| `copilot.py`, `telegram_bot.py` | Reaprovechar | El flujo de aprobación con un toque es justo lo que pide el plan |
| `uploader.py`, `social_publisher.py` | Reaprovechar | API oficial de YouTube y flujo actual de TikTok |
| `performance_tracker.py`, `youtube_analytics.py` | Reaprovechar | Tracking a 6/24/48 h; añadir streamer y tipo de momento como etiquetas |
| `translator.py` (transcripción) | Reaprovechar en parte | La transcripción sí; traducción, comentario editorial y `sanitize_banned_words` aplicado a la voz no |
| `quality_gate.py`, `compliance_auditor.py`, `audio_shield.py` | Reaprovechar y revisar | Revisar reglas pensadas para guías |
| `dubber.py` | Desactivar | Nada de TTS (ya bloqueado en modo Clipero) |
| `guide_story_compiler.py`, `visual_guards.py`, `ocr_extractor.py` | Desactivar | Compilador de guías y guardas de mapa |
| `thumbnail_generator.py` (portadas IA), `viral_thumbnail_style.py` | Desactivar | Portadas IA fuera; miniatura de un fotograma real |
| `traffic_sentinel.py`, `viral_discovery.py`, `ai_selector.py` (nicho guías), `channels.py` (scraping de YouTubers) | Desactivar | Buscaban guías de YouTubers, no directos |
| `x_scout.py`, `learning_engine.py` (playbook) | Congelar | Revisar cuando haya datos reales |
| `twitch_ingest.py` | Creado | Clips top por `game_id` y streamer, últimas 24–48 h |
| `moment_detector.py` | Crear | Picos de audio y risas + transcripción con palabras gatillo + vistas del clip; 5–10 candidatos por directo |
| `facecam_layout.py` | Crear | Detectar la caja de la facecam y montar el 9:16 |
| `clipper_policy.py` | Creado hoy | Solo fuentes de streamers y crédito obligatorio |

## 4. Los 3 cambios de hoy (hechos en la rama `claude/project-thread-ccwl58`, sin desplegar)

1. **Modo Clipero (`CLIPPER_MODE`, activo por defecto).** El pipeline rechaza cualquier fuente que no sea Twitch, Kick o un streamer de `config/streamers.json`, y se apagan el doblaje TTS, el compilador de guías, el comentario editorial inventado y las portadas IA. También pasa a 1080×1920 y pone a 0 la auto-publicación del Co-Pilot (antes publicaba sola a los 60 s si no vetabas).
   *Riesgo:* al desplegarlo **se deja de publicar** hasta que exista la ingesta de Twitch (Fase 3). Es intencionado: lo que publica hoy es lo que penaliza el canal.
2. **Datos inventados fuera.** Simulaciones a `data/deprecated/` y el fallback curado de `traffic_sentinel` desactivado.
   *Riesgo:* bajo. Si la red falla, el radar sale vacío en vez de con cifras falsas.
3. **Export de métricas reales** (`scripts/export_youtube_metrics.py`).
   *Riesgo:* bajo, solo lectura. Puede pedir reautorizar el token si falta el scope.

Tests: 238 en total; los 13 que fallan son los mismos que fallan en `main` en un entorno sin `h264_videotoolbox` ni `GEMINI_API_KEY`. Los 4 tests del flujo antiguo de doblaje ahora fuerzan el modo legacy.

## Cumplimiento y riesgo de baneo por red (investigado el 9 dic 2026)

**Conclusión:** un clip de streamer con subtítulos, recorte y crédito **no basta como contenido original en ninguna red**. Hace falta una aportación propia real (opinión, contexto o montaje con intención). El permiso o el crédito del streamer no lo convierten en original.

| Red | Norma vigente | Qué penaliza | Qué haremos |
|---|---|---|---|
| **YouTube Shorts** | Desde el 1 oct 2026 el feed de Shorts prioriza el contenido original y reduce el alcance de canales que "principalmente agregan o resuben" vídeos de otros. Pide "tu propia voz, narrativa o punto de vista" y avisa de que "ediciones técnicas menores o basadas en plantillas" no bastan ([vid2shorts](https://vid2shorts.com/blog/youtube-shorts-original-content-update-2026)). La política de contenido reutilizado del Programa de Partners sigue igual desde julio de 2025: clips y reacciones solo son monetizables con "comentario original significativo" ([SEJ](https://www.searchenginejournal.com/youtube-clarifies-monetization-update-targeting-spam-not-reaction-channels/550123/)) | Canal de clips con subtítulos y recorte; narración que solo describe | Solo se publica en YouTube un clip con opinión propia (nota de voz de 10–20 s o tarjeta de contexto con opinión). Sin eso, no va a YouTube |
| **TikTok** (principal) | Lo "no original o reutilizado sin nada nuevo" queda fuera del Para Ti y de Creator Rewards; reincidir puede restringir la cuenta, y usar otra cuenta para esquivarlo cuenta como evasión ([justclip](https://justclip.ai/blog/tiktok-unoriginal-content-policy)) | Marcas de agua ajenas, clips mínimamente editados y mezclas sin aporte | Edición creativa propia: gancho en el clímax, tarjeta de contexto, zoom en la reacción, subtítulos y opinión. Sin logos ni marcas de agua de otros. Etiqueta de contenido de marca en clips de campañas pagadas |
| **Instagram** | Las cuentas que publican sobre todo contenido ajeno dejan de recomendarse a quien no las sigue; dar crédito, recortar o poner marca de agua no cuenta como original ([PetaPixel](https://petapixel.com/2026/04/30/new-instagram-policies-target-reposted-content/)) | Cuentas agregadoras | Se queda apagado (ya estaba suspendido por `instagrapi`) |
| **X** | Publicación manual | DMCA si el titular reclama | Versión 16:9 nativa con crédito y enlace al clip original; mejor citar el post del propio streamer cuando exista |
| **Rockstar / Take-Two** | Retira filtraciones, el final, cinemáticas sueltas, montajes de historia, programas de la TV del juego y exploits; solo tolera el uso no comercial ([voidmob](https://voidmob.com/blog/gta-6-clipping)) | Spoilers y clips centrados en la historia | Solo momentos de reacción del streamer, nunca cinemáticas ni misiones de historia |
| **Música con licencia** | Las radios del juego pueden activar Content ID ([Mubert](https://mubert.com/blog/gta-6-dmca-radio-streaming-content-id)) | Reclamaciones o bloqueos | Descartar clips con la radio del coche sonando (revisión en el Co-Pilot) |

**Contenido a medida por algoritmo:**
- **TikTok:** 15–35 s, gancho en el segundo 0, 9:16 con facecam arriba, subtítulos grandes, título corto "streamer + situación", 3–4 hashtags, sin enlaces. Hasta 2–3 al día.
- **YouTube Shorts:** solo clips con opinión propia; título descriptivo para búsqueda ("Rubius y la policía en GTA 6"), porque el 16,6 % de las vistas reales viene del buscador. Máximo 1–2 al día.
- **X:** 16:9 nativo de 20–60 s con contexto en el texto del post, publicado a mano.
- **Instagram:** no se publica.

## Fase 0: primeros datos reales (YouTube @gtavihubextra, 60 días, export del 9 dic)

- 41 vídeos; 9.759 vistas; +1 suscriptor neto.
- Fuentes: feed de Shorts 7.891 vistas (80,9 %), búsqueda de YouTube 1.619 (16,6 %).
- Los 5 con más vistas: Willyrex agarre (2.254), DaniRep primera vez (1.466), arma legendaria oculta (1.361), comparativa PS5 vs PRO (1.324), gameplay PS5 Pro 4K (1.228). Los últimos vídeos tienen entre 0 y 3 vistas.
- Lectura: los dos mejores son momentos de creadores reaccionando, no guías. Apoya la hipótesis del pivote, aunque con muy pocos datos.

## Hipótesis del experimento (plantilla)

| Hipótesis | Experimento | Métrica | Umbral | Revisión |
|---|---|---|---|---|
| Clips de streamers con audio original rinden más que guías dobladas | 2–3 clips/día durante 14 días en la red principal | Mediana de vistas por clip | > 1.000 el día 14 y al menos 1 clip > 10k | 16 y 23 dic 2026 |
| El gancho en el segundo 0 mejora la retención | Comparar clips que empiezan en el clímax con los que tienen 2–3 s de contexto | % viewed vs swiped | > 60 % | 16 dic 2026 |
