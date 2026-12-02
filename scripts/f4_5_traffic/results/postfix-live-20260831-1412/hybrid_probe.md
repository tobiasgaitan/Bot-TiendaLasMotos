# Sonda híbrida MATRIZ — postfix-live-20260831-1412

- **Ejecutado:** 2026-08-31T19:39:24.645875+00:00
- **dry_run:** False
- **preclean:** True
- **Veredicto global:** VERDE
- **Flags pre/post:** hybrid=true qwen=false (OK)

## Resumen por sesión

| Sesión | Escenario | Profiling | Frontera | Cierre | CoreFail | AuxFail | NoneType | SummaryTimeout | Errores | Veredicto |
|---|---|---|---|---|---|---|---|---|---|---|
| 1 | matriz_empleado_alto | 6 | 1 | 2 | 0 | 4 | 0 | 0 | 0 | VERDE |
| 2 | matriz_independiente_reportado | 6 | 1 | 2 | 0 | 3 | 0 | 0 | 0 | VERDE |

### Sesión 1 — matriz_empleado_alto
- Teléfono: `57377009901`
- captured_progression: `[0, 2, 3, 4, 5, 6]`
- score_resultado: `685`
- HYBRID BACKSTOP: 0 | QWEN ROUTE: 0 | DUAL FAILOVER: 0 | route_fallback: 0
- core_failovers: 0 | aux_failovers: 4
- Errores NoneType.strip: 0 | summary timeout: 0
- **Advertencias:**
  - failover a Gemini en llamadas auxiliares: 4
- **Histograma (38 eventos):**
  | provider | reason | captured | siguiente | fase | timestamp |
  |---|---|---|---|---|---|
  | deepseek | tarea_faq_contexto | 0 | None | None | 2026-08-31T19:13:43.121577Z |
  | gemini | default_conservador | 0 | None | PHASE_1_PROFILING | 2026-08-31T19:13:52.633482Z |
  | gemini | default_conservador | 0 | None | PHASE_1_PROFILING | 2026-08-31T19:14:13.586361Z |
  | gemini | default_conservador | 0 | None | None | 2026-08-31T19:14:22.532269Z |
  | deepseek | tarea_faq_contexto | 0 | None | None | 2026-08-31T19:14:31.138746Z |
  | deepseek | tarea_faq_contexto | 0 | None | None | 2026-08-31T19:14:43.847982Z |
  | deepseek | tarea_faq_contexto | 0 | None | None | 2026-08-31T19:15:13.531372Z |
  | deepseek | tarea_faq_contexto | 0 | None | None | 2026-08-31T19:15:34.219105Z |
  | deepseek | tarea_faq_contexto | 0 | None | None | 2026-08-31T19:15:56.441671Z |
  | gemini | simulacion_ciega_paso2 | 0 | None | PHASE_2_HABEAS_DATA | 2026-08-31T19:16:05.942921Z |
  | deepseek | tarea_faq_contexto | 0 | None | None | 2026-08-31T19:16:44.369803Z |
  | deepseek | tarea_faq_contexto | 0 | None | None | 2026-08-31T19:17:04.883147Z |
  | deepseek | tarea_faq_contexto | 0 | None | None | 2026-08-31T19:17:26.981660Z |
  | gemini | simulacion_ciega_paso2 | 0 | None | PHASE_2_HABEAS_DATA | 2026-08-31T19:17:45.575469Z |
  | deepseek | tarea_faq_contexto | 0 | None | None | 2026-08-31T19:18:12.248406Z |
  | gemini | simulacion_ciega_paso2 | 0 | None | PHASE_2_HABEAS_DATA | 2026-08-31T19:18:24.506676Z |
  | deepseek | tarea_faq_contexto | 0 | None | None | 2026-08-31T19:18:51.014335Z |
  | deepseek | tarea_faq_contexto | 0 | None | None | 2026-08-31T19:19:11.634514Z |
  | deepseek | turno_1_profiling | 0 | Ocupación | PHASE_3_CREDIT_PROFILING | 2026-08-31T19:19:23.394222Z |
  | deepseek | tarea_faq_contexto | 0 | None | None | 2026-08-31T19:20:06.480262Z |
  | deepseek | turno_3_profiling | 2 | Ingresos | PHASE_3_CREDIT_PROFILING | 2026-08-31T19:20:14.936918Z |
  | deepseek | tarea_faq_contexto | 0 | None | None | 2026-08-31T19:20:43.943947Z |
  | deepseek | turno_4_profiling | 3 | Reportes Datacrédito | PHASE_3_CREDIT_PROFILING | 2026-08-31T19:20:53.246949Z |
  | deepseek | tarea_faq_contexto | 0 | None | None | 2026-08-31T19:21:21.448103Z |
  | deepseek | turno_5_profiling | 4 | Gastos mensuales | PHASE_3_CREDIT_PROFILING | 2026-08-31T19:21:31.505451Z |
  | deepseek | tarea_faq_contexto | 0 | None | None | 2026-08-31T19:22:04.930413Z |
  | deepseek | turno_6_profiling | 5 | Gas natural (Brilla) | PHASE_3_CREDIT_PROFILING | 2026-08-31T19:22:18.269426Z |
  | deepseek | tarea_faq_contexto | 0 | None | None | 2026-08-31T19:22:45.615291Z |
  | deepseek | turno_7_profiling | 6 | Vivienda | PHASE_3_CREDIT_PROFILING | 2026-08-31T19:22:54.634172Z |
  | deepseek | tarea_faq_contexto | 0 | None | None | 2026-08-31T19:23:24.407994Z |
  | gemini | frontera_turno_7_matriz | 7 | Plan celular | PHASE_3_CREDIT_PROFILING | 2026-08-31T19:23:32.241019Z |
  | deepseek | tarea_faq_contexto | 0 | None | None | 2026-08-31T19:24:06.129594Z |
  | gemini | cierre_fase_completo | 8 | COMPLETO | PHASE_3_CREDIT_PROFILING | 2026-08-31T19:24:22.889759Z |
  | deepseek | tarea_faq_contexto | 0 | None | None | 2026-08-31T19:24:29.165512Z |
  | deepseek | tarea_faq_contexto | 0 | None | None | 2026-08-31T19:24:57.092493Z |
  | gemini | cierre_fase_completo | 8 | COMPLETO | PHASE_3_CREDIT_PROFILING | 2026-08-31T19:25:11.212496Z |
  | deepseek | tarea_faq_contexto | 0 | None | None | 2026-08-31T19:25:15.609293Z |
  | deepseek | tarea_faq_contexto | 0 | None | None | 2026-08-31T19:25:36.428879Z |

### Sesión 2 — matriz_independiente_reportado
- Teléfono: `57377009902`
- captured_progression: `[0, 2, 3, 4, 5, 5]`
- score_resultado: `255`
- HYBRID BACKSTOP: 0 | QWEN ROUTE: 0 | DUAL FAILOVER: 0 | route_fallback: 0
- core_failovers: 0 | aux_failovers: 3
- Errores NoneType.strip: 0 | summary timeout: 0
- **Advertencias:**
  - failover a Gemini en llamadas auxiliares: 3
- **Histograma (35 eventos):**
  | provider | reason | captured | siguiente | fase | timestamp |
  |---|---|---|---|---|---|
  | deepseek | tarea_faq_contexto | 0 | None | None | 2026-08-31T19:26:35.799500Z |
  | gemini | default_conservador | 0 | None | PHASE_1_PROFILING | 2026-08-31T19:26:43.545022Z |
  | gemini | default_conservador | 0 | None | None | 2026-08-31T19:26:45.930008Z |
  | deepseek | tarea_faq_contexto | 0 | None | None | 2026-08-31T19:26:54.036049Z |
  | deepseek | tarea_faq_contexto | 0 | None | None | 2026-08-31T19:27:02.903817Z |
  | deepseek | tarea_faq_contexto | 0 | None | None | 2026-08-31T19:28:49.204947Z |
  | gemini | simulacion_ciega_paso2 | 0 | None | PHASE_2_HABEAS_DATA | 2026-08-31T19:28:59.854379Z |
  | deepseek | tarea_faq_contexto | 0 | None | None | 2026-08-31T19:29:23.608312Z |
  | gemini | simulacion_ciega_paso2 | 0 | None | PHASE_2_HABEAS_DATA | 2026-08-31T19:29:34.347014Z |
  | deepseek | tarea_faq_contexto | 0 | None | None | 2026-08-31T19:30:02.889859Z |
  | gemini | simulacion_ciega_paso2 | 0 | None | PHASE_2_HABEAS_DATA | 2026-08-31T19:30:13.445807Z |
  | deepseek | tarea_faq_contexto | 0 | None | None | 2026-08-31T19:30:39.816253Z |
  | deepseek | turno_1_profiling | 0 | Ocupación | PHASE_3_CREDIT_PROFILING | 2026-08-31T19:30:49.007125Z |
  | deepseek | tarea_faq_contexto | 0 | None | None | 2026-08-31T19:31:22.232943Z |
  | deepseek | turno_3_profiling | 2 | Ingresos | PHASE_3_CREDIT_PROFILING | 2026-08-31T19:31:28.696276Z |
  | deepseek | tarea_faq_contexto | 0 | None | None | 2026-08-31T19:31:53.535483Z |
  | deepseek | turno_4_profiling | 3 | Reportes Datacrédito | PHASE_3_CREDIT_PROFILING | 2026-08-31T19:32:01.009917Z |
  | deepseek | tarea_faq_contexto | 0 | None | None | 2026-08-31T19:32:25.736368Z |
  | deepseek | turno_5_profiling | 4 | Gastos mensuales | PHASE_3_CREDIT_PROFILING | 2026-08-31T19:32:32.358538Z |
  | deepseek | tarea_faq_contexto | 0 | None | None | 2026-08-31T19:32:58.233378Z |
  | deepseek | turno_6_profiling | 5 | Gas natural (Brilla) | PHASE_3_CREDIT_PROFILING | 2026-08-31T19:33:08.568175Z |
  | deepseek | tarea_faq_contexto | 0 | None | None | 2026-08-31T19:33:33.149685Z |
  | deepseek | tarea_faq_contexto | 0 | None | None | 2026-08-31T19:33:53.562022Z |
  | deepseek | tarea_faq_contexto | 0 | None | None | 2026-08-31T19:34:15.921904Z |
  | deepseek | turno_6_profiling | 5 | Gas natural (Brilla) | PHASE_3_CREDIT_PROFILING | 2026-08-31T19:34:34.399867Z |
  | deepseek | tarea_faq_contexto | 0 | None | None | 2026-08-31T19:34:59.246684Z |
  | gemini | frontera_turno_7_matriz | 7 | Plan celular | PHASE_3_CREDIT_PROFILING | 2026-08-31T19:35:10.435307Z |
  | deepseek | tarea_faq_contexto | 0 | None | None | 2026-08-31T19:35:34.893120Z |
  | gemini | cierre_fase_completo | 8 | COMPLETO | PHASE_3_CREDIT_PROFILING | 2026-08-31T19:35:47.117444Z |
  | deepseek | tarea_faq_contexto | 0 | None | None | 2026-08-31T19:35:52.693117Z |
  | deepseek | tarea_faq_contexto | 0 | None | None | 2026-08-31T19:36:20.883523Z |
  | deepseek | tarea_faq_contexto | 0 | None | None | 2026-08-31T19:36:41.347743Z |
  | deepseek | tarea_faq_contexto | 0 | None | None | 2026-08-31T19:37:03.928769Z |
  | gemini | cierre_fase_completo | 8 | COMPLETO | PHASE_3_CREDIT_PROFILING | 2026-08-31T19:37:22.795243Z |
  | deepseek | tarea_faq_contexto | 0 | None | None | 2026-08-31T19:37:25.700218Z |
