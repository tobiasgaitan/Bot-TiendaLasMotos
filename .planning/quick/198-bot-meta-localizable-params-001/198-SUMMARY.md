# Quick Task 198: BOT-META-LOCALIZABLE-PARAMS-001 — Summary

**Executed:** 2026-12-27
**Status:** Complete en código/tests; UAT runtime beta OK; F4.5 liberado

## What Was Done

- `app/services/template_service.py`: `get_template_fields` devuelve `Optional[List[str]]`. Doc existente → lista (`[]` significa 0 placeholders y se cachea). Doc ausente o error de lectura → `None` sin cachear (fail-closed, permite ver la config apenas se siembre).
- `app/routers/admin.py`: fail-fast HTTP 422 con detalle `template_config_missing` (lista de plantillas) antes de claims, ghost-history y Meta. Resolución dinámica de campos con alias `*_interest` ↔ `*_interes` (`moto_interest` ↔ `moto_interes`) y fallback `nombre` → `Cliente`, `moto_*` → `nuestro catálogo`, resto → `No disponible`. Siempre N parámetros no vacíos.
- `app/services/whatsapp_service.py`: el dict-path ya no descarta parámetros con texto vacío; usa `No disponible`, registra warning y preserva el conteo de `parameters`.
- `scripts/init_templates.py`: semilla `contactos_impulsa` corregida a `fields: ["nombre", "moto_interes"]`.
- `tests/test_campaign_admin.py`: 7 tests nuevos (6 requeridos + 1 contrato directo de `TemplateService`):
  - config missing → 422 fail-fast sin claims ni Meta;
  - 0 placeholders → send con `components=[]`;
  - alias `moto_interes` resuelto contra config `moto_interest`;
  - campos vacíos → fallback `Cliente` / `nuestro catálogo`;
  - exactamente N parámetros no vacíos (y fallback `No disponible`);
  - dict-path de `whatsapp_service` sin drop (2 params preservados);
  - `TemplateService` distingue missing (`None`) de `[]`.

## Files Modified

| File | Action | Description |
|------|--------|-------------|
| `app/routers/admin.py` | Modified | Fail-fast 422 `template_config_missing`, alias y fallback de parámetros |
| `app/services/template_service.py` | Modified | `None` para config missing/error; `[]` para 0 placeholders |
| `app/services/whatsapp_service.py` | Modified | Dict-path preserva conteo con fallback y warning |
| `scripts/init_templates.py` | Modified | Semilla `contactos_impulsa` con `moto_interes` |
| `tests/test_campaign_admin.py` | Modified | 7 tests nuevos de regresión |

## Verification

| Gate | Resultado |
|------|-----------|
| `uv run pytest tests/test_campaign_admin.py tests/test_api_bounds.py -q` | 47 passed |
| `uv run pytest -q` | 1982 passed, 1 skipped, 1 warning, 2 subtests passed |
| `uv run python -m compileall -q app` | EXIT 0 |
| `git diff --check` | EXIT 0 |

## Commits

- Fix: `3e19ebb` — `[BOT-META-LOCALIZABLE-PARAMS-001] fix(campaign): config de plantilla fail-fast, alias y params Meta sin drop`
- Docs: `docs(quick-198): plan, summary y cierre BOT-META-LOCALIZABLE-PARAMS-001`

## UAT runtime beta (OK; F4.5 liberado)

1. **C2 — Seed ANTES del redeploy:** crear en Firestore `template_configs/contactos_impulsa` el doc `{"fields": ["nombre", "moto_interes"]}` (Firebase Console o `uv run python scripts/init_templates.py`, que también crea `leads_brilla_invitation`).
2. **C3 — El Director verifica** en Firebase Console que el doc existe con `fields: ["nombre", "moto_interes"]`.
3. Redeploy del bot beta con `3e19ebb`.
4. Web beta `/admin/prospectos` → Envío Masivo, 1 prospecto PENDING real, clic en "Iniciar Envío Masivo".
5. Log: `success:true`, `processed:1`; WhatsApp del Director recibe `contactos_impulsa` (en) con `{{1}}` = nombre y `{{2}}` = moto.
6. Caso negativo: sin seed → log 422 `template_config_missing` visible en la web (zero-silent-failures).
7. Coherence Score >= 0.95.
