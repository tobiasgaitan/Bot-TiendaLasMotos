# BOT-RELEASE-COHERENCIA-JUAN-PABLO-001 — Anexo de cierre y observación beta

**Fecha:** 2027-01-02
**Alcance:** release beta de `BOT-BUILD-COHERENCIA-JUAN-PABLO-001` (commit `70b1c48ad68fbb7003f7f71066c093876cdc65ca`) y observación posterior.
**Estado:** release beta cerrado técnicamente; anexo documental (sin cambios de código). `main` y producción NO tocados; F5.5 pendiente de orden explícita separada.

## 1. Ventana de desalineación 00591-62z (01:30:05Z–01:39:35Z)

- La revisión `bot-tiendalasmotos-beta-00591-62z` cargó configuración a las `2027-01-02T01:30:05.103894Z`; el sync de Firestore ocurrió a las `2027-01-02T01:30:11.713Z`. Esa revisión mantuvo en caché el prompt anterior hasta ser reemplazada por `bot-tiendalasmotos-beta-00592-4dv`, que cargó configuración a las `2027-01-02T01:39:35.873238Z` (posterior al sync) y quedó al 100%.
- **Logs reales revisados** de `00591-62z` en la ventana (Cloud Logging, Cloud Run request + app logs): 161 entradas totales; **33 solicitudes HTTP, todas GET**:
  - `/health`: 29 (200), de las cuales 28 son `GoogleStackdriverMonitoring-UptimeChecks` y 1 `curl/8.7.1` de verificación.
  - `/`: 2 (200) y `/favicon.ico`: 2 (404), 4 solicitudes de navegador Chrome.
  - **0 POST, 0 webhooks, 0 mensajes de negocio, 0 logs de router/prospecto/prompt.** Escaneo de palabras clave de negocio en logs = 0.
- **Conclusión:** no entró tráfico de usuarios/WhatsApp en la ventana; no hubo respuestas incorrectas a clientes. El desalineamiento solo afectó health checks y GET de página/favicon. Resumen sanitizado: `docs/releases/BOT-RELEASE-COHERENCIA-JUAN-PABLO-001/logs_00591_window_summary.json`.

## 2. Excepción `git push --no-verify`

- El hook pre-push ejecuta la suite local y falló únicamente por el fallo esperado de paridad (Firestore aún sin sincronizar: 2014 passed, 1 failed esperado, `test_fix_e_firestore_parity_guard`).
- Se ejecutó `git push --no-verify origin beta` para publicar `70b1c48` y disparar `deploy-beta.yml`, con autorización explícita de Tobias para el push del commit `70b1c48` a beta. El QA remoto del workflow pasó (`qa / qa-gate` success).
- **Registro de excepción:** no es práctica normal; queda documentada como excepción explícita autorizada en este anexo y en `evidencia_release.json` (`push_exception`). No se usó para ocultar un fallo: el fallo de paridad era la deriva esperada y quedó corregido tras el sync (suite post-sync 2015 passed, 0 failed).

## 3. Estado de rollback — «preparado y comprobado», NO «verificado en ejecución»

- Backup remoto previo verificado: **11.539 chars**, SHA-256 `dc66f8576b98871ef99821027eb709ce6de4146da65cec2ba23e767e4a2be84c` (`backup_system_instruction_20270101.json`).
- Revisión previa confirmada y Ready: `bot-tiendalasmotos-beta-00590-rmd`, imagen `sha256:f217368cd8d172a539bf478006bb03911891111474415490cce4825668c3245e`.
- **Etiqueta correcta:** rollback **preparado y comprobado** (existe backup restaurable y revisión previa sana); **no verificado en ejecución** — no se ejecutó restauración ni drill. Para llamarlo «verificado en ejecución» se requiere un drill separado.
- Nota: `00591-62z` no es destino de rollback (caché de prompt viejo); usar `00590-rmd` + restauración del backup del prompt.

## 4. Evidencia durable en el repo

Paquete consolidado copiado a `docs/releases/BOT-RELEASE-COHERENCIA-JUAN-PABLO-001/` (fuera de `scripts/evidence/`, que está ignorado por `.gitignore`). Manifiesto: `docs/releases/BOT-RELEASE-COHERENCIA-JUAN-PABLO-001/SHA256SUMS` (SHA-256 del manifiesto: `8a2e7b14330fb41e439ae2f61c06bdff6cdfd2a7048f17ed073f670547990317`).

| Archivo | SHA-256 |
|---|---|
| `backup_system_instruction_20270101.json` | `82971f84a81882a97a0c164044ae528744d7e2126bf616353376ddf38c058f21` |
| `evidencia_release.json` | `0e8b0d2c9f0e0aab3aad22718b6477aa141fe05c7fc2fc6b31b910b1fa60a260` |
| `logs_00591_window_summary.json` | `7b3328db2831a636bd937426c8c478401df0e02ea0d8a7c2dbfdaa083a9a939c` |
| `logs_00592_observation_summary.json` | `5a5d8376d72476a78422b2c6506a5cc509c697eb4883aacb4b467549cdc48787` |
| `smoke_final.log` | `bf8a6abf1d86e85b49bdbb75dbbc32a93df5efac21d523bd5e547df9c6549f7d` |
| `suite_post_sync_summary.txt` | `3b4e1578c5668884f174a5d44a7b0d372cc19a4679708256f183d8ebf5216b81` |
| `suite_pre_sync_summary.txt` | `198179b8b94938e89c11e46b755f580aa6d05e6b60e8418f2880e24230190689` |
| `sync_evidence_fix_e_prompt_sync_20270102T013011Z.json` | `5ce2a2cd4aa7cc14f3e3f34b82da48f64e0a6dd157321d3759f9ee3af4f45dc7` |

La copia canónica del JSON de sync en `scripts/evidence/fix_e_prompt_sync_20270102T013011Z.json` permanece allí (ignorado por git); su copia versionada es la listada arriba.

## 5. Fase de observación beta (real)

- Revisión observada: `bot-tiendalasmotos-beta-00592-4dv` (100% tráfico, Ready=True), imagen `sha256:a68944166d9247cc02065ff10b7077e711472f075b6a9047c21879b49a9e74e8`.
- Ventana real observada: `2027-01-02T01:39:35Z` a `2027-01-02T02:11:18Z` (~31,7 min).
- Cloud Logging de la revisión: 299 entradas; **96 GET `/health` 200**, 0 POST, 0 webhooks, 0 mensajes de negocio; **0 ERROR, 0 WARNING**.
- `/health` al cierre: `status=healthy`, `service=AUTECO Las Motos Backend`, `version=6.0.0`, `catalog_ready=true`, `genai_client_ready=true`, `memory_service_ready=true`, `readiness_phase=ready`.
- Paridad post-observación (`sync_full_prompt.py --check`): remoto 12.799 chars, `parity_byte_exact=True`, `crediorbe_eradicated_remote=True`, `brilla_and_habeas_literal_present_remote=True`, sin deriva.
- **Límite de observación:** beta no recibió tráfico real de WhatsApp en la ventana; la observación es de salud/estabilidad y logs, no de conversación real. No se envió tráfico sintético a usuarios.

## 6. Pendiente / fuera de alcance

- `main` y producción intactos; F5.5 (promoción a producción) requiere otro paquete y orden explícita.
- LOW N-4a, N-4b, N-5, N-6 permanecen como backlog; no se tocaron.
