---
task: 198
name: BOT-META-LOCALIZABLE-PARAMS-001 — Config de plantilla fail-fast y parámetros Meta
description: Corregir la construcción de localizable_params hacia Meta cuando template_configs/contactos_impulsa falta, más alias moto_interes y fallback sin drop silencioso.
ticket: BOT-META-LOCALIZABLE-PARAMS-001
---

# Quick Task 198: BOT-META-LOCALIZABLE-PARAMS-001

## Objective

Eliminar el HTTP 400 #132000 de Meta al enviar la plantilla `contactos_impulsa` (2 placeholders): distinguir config de plantilla ausente de plantilla con 0 placeholders, resolver alias `moto_interes` ↔ `moto_interest`, aplicar fallback genérico a campos vacíos y preservar el conteo exacto de parámetros en el transporte.

## Autopsia física

- `app/routers/admin.py` L698-733: `parameters` se construye con `template_service.get_template_fields()`; si devuelve `[]`, `components=[]` y Meta recibe 0 `localizable_params`.
- `app/services/template_service.py` L37-82: devolvía `[]` tanto para doc inexistente como para plantilla sin placeholders; no distinguía config-missing.
- `app/services/whatsapp_service.py` L374-389: el dict-path descartaba parámetros con texto vacío y omitía `components` si no quedaban válidos.
- Firestore verificado en vivo: `template_configs/contactos_impulsa` MISSING; prospectos `573154625477` y `573001234567` tienen `nombre` + `moto_interes` (no `moto_interest`).
- `scripts/init_templates.py` sembraba `fields: ["nombre", "moto_interest"]` (alias desalineado).

## Tasks

<task type="auto">
  <name>Config de plantilla fail-fast y parámetros Meta</name>
  <files>app/services/template_service.py, app/routers/admin.py, app/services/whatsapp_service.py, scripts/init_templates.py, tests/test_campaign_admin.py</files>
  <action>`get_template_fields` devuelve `None` si el doc falta o falla la lectura, `[]` si existe sin placeholders. `start_campaign` responde 422 `template_config_missing` antes de claims/Meta. Resolución de alias `*_interest` ↔ `*_interes` y fallback `Cliente`/`nuestro catálogo`/`No disponible`. `whatsapp_service` conserva el conteo en dict-path con fallback y warning. Semilla corregida a `moto_interes`. Tests de regresión.</action>
  <verify>uv run pytest tests/test_campaign_admin.py tests/test_api_bounds.py -q && uv run pytest -q && uv run python -m compileall app && git diff --check</verify>
  <done>Gates locales EXIT 0; UAT runtime beta documentada como pendiente (seed antes de redeploy).</done>
</task>

## Invariantes

Contrato web v3.0.0 intacto; `src/` de la web sin tocar; Faraday/naming locks intactos; ledgers append-only intactos; cero purgas/backfills; watchdog y toasts de la web intactos; STATE/ROADMAP/DOCUMENTO_MAESTRO sin tocar para preservar certificación F5.

---
*Created: 2026-12-27*
