# BOT-RELEASE-BETA-TO-MAIN-001 — CIERRE COMO OBSOLETO

**Fecha:** 2026-12-14
**Prioridad original:** HIGH
**Tipo:** PROMOTION_RELEASE
**Veredicto:** OBSOLETO — la promoción no se ejecutó; el objetivo de seguridad ya estaba en producción.

## Decisión

El ticket pedía promover `beta` a `main` para llevar el guard de credenciales
(`BOT-SEC-IGNORE-GUARD-001`, commit `766f0de`) a producción. Al auditar el
estado real, ese commit **ya es ancestro de `origin/main`** y **ya está
desplegado**. Promover `beta` solo habría añadido 2 commits de documentación y
preset de arnés, fuera del alcance del release.

Se aprueba cerrar el ticket como obsoleto, sin merge ni push.

## Evidencia de la auditoría (previa a cualquier cambio)

| Comprobación | Resultado |
|---|---|
| `origin/beta` | `23d3ae5ef525c049633a2ba6577670d32789ec8e` |
| `beta` local | `23d3ae5ef525c049633a2ba6577670d32789ec8e` ✅ |
| SHA esperado por el ticket | `766f0de` — **es ancestro**, no HEAD ⚠️ |
| `base_main` del ticket | `c67ac22` — **no coincide** con `origin/main` ⚠️ |
| `origin/main` real | `04caeda566986c18c57b0f3d164e494dd9d07504` (326 commits delante) |
| `merge-base(origin/main, beta)` | `04caeda` = `origin/main` ✅ (beta es descendiente) |
| Guard `766f0de` en `origin/main` | SÍ ✅ |
| `.gcloudignore` con `gha-creds-*.json` | SÍ ✅ |
| Guard fail-closed antes de auth en `deploy.yml` | SÍ ✅ |
| `qwen_enabled` | `false` ✅ |
| `hybrid_routing_enabled` (inicial) | `true` ❌ **stop condition** |
| `key.json` en working tree | presente, SA real `bot-admin@tiendalasmotos` ❌ |
| Políticas de alerta | 4/4 `enabled` ✅ |
| Uptime checks | 2 configurados; `/health` prod y beta `healthy` ✅ |
| Revisión productiva | `bot-tiendalasmotos-00492-njc` al 100 % |
| Concurrencia / timeout reales | `8` / `120` (el ticket esperaba `80` / `300`) ⚠️ |
| `deploy.yml` fija concurrencia/timeout | NO — un deploy habría conservado `8` / `120` ⚠️ |

Último deploy de `main`: run `49327343269`, **success**, `2026-12-14T15:52:29Z`,
head `04caeda`.

## Acciones ejecutadas (solo las aprobadas)

1. **`hybrid_routing_enabled` → `false`** en
   `projects/tiendalasmotos/databases/(default)/documents/llm_runtime/global`,
   vía PATCH con `updateMask` (no se tocaron otros campos).
   Relectura posterior: `{'hybrid_routing_enabled': False, 'qwen_enabled': False}`.
   El runtime lee el flag con TTL de 30 s (`_HYBRID_FLAG_TTL_S = 30.0`), sin
   necesidad de reiniciar revisiones.
2. **Verificación a los 30 s** — prod y beta:
   `status=healthy`, `readiness_phase=ready`, `hydration_stage=done`,
   `hydration_attempts=3`, `genai_client_ready=true`, `genai_warmup_attempts=1`,
   `startup_terminal=false`, `memory_service_ready=true`.
3. **`key.json` fuera del working tree** → `~/.gcloud-keys/tiendalasmotos-bot-admin-key.json`
   (`chmod 600`, dir `700`). No estaba trackeado; `.gitignore` ya lo cubría.
4. **Verificación del zip fuente nuevo** —
   `gs://run-sources-tiendalasmotos-us-central1/services/bot-tiendalasmotos/1797263574.198676-f31e2a39da5148e1a49018d15cf9e541.zip`
   (1.9 MB, 909 entradas): **sin** `gha-creds-*.json`, `key.json`, `*creds*`,
   `*-service-account*`, `*.pem`, `*.key` ni `.env`.

## Correcciones al registro del ticket

- **Merge SHA:** no existe merge commit; la promoción no se ejecutó. Baseline
  efectivo de producción: `04caeda` (ya desplegado). `beta` = `23d3ae5` **no**
  se promovió, por decisión explícita.
- **Rollback pin:** la revisión previa real a `00492-njc` es **`00491-ldf`**
  (creada 2026-12-01, estado Ready). El pin del ticket ya era correcto; queda
  confirmado contra `gcloud run revisions list`:
  `gcloud run services update-traffic bot-tiendalasmotos --region us-central1 --to-revisions bot-tiendalasmotos-00491-ldf=100`
- **Concurrencia/timeout:** el ticket asumía `80`/`300`; el servicio real usa
  `8`/`120` y `deploy.yml` no los fija. No se modificaron (fuera del alcance
  aprobado).

## No ejecutado (por instrucción)

- Sin `git merge`, sin `git push`, sin `git reset`.
- Sin promover los 2 commits `origin/main..beta`
  (`b53061a` preset/voz de arnés, `23d3ae5` docs).
- Sin cambios en `app/` ni `tests/` (diff vacío).
- Sin cambios en las 4 políticas de alerta.

## Riesgos residuales

- El flag `hybrid_routing_enabled` quedó en `false` a nivel global; si el
  enrutamiento híbrido debía seguir activo, revertir el documento.
- `00491-ldf` es de 2026-12-01: un rollback de tráfico volvería a esa imagen,
  no solo al código previo.
- El working tree de `beta` sigue con cambios locales previos
  (`.dsh/skills/...`, `.planning/...`, `.dsh/mcp/`), ajenos a este cierre.
