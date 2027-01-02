# Rollback del cambio candidato — BOT-AUD-COHERENCIA-JUAN-PABLO-001

## Estado actual

El cambio sólo existe en el working tree local sobre la rama `beta`. No hay
commit, push, deploy, cambio de flag ni escritura en Firestore. Por tanto el
rollback inmediato es descartar el working tree o revertir los hunks del diff.

## Rollback local (antes de commit)

1. Verificar el perímetro: `pwd` debe ser `/Users/tobiasgaitangallego/Bot-TiendaLasMotos`.
2. Guardar evidencia del diff si se necesita trazabilidad (`git diff` ya está
   copiado en `cambio_candidato.diff`).
3. Revertir los archivos de producción y pruebas a `586d401`:

   ```
   git diff -- app/services/ai_brain.py app/services/scoring_service.py \
     scripts/sync_full_prompt.py tests/test_fix_e_firestore_parity_guard.py \
     tests/test_agentic_loop_async.py tests/test_fix_catalog_profile_001_v2.py \
     tests/test_hybrid_router_flag_factory.py | git apply -R
   ```

   El comando es local y no toca índice, historial ni red. Comprobar con
   `git diff --stat` que sólo quedan archivos nuevos sin trackear (si se
   conservan).
4. Borrar el test y los artefactos nuevos si se quiere volver exactamente a la
   base:
   `tests/test_bot_aud_coherencia_juan_pablo_001.py` y
   `docs/audits/BOT-AUD-COHERENCIA-JUAN-PABLO-001/`.
5. Repetir la línea base: `.venv/bin/python -m pytest -q tests/`. La base
   queda con 1.975 tests (1.982 del candidato menos los 7 tests nuevos); no
   usar el conteo como única señal. Los 6 tests conductuales relevantes ya
   fueron probados contra la copia de `HEAD` y fallan como se documenta.

## Rollback si el cambio llegara a una revisión beta (no realizado)

1. No ejecutar ningún rollback de Firestore: el candidato no sincronizó ni
   modificó `configuracion/juan_pablo_personality`.
2. El operador de Cloud Run debe comprobar la revisión previa real antes de
   usarla. El snapshot de auditoría es:
   - beta actual: `bot-tiendalasmotos-beta-00590-rmd`, 100% latest,
     creada `2026-12-30T00:38:48Z`;
   - imagen: `sha256:f217368cd8d172a539bf478006bb03911891111474415490cce4825668c3245e`.
3. Un rollback de tráfico se haría con `gcloud run services update-traffic`
   apuntando 100% a la revisión anterior validada; **no se ejecutó este
   comando**. Verificar primero la lista de revisiones y el estado Ready.
4. No cambiar `qwen_enabled` ni `hybrid_routing_enabled`: la auditoría los
   leyó ambos en `false`; no son parte del cambio candidato.

## Verificación de rollback lógico

- Volver a `586d401` debe reintroducir los fallos demostrados por la copia
  aislada de la base: 6 tests conductuales fallan (warm rewrite, gas gate y
  FAQ obsoleta).
- No tocar prompts.py, personality.json ni Firestore en ningún paso.
