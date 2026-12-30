# Estado del Proyecto - Bot-TiendaLasMotos

Versión: v10.78.44 | Hito: BOT-BUILD-FRONTERA-WEB-BONO-001 — fix(catalog): precio contado con bono vigente (price - bonusAmount) y TTL de cache semantica | Coherence Score:  1.000 (Certificado vía GSD Framework — SHA c799c9c45c214988bdf4e952f411b5df4b304c07; 2036/2037 items puntuables PASSED, 0 failed, 0 errors, 1 skipped (integration-sin-credenciales); subtests 2 passed / 0 failed; perímetro canónico: repo completo = 2037 items recolectados = 1976 tests/ + 61 scripts/; skips incluidos en el Score)

### Reconciliación documental (v10.78.10)
Backfill v10.78.1–v10.78.10; hito 43 reparado; hitos 44–54 agregados.

### Reconciliación documental (v10.78.26)
Sincronización previa a la certificación de BOT-BUILD-PAYLOAD-ORDER-ACK-GATE-001

### Reconciliación documental (v10.78.29)
Reconciliación documental: corrige desync STATE/ROADMAP .28→.29 previo a certificar hito 72

### Current Position
**Phase:** BOT-BUILD-FRONTERA-WEB-BONO-001 (v10.78.44) — fix(catalog): precio contado con bono vigente (price - bonusAmount) y TTL de cache semantica.
- **Evidencia:** [BOT-BUILD-FRONTERA-WEB-BONO-001] fix(catalog): precio contado con bono vigente (price - bonusAmount) y TTL de cache semantica
- **Componentes:** `app/services/catalog_service.py`, `app/services/semantic_cache_service.py`, `tests/test_catalog_cash_price_bono_001.py`, `tests/test_catalog_price_bonus.py`, `tests/test_semantic_cache_ttl_001.py`
- **Certificación: SHA c799c9c45c214988bdf4e952f411b5df4b304c07; pytest 2036 passed / 0 failed / 0 errors / 1 skipped; subtests 2 passed / 0 failed; denominador M4-003: 2037 (1976 tests/ + 61 scripts/); Score 1.000 (skips incluidos); C4 intacto.
**Status:** CERTIFICADO — F5 COMPLETADO (v10.78.44):
  - **Documento Maestro:** hito 89 agregado a “Últimos Hitos Consolidados” y fila agregada a la Matriz Histórica.
  - **STATE.md / ROADMAP.md:** sincronizados a v10.78.44.
  - **Verificación:** `npx agent-cli eval` → SHA c799c9c45c214988bdf4e952f411b5df4b304c07; 2036/2037 PASSED, 0 failed, 0 errors, 1 skipped, subtests 2 passed / 0 failed; Score 1.000 (skips incluidos).
### Posición anterior (BOT-BUILD-FRONTERA-WEB-CONSENT-001)
**Phase:** BOT-BUILD-FRONTERA-WEB-CONSENT-001 (v10.78.43) — fix(campaign): gate fail-closed de consentimiento Habeas Data en preflight saliente.
- **Evidencia:** Gate determinista fail-closed en _preflight_targets: elegible solo si habeas_data_accepted is True y (habeas_data_accepted_source == HABEAS_CONSENT_SOURCE o habeas_data_accepted_at presente); habeas_data_accepted_sent no acredita aceptacion; exencion legacy nombre+ciudad no aplica. Flags fail-safe: campaign_consent_gate_enabled=True, campaign_age_gate_enabled=False (hook de edad apagado). 422 aditivo con summary por razon; inelegibles sin claim, sin escritura y sin llamada a Meta. 11 tests nuevos y fixtures C-4 actualizados. C4 intacto.
- **Componentes:** `app/core/config.py`, `app/routers/admin.py`, `app/services/campaign_eligibility.py`, `tests/test_campaign_admin.py`
- **Certificación: SHA a46207f1d8a73276d5c23ce694ee958dd445d00e; pytest 2008 passed / 0 failed / 0 errors / 1 skipped; subtests 2 passed / 0 failed; denominador M4-003: 2009 (1948 tests/ + 61 scripts/); Score 1.000 (skips incluidos); Gate determinista fail-closed en _preflight_targets: elegible solo si habeas_data_accepted is True y (habeas_data_accepted_source == HABEAS_CONSENT_SOURCE o habeas_data_accepted_at presente); habeas_data_accepted_sent no acredita aceptacion; exencion legacy nombre+ciudad no aplica. Flags fail-safe: campaign_consent_gate_enabled=True, campaign_age_gate_enabled=False (hook de edad apagado). 422 aditivo con summary por razon; inelegibles sin claim, sin escritura y sin llamada a Meta. 11 tests nuevos y fixtures C-4 actualizados. C4 intacto.
**Status:** CERTIFICADO — F5 COMPLETADO (v10.78.43):
  - **Documento Maestro:** hito 88 agregado a “Últimos Hitos Consolidados” y fila agregada a la Matriz Histórica.
  - **STATE.md / ROADMAP.md:** sincronizados a v10.78.43.
  - **Verificación:** `npx agent-cli eval` → SHA a46207f1d8a73276d5c23ce694ee958dd445d00e; 2008/2009 PASSED, 0 failed, 0 errors, 1 skipped, subtests 2 passed / 0 failed; Score 1.000 (skips incluidos).
### Posición anterior (BOT-CERTIFICACION-VIGENTE-001)
**Phase:** BOT-CERTIFICACION-VIGENTE-001 (v10.78.42) — feat(ci): F3 gate físico de promoción — QA reusable workflow + needs en deploy y deploy-beta.
- **Evidencia:** [BOT-CERTIFICACION-VIGENTE-001] feat(ci): F3 gate físico de promoción — QA reusable workflow + needs en deploy y deploy-beta
- **Componentes:** `.github/workflows/deploy-beta.yml`, `.github/workflows/deploy.yml`, `.github/workflows/qa-pipeline.yml`
- **Certificación: SHA f31319ad1f229143f97bf5ab7935dc6520104ade; pytest 1933 passed / 0 failed / 0 errors / 9 skipped; subtests 2 passed / 0 failed; denominador M4-003: 1942 (1881 tests/ + 61 scripts/); Score 0.995 (skips incluidos); C4 intacto.
**Status:** CERTIFICADO — F5 COMPLETADO (v10.78.42):
  - **Documento Maestro:** hito 87 agregado a “Últimos Hitos Consolidados” y fila agregada a la Matriz Histórica.
  - **STATE.md / ROADMAP.md:** sincronizados a v10.78.42.
  - **Verificación:** `npx agent-cli eval` → SHA f31319ad1f229143f97bf5ab7935dc6520104ade; 1933/1942 PASSED, 0 failed, 0 errors, 9 skipped, subtests 2 passed / 0 failed; Score 0.995 (skips incluidos).
### Posición anterior (BOT-BUILD-DOC-LEDGER-SYNC-GATE-001)
**Phase:** BOT-BUILD-DOC-LEDGER-SYNC-GATE-001 (v10.78.41) — feat(f5): gate fail-closed de consistencia del ledger C5 en check y certify.
- **Evidencia:** Gate fail-closed de consistencia del ledger C5 (D1/D2/D3, umbral por ventanas, K1, exención versionada); 25 pines nuevos; propagación C5-249..252, 265..267 y 268..270 en Maestro/ROADMAP; gate no aplicado a reconcile/backfill/append/reconcile-hito; sin cambios en app/ ni C4.
- **Componentes:** `.opencode/scripts/f5_doc_sync.py`, `.planning/ROADMAP.md`, `.planning/STATE.md`, `docs/DOCUMENTO_MAESTRO.md`, `tests/test_f5_ledger_sync.py`
- **Certificación: 1928/1929 PASSED, 0 failed, 1 skipped (integration-sin-credenciales) (denominador M4-003: 1929 (1868 tests/ + 61 scripts/)); Score 1.000; Gate fail-closed de consistencia del ledger C5 (D1/D2/D3, umbral por ventanas, K1, exención versionada); 25 pines nuevos; propagación C5-249..252, 265..267 y 268..270 en Maestro/ROADMAP; gate no aplicado a reconcile/backfill/append/reconcile-hito; sin cambios en app/ ni C4.
**Status:** CERTIFICADO — F5 COMPLETADO (v10.78.41):
  - **Documento Maestro:** hito 86 agregado a “Últimos Hitos Consolidados” y fila agregada a la Matriz Histórica.
  - **STATE.md / ROADMAP.md:** sincronizados a v10.78.41.
  - **Verificación:** `npx agent-cli eval` → 1928/1929 PASSED, 1 skipped (integration-sin-credenciales), Score 1.000.
### Posición anterior (BOT-DOC-C5-208-CLOSURE)
**Phase:** BOT-DOC-C5-208-CLOSURE (v10.78.40) — Certificación F5: cierre deuda C5-208 + regla F5 anti-sed.
- **Evidencia:** [BOT-DOC-C5-208-CLOSURE] Certificación F5: cierre deuda C5-208 + regla F5 anti-sed
- **Componentes:** `.planning/ROADMAP.md`, `.planning/STATE.md`, `docs/DOCUMENTO_MAESTRO.md`
- **Certificación: 1903/1904 PASSED, 0 failed, 1 skipped (integration-sin-credenciales) (denominador M4-003: 1904 (1843 tests/ + 61 scripts/)); Score 1.000; C4 intacto
**Status:** CERTIFICADO — F5 COMPLETADO (v10.78.40):
  - **Documento Maestro:** hito 85 agregado a “Últimos Hitos Consolidados” y fila agregada a la Matriz Histórica.
  - **STATE.md / ROADMAP.md:** sincronizados a v10.78.40.
  - **Verificación:** `npx agent-cli eval` → 1903/1904 PASSED, 1 skipped (integration-sin-credenciales), Score 1.000.
### Posición anterior (BOT-DOC-C5-208-PRE-F5)
**Phase:** BOT-DOC-C5-208-PRE-F5 (v10.78.39) — Regla F5 anti-sed + cierre deuda C5-208 (pre-certificación).
- **Evidencia:** [BOT-DOC-C5-208-PRE-F5] Regla F5 anti-sed + cierre deuda C5-208 (pre-certificación)
- **Componentes:** `.opencode/AUDITOR_INSTRUCTIONS.md`, `docs/DOCUMENTO_MAESTRO.md`
- **Certificación: 1903/1904 PASSED, 0 failed, 1 skipped (integration-sin-credenciales) (denominador M4-003: 1904 (1843 tests/ + 61 scripts/)); Score 1.000; C4 intacto
**Status:** CERTIFICADO — F5 COMPLETADO (v10.78.39):
  - **Documento Maestro:** hito 84 agregado a “Últimos Hitos Consolidados” y fila agregada a la Matriz Histórica.
  - **STATE.md / ROADMAP.md:** sincronizados a v10.78.39.
  - **Verificación:** `npx agent-cli eval` → 1903/1904 PASSED, 1 skipped (integration-sin-credenciales), Score 1.000.
### Posición anterior (BOT-BUILD-F5-DOC-SYNC-SKIP-MARK-001)
**Phase:** BOT-BUILD-F5-DOC-SYNC-SKIP-MARK-001 (v10.78.38) — Alineación f5_doc_sync.py con doctrina: skipped marcado integration-sin-credenciales, -rs en agent-cli eval, renderizado condicional.
- **Evidencia:** commit 73c168d; pytest x2 1903 passed/1 skipped; Score 1.000; rollback verificado
- **Componentes:** .opencode/scripts/f5_doc_sync.py, bin/agent-cli.js, tests/test_f5_doc_sync.py, tests/test_fix_e_firestore_parity_guard.py
- **Certificación: 1903/1904 PASSED, 0 failed, 1 skipped (integration-sin-credenciales) (denominador M4-003: 1904 (1843 tests/ + 61 scripts/)); Score 1.000; C4 intacto.
**Status:** CERTIFICADO — F5 COMPLETADO (v10.78.38):
  - **Documento Maestro:** hito 83 agregado a “Últimos Hitos Consolidados” y fila agregada a la Matriz Histórica.
  - **STATE.md / ROADMAP.md:** sincronizados a v10.78.38.
  - **Verificación:** `npx agent-cli eval` → 1903/1904 PASSED, 1 skipped (integration-sin-credenciales), Score 1.000.
### Posición anterior (BOT-BUILD-ORCHESTRATOR-ROLE-FIX-001)
**Phase:** BOT-BUILD-ORCHESTRATOR-ROLE-FIX-001 (v10.78.38) — Orquestador unico gatekeeper F3, Reviewer obra terminada F4.5, bundle 0.2.4.
- **Evidencia:** [BOT-BUILD-ORCHESTRATOR-ROLE-FIX-001] Orquestador unico gatekeeper F3, Reviewer obra terminada F4.5, bundle 0.2.4
- **Componentes:** `.dsh/presets/tienda-agent-presets/README.md`, `.dsh/presets/tienda-agent-presets/cordis.patch.yml`, `.dsh/presets/tienda-agent-presets/package.json`, `.dsh/skills/backend-orchestrator/SKILL.md`, `.dsh/skills/backend-orchestrator/references/f55-package.md`, `.opencode/AUDITOR_INSTRUCTIONS.md`, `.opencode/ORCHESTRATOR.DOCTRINE.md`, `tests/test_agent_doctrine_contract_001.py`
- **Certificación: 1903/1904 PASSED, 0 failed, 1 skipped (integration-sin-credenciales) (denominador M4-003: 1904 (1843 tests/ + 61 scripts/)); Score 1.000; C4 intacto.
**Status:** CERTIFICADO — F5 COMPLETADO (v10.78.38):
  - **Documento Maestro:** hito 82 agregado a “Últimos Hitos Consolidados” y fila agregada a la Matriz Histórica.
  - **STATE.md / ROADMAP.md:** sincronizados a v10.78.38.
  - **Verificación:** `npx agent-cli eval` → 1903/1904 PASSED, 1 skipped (integration-sin-credenciales), Score 1.000.
### Posición anterior (BOT-BUILD-HARNESS-CAVEMAN-COMPLIANCE-001)
**Phase:** BOT-BUILD-HARNESS-CAVEMAN-COMPLIANCE-001 (v10.78.37) — Default del perfil vivo a opencode/deepseek-v4.1-flash para cumplimiento de voz caveman (limite documentado, sin guard determinista).
- **Evidencia:** Replay smoke test con historial real: Nemotron free 0/2 original + 0/1 primacia + 0/4 few-shot; deepseek-v4.1-flash 4/4 TL;DR <=13 tokens; eval 1869/1869 Score 1.000; matriz de subagentes intacta
- **Componentes:** ~/.dsh/profiles/desktop/cordis.patch.yml (agent-default-model), .dsh/presets/tienda-agent-presets/README.md, STATE/ROADMAP/DOCUMENTO_MAESTRO
- **Certificación:** 1869/1869 PASSED (denominador M4-003: 1869 (1808 tests/ + 61 scripts/)); Score 1.000; C4 intacto.
**Status:** CERTIFICADO — F5 COMPLETADO (v10.78.37):
  - **Documento Maestro:** hito 81 agregado a “Últimos Hitos Consolidados” y fila agregada a la Matriz Histórica.
  - **STATE.md / ROADMAP.md:** sincronizados a v10.78.37.
  - **Verificación:** `npx agent-cli eval` → 1869/1869, Score 1.000.
### Posición anterior (BOT-BUILD-HARNESS-CAVEMAN-VOICE-001)
**Phase:** BOT-BUILD-HARNESS-CAVEMAN-VOICE-001 (v10.78.37) — Voz comprimida caveman en orquestador y presets planner/builder/reviewer/tester (bundle 0.2.3; sin proxy ni plugin).
- **Evidencia:** npx agent-cli eval 1869/1869 Score 1.000; YAML 6 filas/4 delegaciones intactas; matriz de modelos intacta
- **Componentes:** cordis.patch.yml (voz en 5 personas), SKILL.md seccion 8, package.json 0.2.3, README
- **Certificación:** 1869/1869 PASSED (denominador M4-003: 1869 (1808 tests/ + 61 scripts/)); Score 1.000; C4 intacto.
**Status:** CERTIFICADO — F5 COMPLETADO (v10.78.37):
  - **Documento Maestro:** hito 80 agregado a “Últimos Hitos Consolidados” y fila agregada a la Matriz Histórica.
  - **STATE.md / ROADMAP.md:** sincronizados a v10.78.37.
  - **Verificación:** `npx agent-cli eval` → 1869/1869, Score 1.000.
### Posición anterior (BOT-BUILD-HARNESS-ORCHESTRATOR-FIX-001)
**Phase:** BOT-BUILD-HARNESS-ORCHESTRATOR-FIX-001 (v10.78.37) — habilita delegate_builder, corrige roles F3, regla sandbox workspace-write.
- **Evidencia:** commit 933e6d0 (2026-12-13 18:29, 3 archivos, +548/-15); excepción .gitignore en commit 77c3418; canarios K7/K8 verdes (evidencia de sesión 2026-12-13); consolidación retroactiva: precede a los hitos 77/78 y viajó en el push 7148eff..5260258 (C5-246).
- **Componentes:** `.dsh/presets/tienda-agent-presets/cordis.patch.yml`, `.dsh/skills/backend-orchestrator/SKILL.md`, `.opencode/ORCHESTRATOR.DOCTRINE.md`, `.gitignore`
- **Certificación:** 1869/1869 PASSED (denominador M4-003: 1869 (1808 tests/ + 61 scripts/)); Score 1.000; ΔM4-003=0; C4 intacto.
**Status:** CERTIFICADO — F5 COMPLETADO (v10.78.37):
  - **Documento Maestro:** hito 79 agregado a “Últimos Hitos Consolidados” y fila agregada a la Matriz Histórica.
  - **STATE.md / ROADMAP.md:** sincronizados a v10.78.37.
  - **Verificación:** `npx agent-cli eval` → 1869/1869, Score 1.000.
### Posición anterior (BOT-BUILD-C5-228-229-INIT-RESILIENCE-001)
**Phase:** BOT-BUILD-C5-228-229-INIT-RESILIENCE-001 (v10.78.36) — feat(startup): recuperación por etapas de la hidratación con presupuesto acotado (180s) y terminal observable en /health.
- **Evidencia:** Etapas A/B/C con clientes reutilizados, deadline 60s, drenaje y backoff clampados, hung terminal sin reintento; memoria offloaded con cota 5s no fatal; short-circuit C-1 en webhook/task-processor. Repines C-2 (P10f por valor, test 205 por timeout de etapa C). Evidencia: pytest 1869 x2, eval Score 1.000, 6 mordidas verificadas y restauradas.
- **Componentes:** `app/main.py`, `app/routers/whatsapp.py`, `tests/test_genai_warmup_retry_069.py`, `tests/test_startup_hydration_resilience_228_229.py`, `tests/test_startup_lock.py`
- **Certificación:** 1869/1869 PASSED (denominador M4-003: 1869 (1808 tests/ + 61 scripts/)); Score 1.000; C4 intacto.
- **Peor caso de arranque (declarado):** 180 s = 2 (delay inicial) + 61 (hidratación 60 s + epsilon 1 s) + 5 (memoria acotada) + 111 (GenAI C5-069) + 1 (commit); margen 60 s frente al probe TCP por defecto de Cloud Run (240 s). Fallo terminal de hidratación: 63 s.
- **SHAs:** build `8035ae721cd5ac21d8c8d6da3bf61646474d1a51`; corrección F4.5 H-1 `4402509fc7edbcb57aa53c5a540221f9992d60c3` (2 líneas de log en `whatsapp.py`); certificación: este commit (v10.78.36).
**Status:** CERTIFICADO — F5 COMPLETADO (v10.78.36):
  - **Documento Maestro:** hito 78 agregado a “Últimos Hitos Consolidados” y fila agregada a la Matriz Histórica.
  - **STATE.md / ROADMAP.md:** sincronizados a v10.78.36.
  - **Verificación:** `npx agent-cli eval` → 1869/1869, Score 1.000.
### Posición anterior (BOT-BUILD-C5-069-GENAI-WARMUP-RETRY-001)
**Phase:** BOT-BUILD-C5-069-GENAI-WARMUP-RETRY-001 (v10.78.35) — fix(genai-warmup): reintento acotado N=3 con drenaje 5s y estado terminal observable en /health.
- **Evidencia:** Peor caso franja GenAI 111.0 s; fail-closed conservado (genai_client_ready antes de catalog_ready); claves aditivas en /health; C4 intacto; gate pytest 1858 x2 + eval Score 1.000.
- **Componentes:** `app/main.py`, `tests/test_genai_warmup_retry_069.py`
- **Certificación:** 1858/1858 PASSED (denominador M4-003: 1858 (1797 tests/ + 61 scripts/)); Score 1.000; Peor caso franja GenAI 111.0 s; fail-closed conservado (genai_client_ready antes de catalog_ready); claves aditivas en /health; C4 intacto; gate pytest 1858 x2 + eval Score 1.000.
**Status:** CERTIFICADO — F5 COMPLETADO (v10.78.35):
  - **Documento Maestro:** hito 77 agregado a “Últimos Hitos Consolidados” y fila agregada a la Matriz Histórica.
  - **STATE.md / ROADMAP.md:** sincronizados a v10.78.35.
  - **Verificación:** `npx agent-cli eval` → 1858/1858, Score 1.000.
### Posición anterior (BOT-BUILD-HARNESS-PRESETS-CONSUMO-006)
**Phase:** BOT-BUILD-HARNESS-PRESETS-CONSUMO-006 (v10.78.34) — Bundle v0.2.2: matriz heterogénea de consumo (planner=opencode/deepseek-v4.1-flash, builder=muse-ember-1.0, reviewer=qwen3.8-omni-flash, tester=muse-ember-1.0) + default global deepseek-account/deepseek-flash (B); arreglo P0 seaglass-alpha-free (410) vía default, no vía opencode.
- **Evidencia:** [BOT-BUILD-HARNESS-PRESETS-CONSUMO-006] IDs de consumo exactos verificados en catálogo vivo del gateway (deepseek-v4.1-flash $0.12/$0.48, muse-ember-1.0 $0.10/$0.50, qwen3.8-omni-flash $0.113/$0.382); seaglass-alpha-free ausente del catálogo; riesgo de ID blindado: 'DeepSeek V4.1 Flash 1017' es display name de deepseek-v4.1-flash (pedir *-1017 da 404)
- **Componentes:** `~/.dsh/profiles/desktop/cordis.patch.yml` (default B + opencode.models + allowedModels), `.dsh/presets/tienda-agent-presets/cordis.patch.yml`, `.dsh/presets/tienda-agent-presets/package.json`, `.dsh/presets/tienda-agent-presets/README.md`
- **Certificación:** 1851/1851 PASSED (denominador M4-003: 1851 (1790 tests/ + 61 scripts/)); Score 1.000; C4 intacto
**Status:** CERTIFICADO — F5 COMPLETADO (v10.78.34):
  - **Documento Maestro:** hito 76 agregado a “Últimos Hitos Consolidados” y fila agregada a la Matriz Histórica.
  - **STATE.md / ROADMAP.md:** sincronizados a v10.78.34.
  - **Verificación:** `npx agent-cli eval` → 1851/1851, Score 1.000.
### Posición anterior (BOT-BUILD-HARNESS-PRESETS-V021-001)
**Phase:** BOT-BUILD-HARNESS-PRESETS-V021-001 (v10.78.33) — Fallback planner a deepseek-v4.1-flash-free (cuota agotada SubQ).
- **Evidencia:** [BOT-BUILD-HARNESS-PRESETS-V021-001] Fallback planner a deepseek-v4.1-flash-free (cuota agotada SubQ)
- **Componentes:** `.dsh/presets/tienda-agent-presets/README.md`, `.dsh/presets/tienda-agent-presets/cordis.patch.yml`, `.dsh/presets/tienda-agent-presets/package.json`
- **Certificación:** 1851/1851 PASSED (denominador M4-003: 1851 (1790 tests/ + 61 scripts/)); Score 1.000; intacto
**Status:** CERTIFICADO — F5 COMPLETADO (v10.78.33):
  - **Documento Maestro:** hito 75 agregado a “Últimos Hitos Consolidados” y fila agregada a la Matriz Histórica.
  - **STATE.md / ROADMAP.md:** sincronizados a v10.78.33.
  - **Verificación:** `npx agent-cli eval` → 1851/1851, Score 1.000.
### Posición anterior (BOT-BUILD-HARNESS-PRESETS-V020-001)
**Phase:** BOT-BUILD-HARNESS-PRESETS-V020-001 (v10.78.32) — Bundle v0.2.0: 6 presets + 4 tools delegación por rol.
- **Evidencia:** [BOT-BUILD-HARNESS-PRESETS-V020-001] Bundle v0.2.0: 6 presets + 4 tools delegación por rol
- **Componentes:** `.dsh/presets/tienda-agent-presets/README.md`, `.dsh/presets/tienda-agent-presets/cordis.patch.yml`, `.dsh/presets/tienda-agent-presets/package.json`
- **Certificación:** 1851/1851 PASSED (denominador M4-003: 1851 (1790 tests/ + 61 scripts/)); Score 1.000; intacto
**Status:** CERTIFICADO — F5 COMPLETADO (v10.78.32):
  - **Documento Maestro:** hito 74 agregado a “Últimos Hitos Consolidados” y fila agregada a la Matriz Histórica.
  - **STATE.md / ROADMAP.md:** sincronizados a v10.78.32.
  - **Verificación:** `npx agent-cli eval` → 1851/1851, Score 1.000.
### Posición anterior (BOT-BUILD-HARNESS-PRESETS-001)
**Phase:** BOT-BUILD-HARNESS-PRESETS-001 (v10.78.31) — Presets Cordis backend: orchestrator, planner, builder y automation-sensor.
- **Evidencia:** [BOT-BUILD-HARNESS-PRESETS-001] Presets Cordis backend: orchestrator, planner, builder y automation-sensor
- **Componentes:** `.dsh/presets/tienda-agent-presets/cordis.patch.yml`, `.dsh/presets/tienda-agent-presets/package.json`
- **Certificación:** 1851/1851 PASSED (denominador M4-003: 1851 (1790 tests/ + 61 scripts/)); Score 1.000; C4 intacto.
**Status:** CERTIFICADO — F5 COMPLETADO (v10.78.31):
  - **Documento Maestro:** hito 73 agregado a “Últimos Hitos Consolidados” y fila agregada a la Matriz Histórica.
  - **STATE.md / ROADMAP.md:** sincronizados a v10.78.31.
  - **Verificación:** `npx agent-cli eval` → 1851/1851, Score 1.000.
### Posición anterior (BOT-BUILD-HARNESS-SKILL-005)
**Phase:** BOT-BUILD-HARNESS-SKILL-005 (v10.78.30) — SKILL.md DSH orquestador backend + C6 sync. v10.78.30.
- **Evidencia:** [BOT-BUILD-HARNESS-SKILL-005] SKILL.md DSH orquestador backend + C6 sync. v10.78.30
- **Componentes:** `.dsh/skills/backend-orchestrator/SKILL.md`, `.dsh/skills/backend-orchestrator/references/evidence.md`, `.dsh/skills/backend-orchestrator/references/f2-ticket.md`, `.dsh/skills/backend-orchestrator/references/f4-ticket.md`, `.dsh/skills/backend-orchestrator/references/f55-package.md`
- **Certificación:** 1851/1851 PASSED (denominador M4-003: 1851 (1790 tests/ + 61 scripts/)); Score 1.000; C4 intacto.
**Status:** CERTIFICADO — F5 COMPLETADO (v10.78.30):
  - **Documento Maestro:** hito 72 agregado a “Últimos Hitos Consolidados” y fila agregada a la Matriz Histórica.
  - **STATE.md / ROADMAP.md:** sincronizados a v10.78.30.
  - **Verificación:** `npx agent-cli eval` → 1851/1851, Score 1.000.
### Posición anterior (BOT-BUILD-PASO1-CLOSING-FIX-001)
**Phase:** BOT-BUILD-PASO1-CLOSING-FIX-001 (v10.78.28) — Restaurar cierre canónico de PASO 1 + hardening PR2. v10.78.27 intacto..
- **Evidencia:** [BOT-BUILD-PASO1-CLOSING-FIX-001] Restaurar cierre canónico de PASO 1 + hardening PR2. v10.78.27 intacto.
- **Componentes:** `app/core/config.py`, `app/routers/whatsapp.py`, `app/services/paso1_presentation.py`, `tests/test_deadlock_persistent_022.py`, `tests/test_egress_guard_service.py`, `tests/test_empty_candidate_021.py`, `tests/test_firstmsg_credit_exception_103.py`, `tests/test_fix_b_greeting_guard.py`, `tests/test_m4_wave_a.py`, `tests/test_paso1_closing_fix_001.py`, `tests/test_paso1_presentation_104.py`, `tests/test_payload_order_103b.py`, `tests/test_pcc_valid_026.py`, `tests/test_price_lock_egress_037.py`, `tests/test_salvage_caption_028.py`
- **Certificación:** 1758/1758 PASSED (denominador M4-003: 1758 (1726 tests/ + 32 scripts/)); Score 1.000; C4 intacto.
**Status:** CERTIFICADO — F5 COMPLETADO (v10.78.28):
  - **Documento Maestro:** hito 71 agregado a “Últimos Hitos Consolidados” y fila agregada a la Matriz Histórica.
  - **STATE.md / ROADMAP.md:** sincronizados a v10.78.28.
  - **Verificación:** `npx agent-cli eval` → 1758/1758, Score 1.000.
### Posición anterior (BOT-BUILD-PAYLOAD-ORDER-ACK-GATE-001)
**Phase:** BOT-BUILD-PAYLOAD-ORDER-ACK-GATE-001 (v10.78.27) — Gate por acuse del wamid de imagen antes del followup 103B, con fail-open. v10.78.26 intacto..
- **Evidencia:** - _pipeline_egress y _process_and_send_egress_message propagan el wamid de la imagen despachada. - _send_habeas_followup espera el acuse sent/delivered/read del ledger antes del PASO 3/4 (poll con deadline de 12s, settle de 1s). - Timeout o error del ledger degradan al delay fijo de 103B; el acuse failed envía el followup. - MemoryService: record_delivery_event (rank guard sent<delivered<read, TTL 7 días) y get_delivery_event. - 12 pines en tests/test_payload_order_ack_gate_001.py + regresión 103B intacta; eval 1733/1733 Score 1.000. - C4 intacto (sin cambios en ai_brain.py, prompts.py ni personality.json).
- **Componentes:** `app/core/config.py`, `app/routers/whatsapp.py`, `app/services/memory_service.py`, `tests/test_payload_order_ack_gate_001.py`
- **Certificación:** 1733/1733 PASSED (denominador M4-003: 1733 (1701 tests/ + 32 scripts/)); Score 1.000; C4 intacto (sin cambios en ai_brain.py, prompts.py ni personality.json).
**Status:** CERTIFICADO — F5 COMPLETADO (v10.78.27):
  - **Documento Maestro:** hito 70 agregado a “Últimos Hitos Consolidados” y fila agregada a la Matriz Histórica.
  - **STATE.md / ROADMAP.md:** sincronizados a v10.78.27.
  - **Verificación:** `npx agent-cli eval` → 1733/1733, Score 1.000.
### Posición anterior (BOT-BUILD-C5-083-REFRESH-INSTANCE)
**Phase:** BOT-BUILD-C5-083-REFRESH-INSTANCE (v10.78.26) — Cierre C5-083 (refresh_strict instance scope).
- **Evidencia:** commit 668e8c4; tag v10.78.27; eval 1627/1627 Score 1.000; refresh_strict instance scope; C5-083 cerrado
- **Componentes:** app/core/config_loader.py,app/routers/admin.py,tests/test_admin_refresh_endpoint.py,tests/test_refresh_strict_instance.py
- **Certificación:** 1627/1627 PASSED (denominador M4-003: 1627 (1622 tests/ + 5 scripts/)); Score 1.000; intacto
**Status:** CERTIFICADO — F5 COMPLETADO (v10.78.26):
  - **Documento Maestro:** hito 69 agregado a “Últimos Hitos Consolidados” y fila agregada a la Matriz Histórica.
  - **STATE.md / ROADMAP.md:** sincronizados a v10.78.26.
  - **Verificación:** `npx agent-cli eval` → 1627/1627, Score 1.000.
### C5-184b + C5-XXX cerrados (no hito, no bump)

- **C5-184b:** graphify-out rebaselined a `5115` nodos (`code=1472`, `rationale=1061`, `document=2514`, `concept=68`); Gate A-content; waiver `3651` duplicados; `UNEXPLAINED=0`; `failed_sources=0`; `dangling_edges=0`; `dangling_hyperedges=0`; `duplicate_ids=0`; `absolute_source_file_count=0`; `rationale_source_backed_missing=0`; `code_source_backed_missing=0`; `document_source_backed_missing=0`; `graph.json sha256=7035a411dddfbc8248907445d09f2991cc41d95c100b7d206103a83da0cc90d9`. Hook hardening local full rebuild + `exit 1` + force one-shot + timeout/resource + preflight. Versión `v10.78.26`, hito `69`, denominador `1627`, eval `1627/1627 Score 1.000`.
- **C5-XXX:** fork local Graphify `v8 @ b2d70c5`, `0.9.128`; `_lost_saved_nodes`; content-check determinista `Aho-Corasick`; `rationale/code/document`; roots; `SOURCE_CONTENT_REMOVED`, `SOURCE_DELETED`, `SOURCE_IGNORED`, `ID_RENAMED`, `CONTENT_MERGE`, `SOURCE_UNAVAILABLE`, `PROBE_AMBIGUOUS`, `EXTRACTION_FAILED`, `SILENT_LOSS`, `UNEXPLAINED`; waivers JSONL `docs/graphify/waivers.jsonl`, humana `Tobias+auditor`, `90d`, fail-closed. Graphify `13253 passed, 166 skipped, 5 xfailed`. `_is_ast_tier` intacto; `_check_shrink` thresholds intactos. Patch `/private/var/folders/wv/332j5kzn75d7kjnsj6l_3hhc0000gn/T/opencode/c5xxx-graphify-fix/c5xxx-graphify.patch`. Cerrado local; upstream PR pendiente día `30`, re-eval día `90`.

### Posición anterior (BOT-BUILD-FAQ-BYPASS-COMPETENCIA-001)
**Phase:** BOT-BUILD-FAQ-BYPASS-COMPETENCIA-001 (v10.78.26) — Bypass FAQ preserva pivote de competencia verificado; fixes F1–F5.
- **Evidencia:** [BOT-BUILD-FAQ-BYPASS-COMPETENCIA-001] commit 5bc8d65; tag v10.78.26; eval 1564/1564 Score 1.000; F1 _detect + 4/350; F2 UNPRESERVABLE reason=detect_failed; F3 match_price; F4 retry 1×; F5 competitor/top_name.
- **Componentes:** `app/routers/whatsapp.py`, `app/services/ai_brain.py`, `tests/test_faq_bypass_competencia_001.py`, `tests/test_price_lock_egress_037.py`, `tests/test_hybrid_router_flag_factory.py`
- **Certificación:** 1564/1564 PASSED (denominador M4-003: 1564 (1532 tests/ + 32 scripts/)); Score 1.000; C4 autorizado para app/services/ai_brain.py; app/core/prompts.py + app/core/personality.json intactos.
**Status:** CERTIFICADO — F5 COMPLETADO (v10.78.26):
  - **Documento Maestro:** hito 68 agregado a “Últimos Hitos Consolidados” y fila agregada a la Matriz Histórica.
  - **STATE.md / ROADMAP.md:** sincronizados a v10.78.26.
  - **Verificación:** `npx agent-cli eval` → 1564/1564, Score 1.000.
### Posición anterior (BOT-INFRA-H6-FIX)
**Phase:** BOT-INFRA-H6-FIX (v10.78.25) — Versionar manual canónico F5 y des-ignorar AUDITOR_INSTRUCTIONS.md; incluye C5-209-FIX (compatibilidad bash 3.2 en bloque F5).
- **Evidencia:** [BOT-INFRA-H6-FIX] Versionar manual canónico F5 y des-ignorar AUDITOR_INSTRUCTIONS.md; incluye C5-209-FIX (compatibilidad bash 3.2 en bloque F5)
- **Componentes:** `.gitignore`, `.opencode/AUDITOR_INSTRUCTIONS.md`
- **Certificación:** 1520/1520 PASSED (denominador M4-003: 1520 (1488 tests/ + 32 scripts/)); Score 1.000; C4 intacto.
**Status:** CERTIFICADO — F5 COMPLETADO (v10.78.25):
  - **Documento Maestro:** hito 67 agregado a “Últimos Hitos Consolidados” y fila agregada a la Matriz Histórica.
  - **STATE.md / ROADMAP.md:** sincronizados a v10.78.25.
  - **Verificación:** `npx agent-cli eval` → 1520/1520, Score 1.000.
### Posición anterior (BOT-BUILD-C5-208)
**Phase:** BOT-BUILD-C5-208 (v10.78.24) — Bump header-only por spans con fail-closed (H1-H5).
- **Evidencia:** [BOT-BUILD-C5-208] Bump header-only por spans con fail-closed (H1-H5)
- **Componentes:** `.opencode/scripts/f5_doc_sync.py`, `tests/test_f5_doc_sync.py`
- **Certificación:** 1520/1520 PASSED (denominador M4-003: 1520 (1488 tests/ + 32 scripts/)); Score 1.000; C4 intacto.
**Status:** CERTIFICADO — F5 COMPLETADO (v10.78.24):
  - **Documento Maestro:** hito 66 agregado a “Últimos Hitos Consolidados” y fila agregada a la Matriz Histórica.
  - **STATE.md / ROADMAP.md:** sincronizados a v10.78.24.
  - **Verificación:** `npx agent-cli eval` → 1520/1520, Score 1.000.
### Posición anterior (BOT-BUILD-C5-202)
**Phase:** BOT-BUILD-C5-202 (v10.78.23) — Test determinista: inyectar now en test_obtain_no_rerun_uses_read_eval_log.
- **Evidencia:** [BOT-BUILD-C5-202] Test determinista: inyectar now en test_obtain_no_rerun_uses_read_eval_log
- **Componentes:** `tests/test_f5_doc_sync.py`
- **Certificación:** 1512/1512 PASSED (denominador M4-003: 1512 (1480 tests/ + 32 scripts/)); Score 1.000; INTACT
**Status:** CERTIFICADO — F5 COMPLETADO (v10.78.23):
  - **Documento Maestro:** hito 65 agregado a “Últimos Hitos Consolidados” y fila agregada a la Matriz Histórica.
  - **STATE.md / ROADMAP.md:** sincronizados a v10.78.23.
  - **Verificación:** `npx agent-cli eval` → 1512/1512, Score 1.000.
### Posición anterior (BOT-BUILD-ANTERIOR)
**Phase:** [BOT-BUILD-C5-201] (v10.78.22) — Help CLI: documentar 9 flags sin help en reconcile/backfill.
- **Evidencia:** commit c4c7354; tag v10.78.22; verificación `npx agent-cli eval` 1512/1512 Score 1.000
- **Componentes:** `.opencode/scripts/f5_doc_sync.py`, `tests/test_f5_doc_sync.py`
- **Certificación:** 1512/1512 PASSED (denominador M4-003: 1512 (1480 tests/ + 32 scripts/)); Score 1.000; C4 intacto. ΔM4-003=+9
**Status:** CERTIFICADO — F5 COMPLETADO (v10.78.22):
  - **Documento Maestro:** hito 64 agregado a “Últimos Hitos Consolidados” y fila agregada a la Matriz Histórica.
  - **STATE.md / ROADMAP.md:** sincronizados a v10.78.22.
  - **Verificación:** `npx agent-cli eval` → 1512/1512, Score 1.000.
### Posición anterior (BOT-BUILD-C5-194)
**Phase:** BOT-BUILD-C5-194 (v10.78.19) — C5-194 fixture inconsistente cierre_ruta.
- **Evidencia:** commit 9569a7e, tag v10.78.19
- **Componentes:** `tests/test_cierre_ruta_legacy_h1.py`
- **Certificación:** 1503/1503 PASSED (denominador M4-003: 1503 (1471 tests/ + 32 scripts/)); Score 1.000; C4 intacto.
**Status:** CERTIFICADO — F5 COMPLETADO (v10.78.19):
  - **Documento Maestro:** hito 63 agregado a “Últimos Hitos Consolidados” y fila agregada a la Matriz Histórica.
  - **STATE.md / ROADMAP.md:** sincronizados a v10.78.19.
  - **Verificación:** `npx agent-cli eval` → 1503/1503, Score 1.000.
### Posición anterior (BOT-BUILD-C5-196-HARDENING)
**Phase:** BOT-BUILD-C5-196-HARDENING (v10.78.16) — Fix colateral test_perf_45: mock de credenciales Google (necesario para certify C5-196).
- **Evidencia:** [BOT-BUILD-C5-196-HARDENING] Fix colateral test_perf_45: mock de credenciales Google (necesario para certify C5-196)
- **Componentes:** `tests/test_perf_45.py`
- **Certificación:** 1497/1497 PASSED (denominador M4-003: 1497 (1465 tests/ + 32 scripts/)); Score 1.000; C4 intacto.
**Status:** CERTIFICADO — F5 COMPLETADO (v10.78.16):
  - **Documento Maestro:** hito 60 agregado a “Últimos Hitos Consolidados” y fila agregada a la Matriz Histórica.
  - **STATE.md / ROADMAP.md:** sincronizados a v10.78.16.
  - **Verificación:** `npx agent-cli eval` → 1497/1497, Score 1.000.
### Posición anterior (BOT-BUILD-C5-187-EVAL-ROUTER-PARITY-001)
**Phase:** BOT-BUILD-C5-187-EVAL-ROUTER-PARITY-001 (v10.78.15) — feat: paridad eval↔producción del router híbrido (backstop + gate).
- **Evidencia:** [BOT-BUILD-C5-187-EVAL-ROUTER-PARITY-001] feat: paridad eval↔producción del router híbrido (backstop + gate)
- **Componentes:** `scripts/china_eval/common/hybrid_router.py`, `scripts/china_eval/test_hybrid_router_parity.py`
- **Certificación:** 1436/1436 PASSED (denominador M4-003: 1436 (1404 tests/ + 32 scripts/)); Score 1.000; INTACT
**Status:** CERTIFICADO — F5 COMPLETADO (v10.78.15):
  - **Documento Maestro:** hito 59 agregado a “Últimos Hitos Consolidados” y fila agregada a la Matriz Histórica.
  - **STATE.md / ROADMAP.md:** sincronizados a v10.78.15.
  - **Verificación:** `npx agent-cli eval` → 1436/1436, Score 1.000.
### Posición anterior (BOT-BUILD-C5-189-PHASE1-MATRIZ-001)
**Phase:** BOT-BUILD-C5-189-PHASE1-MATRIZ-001 (v10.78.14) — feat: excluir PHASE_1 de MATRIZ para preservar cierre canónico PASO 1.
- **Evidencia:** [BOT-BUILD-C5-189-PHASE1-MATRIZ-001] feat: excluir PHASE_1 de MATRIZ para preservar cierre canónico PASO 1
- **Componentes:** `app/services/hybrid_llm_router.py`, `tests/test_hybrid_router_backstop_matrix_context.py`
- **Certificación:** 1409/1409 PASSED (denominador M4-003: 1409 (1404 tests/ + 5 scripts/)); Score 1.000; INTACT
**Status:** CERTIFICADO — F5 COMPLETADO (v10.78.14):
  - **Documento Maestro:** hito 58 agregado a “Últimos Hitos Consolidados” y fila agregada a la Matriz Histórica.
  - **STATE.md / ROADMAP.md:** sincronizados a v10.78.14.
  - **Verificación:** `npx agent-cli eval` → 1409/1409, Score 1.000.
### Posición anterior (BOT-BUILD-C6-ROUTE-COPY-001)
**Phase:** BOT-BUILD-C6-ROUTE-COPY-001 (v10.78.13) — feat: blindar Juez C6/C7 contra bypass case-sensitive y FAQ.
- **Evidencia:** [BOT-BUILD-C6-ROUTE-COPY-001] feat: blindar Juez C6/C7 contra bypass case-sensitive y FAQ
- **Componentes:** `app/services/judge_service.py`, `tests/test_judge_service.py`
- **Certificación:** 1403/1403 PASSED (denominador M4-003: 1403 (1398 tests/ + 5 scripts/)); Score 1.000; INTACT
**Status:** CERTIFICADO — F5 COMPLETADO (v10.78.13):
  - **Documento Maestro:** hito 57 agregado a “Últimos Hitos Consolidados” y fila agregada a la Matriz Histórica.
  - **STATE.md / ROADMAP.md:** sincronizados a v10.78.13.
  - **Verificación:** `npx agent-cli eval` → 1403/1403, Score 1.000.
### Posición anterior (BOT-BUILD-CIERRE-RUTA-LEGACY-H1)
**Phase:** BOT-BUILD-CIERRE-RUTA-LEGACY-H1 (v10.78.12) — Rama legacy honra doctrina de 4 rutas (Capa A + Capa B).
- **Evidencia:** - Capa A: evaluate_profile expone cierre_ruta via ScoringService.resolve_cierre_route. - Capa B: rama legacy pasa gas/ingresos con fallback CRM y resuelve/fail-closed R2. - H-1: re-valida el retorno del SSOT antes de persistir cierre_ruta. - Re-scoping replay 183: route-1 (750) conserva simulacion; route-2 (715) emite R2. - 20 pines H1 + C4 re-pin de ai_brain.py (ee90ec0c). - Sin cambios en prompts.py, personality.json, paso1_gate.py, workflows ni router hibrido. Verificacion: pytest 1355 passed, 2 subtests; npx agent-cli eval 1355/1355, score 1.000.
- **Componentes:** `app/services/ai_brain.py`, `app/services/financial_service.py`, `tests/test_agentic_loop_async.py`, `tests/test_cierre_ruta_legacy_h1.py`, `tests/test_hybrid_router_flag_factory.py`, `tests/test_ponytail_parametrization.py`, `tests/test_scoring_toolpath_parity_103.py`, `tests/test_ticket_183_replay.py`
- **Certificación:** 1371/1371 PASSED (denominador M4-003: 1371 (1366 tests/ + 5 scripts/)); Score 1.000; 20 pines H1 + C4 re-pin de ai_brain.py (ee90ec0c).
**Status:** CERTIFICADO — F5 COMPLETADO (v10.78.12):
  - **Documento Maestro:** hito 56 agregado a “Últimos Hitos Consolidados” y fila agregada a la Matriz Histórica.
  - **STATE.md / ROADMAP.md:** sincronizados a v10.78.12.
  - **Verificación:** `npx agent-cli eval` → 1371/1371, Score 1.000.
### Posición anterior (BOT-BUILD-DOC-F5-HITO-172)
**Phase:** BOT-BUILD-DOC-F5-HITO-172 (v10.78.11) — F5 determinista: append de hito, bump header-only y sincronía STATE/ROADMAP.
- **Evidencia:** [BOT-BUILD-DOC-F5-HITO-172] F5 determinista: append de hito, bump header-only y sincronía STATE/ROADMAP
- **Componentes:** `.opencode/scripts/f5_doc_sync.py`, `tests/test_f5_doc_sync.py`
- **Certificación:** 1371/1371 PASSED (denominador M4-003: 1371 (1366 tests/ + 5 scripts/)); Score 1.000; C4 intacto.
**Status:** CERTIFICADO — F5 COMPLETADO (v10.78.11):
  - **Documento Maestro:** hito 55 agregado a “Últimos Hitos Consolidados” y fila agregada a la Matriz Histórica.
  - **STATE.md / ROADMAP.md:** sincronizados a v10.78.11.
  - **Verificación:** `npx agent-cli eval` → 1371/1371, Score 1.000.
### Posición anterior (BOT-BUILD-SYNC-HYBRID-CIERRE-102)
**Phase:** BOT-BUILD-SYNC-HYBRID-CIERRE-102 (v10.78.0) — sincronización documental del hito híbrido 091-101 y reinicio de la ventana F4.5 de monitoreo.
- **Arquitectura certificada:** ruteo híbrido DeepSeek V4 Flash 0731 / Gemini con frontera basada en evidencia P3-EXT.
  - Turnos 1-6 de MATRIZ + P1 + FAQ → DeepSeek (OpenRouter, $0.22/$0.66 off-peak).
  - Turno 7+ (captured_count ≥7) + CIERRE DE FASE + toda invocación de `calculate_credit_score` → Gemini.
  - **Backstop doble acotado a MATRIZ:** `_should_backstop` verifica `_is_matrix_context` (evidencia de perfilamiento/cierre/captured_count≥1) antes de interceptar tool-calls; esto evita que el backstop altere la simulación ciega de PASO 2 (`paso2_cuota`).
  - Red determinista final: si Gemini también falla, strip de tool_calls + síntesis de pregunta canónica (`_PROFILING_QUESTION_MAP` réplica).
- **Feature flag:** Firestore `llm_runtime/global.hybrid_routing_enabled` (bool, default false). Flip a true instantáneo sin redeploy; rollback a false idéntico.
- **Evidencia:**
  - Replay P3-EXT con router activo; secuencia parser `[0,2,3,4,5,6,7,8]`; cero `tool_prematuro` en reporte final.
  - Sonda MATRIZ en vivo `matriz-fix-20260825-1054`: VERDE, scores 685/255, frontera R2 viva, 0 backstops/QWEN/DUAL/core_failovers, 5-6 aux_failovers (failover a Gemini en llamadas auxiliares) registrados como warning sin degradar veredicto.
  - Suite sintética E2E `tests/test_hybrid_router_e2e_synth.py` + `tests/test_hybrid_router_flag_factory.py` (16 escenarios) + tests de superficie async `tests/test_hybrid_router_chats.py` (6 escenarios) PASS sin red ni credenciales.
  - `tests/test_hybrid_router_backstop_matrix_context.py` — 18 pines; `tests/test_run_matriz_hybrid_probe.py` — 7 pines.
  - Eval local 978/978 PASSED; denominador real 978 = 953 + 18 + 7.
- **Costo:** reducción ≥60% en sesión MATRIZ completa vs Gemini-exclusivo.
- **Ventana F4.5 reiniciada:** T0 `matriz-fix-20260825-1054` (~2026-08-25T15:56Z); checkpoints +8h/+24h/+48h.

**Status:** SYNC DOCUMENTAL COMPLETADO — F4.5 EN CURSO (v10.78.0):
  - **Objetivo:** reflejar el hito híbrido completo (091-101) y el resultado de la verificación live en STATE.md, ROADMAP.md y DOCUMENTO_MAESTRO.md; cerrar C5-143 y registrar C5-147.
  - **Implementación documental:**
    - `docs/DOCUMENTO_MAESTRO.md` — header v10.78.0 + hito consolidado 102.
    - `.planning/ROADMAP.md` — tasks 100/101/102 completadas + tabla de progreso actualizada.
    - `.planning/STATE.md` — estado current/next + ventana 48h + colaterales.
    - `.planning/F4.5_MONITORING.md` — notas C7/C8 (fuente de verdad ya actualizada en 100/101).
  - **Verificación:** 978/978 PASSED; sonda MATRIZ VERDE en vivo; backstop 100% interceptado en fault-injection; ruteo MATRIZ por `aio.chats.create.send_message` verificado; 0 sockets reales (socket guard autouse).
  - **Cambios:** solo documentación; C4 intacto: `ai_brain.py`, `prompts.py`, `personality.json`, `juan_pablo_personality.docx`.
  - **Pendiente:** monitoreo F4.5 durante 48h; decisión de tráfico a producción.

### Posición anterior (BOT-BUILD-TOOLING-087)
**Phase:** BOT-BUILD-TOOLING-087 (v10.76.8) — MCPs Context7+CodeGraph a nivel proyecto Opencode bajo orden literal TOOLING-087.
- **Scope:** `.opencode/opencode.json.example` + `.gitignore` (solo plantilla + índice gitignoreado); cero toques en `app/`, `scripts/`, `tests/`, `workflows/`.
- **MCPs globales auditados:** H1–H3 registrados C5 — Context7 docs, CodeGraph 38 símbolos, Graphify 5162 nodos, Serena símbolos; global `~/.config/opencode/opencode.json` intacta (diff vacío vs bak-BOT-087).
- **Infra:** rollback <2 min documentado; índice `.codegraph/` regenerable; F3 certificado.
- **F4.5 externa:** revisión independiente APROBADA (sin bloqueantes, NB-1..5 menores).
- **Eval:** Score 1.000 ≥ 0.9 — DEPLOY AUTHORIZED ✅. 922/922 PASSED; collect-only 922 (917 tests/ + 5 scripts/). Nota: +4 = T37–T40 de ed999e1 (BOT-BUILD-QWEN-LIVE-FIX-089, entrada documental pendiente).
- **Pendiente:** ventana F4.5 monitoring (métricas, alertas, rollback drill periódico) y decisión de tráfico a prod.

**Status:** TOOLING-087 COMPLETADO — F4.5 APROBADA (v10.76.8):
  - **Objetivo:** integrar Context7 + CodeGraph a nivel proyecto Opencode, auditar MCPs globales y certificar F3/F4.5 sin tocar producción.
  - **Implementación:**
    - `.opencode/opencode.json.example` — plantilla versionada; `.gitignore` — `.codegraph/` + `!.opencode/opencode.json.example`.
    - `MCP_USAGE_RULES.md` — matriz decisión + regla frescura `[STALE-GRAPHIFY]` con `uv run --with graphifyy graphify update .`.
    - Commit `7eaf008` en `beta`; config global intacta; rollback drill <2 min.
  - **Verificación:**
    - 4 MCPs funcionales (Context7 docs versionadas, CodeGraph 38 símbolos, Graphify 5162 nodos/861 comunidades, Serena símbolos).
    - Revisión externa F4.5 APROBADA (F3 certificado).
  - **Eval:** Score 1.000 ≥ 0.9 — DEPLOY AUTHORIZED ✅. 922/922 PASSED; collect-only 922 (917 tests/ + 5 scripts/).
  - **Cambios:** `.opencode/opencode.json.example`, `.gitignore`, `MCP_USAGE_RULES.md` (solo `.opencode/`); cero `app/scripts/tests/workflows`.
  - **Pendiente:** F4.5 monitoring y cierre documental de T37–T40 en próximo hito.

### Posición anterior (BOT-BUILD-FLIP-QWEN-086)
**Phase:** BOT-BUILD-FLIP-QWEN-086 (v10.76.7) — ejecución productiva del flip a Qwen primario en beta bajo orden literal 'FLIP-AHORA'.
- **Flag:** Firestore `llm_runtime/global.qwen_enabled=true` (beta); TTL ≤30s; hot-reload probado (false→Gemini, true→Qwen).
- **Ruta verificada en vivo:** logs `🚦 [QWEN ROUTE DECISION] qwen_enabled=True role=agentic` + `🚀 [QWEN ROUTE] provider=dashscope model=qwen-turbo role=agentic`.
- **PASO 1 canónico:** respuesta con precio ($), imagen Markdown y prefijo `Ficha Tecnica:`; PCC `has_price=True has_image=True has_ficha=True`.
- **Tool-calling:** `calculate_credit_score` invocado bajo Qwen (score 460 → copy R4 de rechazo); guard numérico `[TOOL-SUPPRESS]` activo para montos implausibles, con fail-open documentado.
- **Infra/observabilidad:** `LANGFUSE_HOST` corregido de valor malformado `[https://cloud.langfuse.com](https://cloud.langfuse.com)` a `https://cloud.langfuse.com` en `deploy.yml`/`deploy-beta.yml`; telemetría Langfuse restaurada y trazas fluyendo.
- **Prompt:** regla `PREFIJO_FICHA_TECNICA` agregada a `app/core/personality.json`, `app/core/prompts.py` y Firestore `configuracion/juan_pablo_personality` para cerrar brecha PCC bajo Qwen; paridad repo↔Firestore restaurada.
- **Eval:** Score 1.000 ≥ 0.9 — DEPLOY AUTHORIZED ✅. 918/918 PASSED.
- **Pendiente:** ventana F4.5 de monitoreo (24-48h), drill de rollback documentado, y decisión de tráfico a prod.

**Status:** FLIP BETA EJECUTADO — F4.5 EN CURSO (v10.76.7):
  - **Objetivo:** ejecutar el flip de F3 a Qwen primario en beta, verificar en vivo PASO 1 + tool-calling, reparar telemetría Langfuse y estabilizar el formato de ficha técnica bajo Qwen antes del monitoreo F4.5.
  - **Implementación:**
    - Commits 086-A a 086-F: flip de `llm_runtime/global.qwen_enabled=true`; instrumentación y limpieza de logs de ruta Qwen en `app/services/llm_client_service.py`; corrección de `LANGFUSE_HOST` malformado en `.github/workflows/deploy.yml` y `.github/workflows/deploy-beta.yml`; patch de prompt `PREFIJO_FICHA_TECNICA` en `app/core/personality.json`, `app/core/prompts.py` y Firestore `configuracion/juan_pablo_personality`.
  - **Verificación en vivo (beta):**
    - `/webhook/task-processor` con `X-Task-Token: tiendalasmotos_secret_123`.
    - PASO 1: catálogo devuelve precio, imagen Markdown y prefijo `Ficha Tecnica:` sin CATALOG_VALIDATION_FAIL.
    - Tool-calling: `calculate_credit_score` invocado bajo Qwen (score 460, copy R4).
    - Guard numérico: `[TOOL-SUPPRESS] reason=implausible_absolute_amount` para montos inválidos, con fail-open documentado.
    - Rollback drill: `qwen_enabled=false` → respuesta vía Gemini en ≤30s; `qwen_enabled=true` → retorno a Qwen.
  - **Eval:** Score 1.000 ≥ 0.9 — DEPLOY AUTHORIZED ✅. 918/918 PASSED; collect-only 918 (913 tests/ + 5 scripts/).
  - **Cambios:** `app/services/llm_client_service.py`, `app/core/personality.json`, `app/core/prompts.py`, `.github/workflows/deploy.yml`, `.github/workflows/deploy-beta.yml`, Firestore `llm_runtime/global`, Firestore `configuracion/juan_pablo_personality`.
  - **Pendiente:** ventana F4.5 (métricas, alertas, rollback drill periódico), H14 registro de notificación a owners de dashboards Langfuse, y decisión de deploy gradual a prod.

### Posición anterior (BOT-BUILD-TOOLCALL-HARDEN-085)
**Phase:** BOT-BUILD-TOOLCALL-HARDEN-085 (v10.76.6) — hardening adicional del adapter `DualProviderClient` bajo orden literal 'HARDEN' de Tobias: guard numérico declarativo que suprime `calculate_credit_score` cuando `ingresos_mensuales`/`gastos_mensuales` no son montos absolutos plausibles en COP, seguido de un re-prompt de transporte (máx. 1). Commit A: `app/services/llm_client_service.py` — `_is_plausible_cop_amount`, `_find_invalid_numeric_toolcall`, `_maybe_reprompt_after_suppression_sync`/`_async` en los 3 call-sites Rama A Qwen; tests T32-T36. Commit B: re-ejecución de G0-TOOLCALL con `G0_POLICY_PARITY=1`. Resultados: caso 7-type CERRADO; caso 8 diverge (inestabilidad run-to-run de qwen-turbo); casos 1-6, 9, 10 PASS. C4 intacto; doc `llm_runtime/global.qwen_enabled=false` intacto. Eval 918/918 Score 1.000.
**Status:** HARDEN IMPLEMENTADO — G0-TOOLCALL PARITY ROJO (v10.76.6):
  - **Objetivo:** cerrar el modo de fallo del caso 7-type (montos relativos en `calculate_credit_score`) mediante guard numérico de transporte.
  - **Implementación:** validador + supresión + re-prompt en `app/services/llm_client_service.py` + T32-T36 + modo estricto `G0_POLICY_PARITY=1`.
  - **Pins:** T32-T36 (supresión, plausible, fail-open, Rama B, límite de reintentos).
  - **Eval:** 918/918 PASSED; Score 1.000.
  - **Evidencia gates:** G0-TOOLCALL `G0_POLICY_PARITY=1` ROJO (1/10: caso 8). Caso 8 registrado como C5-127; reclasificado como benigno en 086 por Auditor/Tobias.

### Posición anterior (BOT-BUILD-MIGRATE-QWEN-079 F1)
**Phase:** BOT-BUILD-MIGRATE-QWEN-079 (v10.76.0) — adapter dual-provider dormido. Facade `DualProviderClient` en `app/services/llm_client_service.py` con routing por llamada (resuelve singleton import-time de `judge_service`), failover DUAL a Gemini, TTL polling ≤30s a Firestore `llm_runtime/global.qwen_enabled` fail-closed sin tocar `admin.py`/`config_loader.py`, ramas A/B de tool-calling bajo 4 candados H3, presupuesto contexto 33K, telemetría `[QWEN FORENSIC]`/`[DUAL FAILOVER]`. Los 4 servicios (`ai_brain`, `vision`, `judge`, `audio`) delegan al facade (~14 líneas editadas). Bindings de secretos `QWEN_OMNI_API_KEY`, `QWEN_TURBO_API_KEY`, `QWEN_BASE_URL` en workflows. C4 intacto: `app/core/prompts.py` y `app/core/personality.json` byte-idénticos. Eval 898/898 Score 1.000.
**Status:** F1 BUILD COMPLETE (v10.76.0):
  - **Objetivo:** preparar la migración del cliente LLM a política DUAL (Qwen primario + Gemini 3.5-flash-lite respaldo) sin riesgo, resolviendo el retiro de `gemini-2.5-flash` el 20-oct-2026. F1 despliega el adapter dormido (`QWEN_ENABLED=false`) con comportamiento idéntico a hoy.
  - **Implementación:** `app/services/llm_client_service.py` — facade `DualProviderClient` (1.197 líneas) con routing por llamada, failover DUAL, TTL polling Firestore `llm_runtime/global.qwen_enabled` (≤30s), Rama A/B tool-calling, presupuesto contexto 33K, traducción google-genai ↔ OpenAI; `app/services/ai_brain.py`/`vision_service.py`/`judge_service.py`/`audio_service.py` — ~14 líneas de adquisición del facade; `tests/test_llm_client_service_qwen_079.py` — T1-T17 (17 pines); `tests/conftest.py` — reset del cache LLM en fixture de aislamiento; `.github/workflows/deploy.yml`/`deploy-beta.yml` — bindings de secretos QWEN.
  - **Pins:** `tests/test_llm_client_service_qwen_079.py` T1-T17; mordida T17 detecta inyección de directiva Rama B en artefactos SSOT → FAIL. `test_genai_client_singleton_050.py` P1 actualizado para verificar backend Gemini dentro del facade.
  - **Eval:** Score 1.000 ≥ 0.9 — DEPLOY AUTHORIZED ✅. 898/898 PASSED; collect-only 898 (893 tests/ + 5 scripts/).
  - **Cambio acotado:** 4 servicios + 1 módulo nuevo + 1 test nuevo + 2 workflows + 1 línea en `tests/conftest.py`. C4 intacto: `app/core/prompts.py` y `app/core/personality.json` byte-idénticos; sin toques a `admin.py`, `config_loader.py`, `_fallback_response`, `enforce_length`, `egress_guard_service.py`.
  - **Colaterales:** C5-092..C5-097 registrados (precedente 3.1-flash-lite 404, scripts Gemini-only, pricing ficticio, httpx sin pin, etc.). Pendiente: F2 (G0-GEMINI-35) y F3 (G0-QWEN + G0-TOOLCALL + G0-EXTRACTION + G0-CONTEXT + G0-AUDIO-VISION).

### Posición anterior (BOT-BUILD-PARITY-C31-077)
**Phase:** BOT-BUILD-PARITY-C31-077 (v10.75.0) — restauración de paridad repo↔Firestore de `juan_pablo_personality` bajo orden literal C-31. Injerto verbatim de `<REGLA_DE_CIERRE_DE_FASE>` en `app/core/prompts.py` (L80→L81) y `app/core/personality.json["system_instruction"]"; canal único `scripts/sync_full_prompt.py` con triple aserción post-sync y evidencia archivada. Gate D4 detectó deltas adicionales no autorizados en Firestore vivo (hot reload revirtió consentimiento confirmado y gas-gate); se canonicalizó Firestore al SSOT repo certificado preservando el bloque vivo. Eval 881/881 Score 1.000.
**Status:** BUILD COMPLETE (v10.75.0):
  - **Objetivo:** cerrar la deriva repo↔Firestore de `juan_pablo_personality` tras hot reload manual de `<REGLA_DE_CIERRE_DE_FASE>` (C5-080 cerrado en vivo) sin perder la regla viva y sin regresión de la doctrina certificada.
  - **Implementación:** `app/core/prompts.py` + `app/core/personality.json` — injerto aditivo del bloque `<REGLA_DE_CIERRE_DE_FASE>`; `scripts/sync_full_prompt.py` — write forense local→Firestore y read-back con `parity_byte_exact`, `crediorbe_eradicated_remote`, `brilla_and_nuestro_sistema_present_remote`.
  - **Pins estáticos locales:** `test_fix_catalog_profile_001.py`, `test_brilla_conmutacion.py`, `test_firestore_nomenclature_extraction.py`, `test_fix_habeas_extraction_004.py`, `test_no_entity_hardcode_in_user_strings.py`, `test_fix_catalog_profile_001_v2.py`, `test_cierre_rutas_010.py` → todos verdes. Guard FIX-E `test_firestore_personality_matches_ssot_forensic_triple_assertion` pasa tras sync write.
  - **Mordidas:** M1 quitar bloque solo de `prompts.py` → pin `pj == py` FAIL; M2 quitar bloque de ambos espejos → `sync_full_prompt.py --check` `parity_byte_exact` FAIL.
  - **Eval:** Score 1.000 ≥ 0.9 — DEPLOY AUTHORIZED ✅. 881/881 PASSED; collect-only 881 (876 tests/ + 5 scripts/).
  - **Cambio acotado:** 2 archivos de espejo SSOT + canal de sync intacto. C4 intacto: sin toques a `ai_brain.py`, `_fallback_response`, `enforce_length`, `egress_guard_service.py`.
  - **Colaterales:** C5-083 registrado (drift no autorizado por hot reload: ventana 2026-08-15 03:30→05:25 UTC, remote sha `d719107b…`; consentimiento y gas-gate revertidos; resuelto por canonicalización repo→Firestore). Pendiente operacional: `POST /api/admin/refresh-config` en Beta para invalidar caché de instancias calientes.

### Posición anterior (BOT-BUILD-BUFFER-PCC-076)
**Phase:** BOT-BUILD-BUFFER-PCC-076 (v10.75.0) — `clear_messages(wa_id)` en `app/services/message_buffer.py` drena `_buffers` preservando `_active_tasks` y WAMID registries; drenaje de frontera en `app/routers/whatsapp.py` solo para `msg_type != "reaction"`; bypass PCC estrecho en `app/services/agentic_loop_service.py` para `PHASE_2_HABEAS_DATA` post-habeas con identidad pendiente y `bot_response` pregunta legítima de recolección de identidad. 5 pines P1-P5 + mordidas M1'/M1''/M2/M3. Eval 881/881 Score 1.000.
**Status:** BUILD COMPLETE (v10.75.0):
  - **Objetivo:** cerrar la re-agregación de mensajes previos en un turno de reacción 👍 (Fix A) y la colisión `PHASE_2_HABEAS_DATA` × PCC estricto que exige $/imagen mientras la instrucción de fase los prohíbe (Fix B).
  - **Implementación:** `app/services/message_buffer.py` — `async def clear_messages(wa_id)`; `app/routers/whatsapp.py` — `await message_buffer.clear_messages(user_phone)` bajo `if msg_type != "reaction"`; `app/services/agentic_loop_service.py` — `identity_pending_post_habeas` + `_is_identity_collection_prompt(bot_response)`.
  - **Pins:** `tests/test_reaction_buffer_phase_bypass_076.py` P1-P5 (5 pines). Mordidas: M1' borrar active_task → P1 FAIL; M1'' comentar drenaje frontera → P5 FAIL; M2 bypass sin chequeo de prompt → P3b FAIL; M3 ignorar habeas_data_accepted → P4 FAIL.
  - **Eval:** Score 1.000 ≥ 0.9 — DEPLOY AUTHORIZED ✅. 881/881 PASSED; collect-only 881 (876 tests/ + 5 scripts/).
  - **Cambio acotado:** 3 archivos de producción + 17 archivos de tests con mocks de `message_buffer` (una línea `.clear_messages = AsyncMock()` por mock) + test nuevo. C4 intacto: sin toques a `ai_brain.py`, `prompts.py`, `personality.json`, `_fallback_response`, `enforce_length`, `egress_guard_service.py`.
  - **Colaterales:** C5-078 (`_build_pcc_fallback` ciego a fase; podría emitir $/imagen en `PHASE_2_HABEAS_DATA`; DIFERIDO).

### Posición anterior
**Phase:** BOT-BUILD-C29-075 (v10.74.0) — _canonical_top_price en ai_brain.py (precedencia SSOT: price numérico>0 → build_commercial_price recompute en try/except exception-safe + logger.exception sin PII → formatted_price → price string → precio → '') reemplaza 9 getter chains int-over-formatted; _ensure_soat_anchor idempotente (_SOAT_MENTION_RE \bsoat\b IGNORECASE; mención → retorno byte-idéntico; append solo si \$[\d.,]+\b y sin mención; PRICE_PACKAGE_ANCHOR SSOT). Orden literal C-29; C4 intacto; 8 pines P1-P7+P3b + mordidas M1'/M1''/M2/M5/M3/M4. Review externa F3.5 (sign-off P3b + RF-2) + F4.5-bis DIFF APTO D1-D9. Eval 876/876 Score 1.000.
**Status:** BUILD COMPLETE (v10.74.0):
  - **Objetivo:** cerrar C5-061 (💰 sin $ en rutas deterministas salvage/fallback por getter chains int-over-formatted en 9 sitios) + C5-065 (ancla SOAT duplicada visible por pre-check literal evadible).
  - **Implementación:** app/services/ai_brain.py — helper _canonical_top_price (recompute-first exception-safe, guard price>0) en 9 call sites (L1390, L1442, L2243, L2269, L2347, L2438, L2457, L2581, L3335) + _ensure_soat_anchor idempotente con _SOAT_MENTION_RE y PRICE_PACKAGE_ANCHOR.
  - **Pins:** tests/test_c29_salvage_price_soat_074.py P1-P7+P3b (8 pines). Mordidas: M1' formatted-first → P2 FAIL; M1'' sin guard price>0 → P7 FAIL; M2/M5 check débil → P3/P3b FAIL; M3 sin append → P4 FAIL; M4 inline reintroducida → P6 FAIL.
  - **Eval:** Score 1.000 ≥ 0.9 — DEPLOY AUTHORIZED ✅. 876/876 PASSED; collect-only 876 (871 tests/ + 5 scripts/).
  - **Review externa:** F3.5 (findings 1-4: sign-off P3b + RF-2 recompute-first/guard/nits) + F4.5-bis DIFF APTO (D1-D9 OK, SIN HALLAZGOS).
  - **Cambio acotado:** app/services/ai_brain.py + tests/test_c29_salvage_price_soat_074.py bajo orden literal C-29. Núcleos intactos: juan_pablo_personality, prompts.py, _fallback_response, enforce_length, egress_guard_service.py, whatsapp.py.
  - **Colaterales:** C5-077 (getter chain int-over-formatted en L2728, builder de contexto LLM; fuera de scope C-29).


### Evidencia determinista del fix (tool-loop budget)
- P1a-3LEG: bucle de 3 legs; TOOL REJECTION de calculate_credit_score → exención A′ preserva el turno de texto autoritativo (cap 90s excedido y permitido por ceiling 120s).
- P1b-4LEG: forced turn; el cap por ratio actúa SOLO si no hay exención; con rechazo de crédito el texto se emite dentro del ceiling.
- P2-PER-INNER-LOOP: log [PCC-BUDGET] por turno dentro del inner-loop (turn/total, elapsed, cap, ratio).
- P3-RATIO-075: límites del cap: 90s = 120s × 0.75 (antes 60s = 0.5 fijo).
- P5-LOG-ZSF: half-A aserta MODEL_TEXT esperado (turno de texto emitido; nacimiento correcto); verify_log lógico.
- P6-NO-CREDIT: sin rechazo de crédito → sin exención → cut por ratio normal + degradación.
- P7-ABSOLUTE-CEILING: exención limitada al ceiling absoluto 120s; más allá → cut/degradación (no se permiten turnos infinitos).

### C6 — Registro de cierre: credenciales, observabilidad y promoción (2026-12-14)
**Ticket:** BOT-DOCS-C6-CIERRE-001 (MEDIUM, DOC_SYNC). Solo documentación: sin bump de versión, sin hito nuevo, sin cambios en `app/`, `tests/`, workflows ni secretos. Versión vigente: `v10.78.37` / hito 81.

**Chequeo de alertas (ventana 2026-12-14T15:52Z → 2026-12-14T23:05Z):** sin disparos. Evidencia: `uptime_check/check_passed=1` en los 88 puntos de cada check (prod y beta, 3 ubicaciones); 0 series de `run.googleapis.com/request_count` con `response_code_class=5xx` (prod y beta); 0 series de `logging.googleapis.com/user/terminal_startup_failures`; `gcloud alpha monitoring alerts list` vacío. Las 4 políticas siguen `enabled`. Limitación: el histórico de incidentes cerrados no se expone por gcloud; la conclusión se deriva de las condiciones métricas de la ventana.

**INCIDENTE (según el ticket; lo no re-verificado se marca NO VERIFICADO):**
- SA `github-actions-deploy`; `gha-creds-*.json` presente en el zip fuente del **2026-07-19** (subida manual) — **NO VERIFICADO** en esta sesión.
- Objeto en `gs://run-sources-tiendalasmotos-us-central1/services/bot-tiendalasmotos/` — **NO VERIFICADO** (el bucket existe con 480 objetos; el objeto concreto de julio no se localizó).
- Claves del SA de deploy **VERIFICADAS** por audit log e inventario: `aaea7ffe…` (`github-actions-deploy`) creada 2026-02-24 y **revocada** el 2026-12-14T04:14:29Z; rotación a `bb7f6d3c…` creada 2026-12-14T04:01:49Z, USER_MANAGED, sin expiración; las 2 claves restantes del SA son SYSTEM_MANAGED (exp. 2027-04-02). El SA del incidente es `github-actions-deploy`, no `bot-admin`.
- Chequeo separado de `bot-admin@`: 5 claves vivas, 3 USER_MANAGED sin expiración (incluida `35023c6a…`, la de `key.json`) y 2 SYSTEM_MANAGED con expiración.
- Imagen de prod limpia (15 capas sin el archivo) — **NO VERIFICADO**.
- Zip borrado/ausente — **NO VERIFICADO** (no se localizó el objeto). Los audit logs de IAM **sí** están disponibles (Admin Activity, 400 d): muestran la revocación y la rotación. El ticket decía "sin delete logs activos" — **CORREGIDO**.

**Verificación de la clave local (solo `private_key_id`):** `key.json` (hoy `~/.gcloud-keys/tiendalasmotos-bot-admin-key.json`) declara `private_key_id=35023c6a5d39a84e3080e91fbf6f9ae4739094fb` y `client_email=bot-admin@tiendalasmotos.iam.gserviceaccount.com`. Esa ID **coincide con una clave USER_MANAGED viva**, creada `2026-05-06T01:59:00Z`, sin expiración (`9999-12-31`). **ESCALADO:** `key.json` es una clave viva; no se borró ni rotó en este ticket (stop condition). Inventario verificado: `de7dfcda…` (2026-02-02, sin exp.), `084f7f51…` (2026-05-06T01:58:23Z, sin exp.), `35023c6a…` (2026-05-06T01:59:00Z, sin exp.), `c118fb56…` (system, exp. 2027-04-02), `f70d48a8…` (system, exp. 2028-11-17).

**MITIGACIÓN:** guard fail-closed con 8 patrones en `.gcloudignore` y `.dockerignore` (`gha-creds-*.json`, `*creds*.json`, `key.json`, `deploy-key.json`, `*-service-account*.json`, `*service-account*.json`, `*.pem`, `*.key`); step `Guard — árbol fuente sin credenciales locales` antes de `google-github-actions/auth` en `deploy.yml` y `deploy-beta.yml`; commit `766f0de` (`BOT-SEC-IGNORE-GUARD-001`), ancestro de `origin/main`. Causa raíz sistemática: `google-github-actions/auth@v3` escribe `gha-creds-*.json` en `$GITHUB_WORKSPACE` antes de que `gcloud run deploy --source .` empaquete el árbol.

**OBSERVABILIDAD:** canal `9147667542869212726` (`Tobias email (alertas bot)`, `tobiasgaitan@gmail.com`) en estado `VERIFIED`. Uptime checks `bot-tiendalasmotos-prod-health-7vB7UgwHLI4` y `bot-tiendalasmotos-beta-health-SPhM8rPhUIs` (periodo 60 s, 3 ubicaciones, `/health`). 4 políticas `enabled`: `16210756706164914309` (arranque terminal), `4032405807642958955` (uptime prod), `5715020850726404734` (5xx > 5% prod/beta), `6362138398524533101` (uptime beta). Métrica de soporte: `logging.googleapis.com/user/terminal_startup_failures`. C5-N5: la parte de **detección** queda cerrada (alerta + métrica + marca terminal en `/health`); el residual de **auto-recuperación** sigue abierto (una instancia en terminal fail-closed requiere redeploy).

**RELEASE:** `origin/main` = `04caeda566986c18c57b0f3d164e494dd9d07504`; run `49327343269` → `success` (`2026-12-14T15:52:29Z`); revisión productiva `bot-tiendalasmotos-00492-njc` al 100 %; previa `bot-tiendalasmotos-00491-ldf`. `BOT-RELEASE-BETA-TO-MAIN-001` cerrado como **OBSOLETO**: el guard ya estaba en `origin/main` y desplegado; no se mergearon los 2 commits `origin/main..beta` (`b53061a`, `23d3ae5`). Evidencia: `.planning/releases/BOT-RELEASE-BETA-TO-MAIN-001-CLOSURE.md`.

**VENTANA HÍBRIDA:** `hybrid_routing_enabled=true` en `llm_runtime/global` con `updated_at=2026-08-24T18:26:37Z` hasta el apagado por PATCH el `2026-12-14` (~23:05Z); el deploy de prod del 15:52Z ocurrió con el flag en `true`. `qwen_enabled=false`. El runtime lee el flag con TTL de 30 s (`_HYBRID_FLAG_TTL_S=30.0`), por lo que el apagado surtió efecto sin reiniciar revisiones. Verificación post-apagado (30 s): prod y beta `healthy`, `readiness_phase=ready`, `hydration_stage=done`, `hydration_attempts=3`, `genai_client_ready=true`, `startup_terminal=false`, `memory_service_ready=true`.

**CORRECCIÓN DE REGISTRO:** el ticket de release partía de `base_main=c67ac22` y de config esperada `concurrencia 80 / timeout 300`; lo real fue `origin/main=04caeda` y `8 / 120`, porque `deploy.yml` no fija concurrencia ni timeout. `key.json` ya no está en el working tree (movido a `~/.gcloud-keys/…`). El zip fuente más reciente (`1797263574…zip`, 909 entradas) no contiene `gha-creds-*`, `key.json`, `*creds*`, `*-service-account*`, `*.pem`, `*.key` ni `.env`.

### C6 — Supersesión post-auditoría (2026-12-16)
**Ticket:** BOT-BUILD-C5-260-271-DOCSYNC-003 (HIGH, DOC_SYNC). Solo documentación: sin bump de versión, sin hito nuevo, sin tag. Versión vigente: `v10.78.41` / hito 86 intactos. Canal: append manual exacto + `f5 check` fail-closed; `append-milestone` crea hito sin bump y se descarta porque este ticket prohíbe hito nuevo (no por el bump); prohibidos `f5 certify`, `append-milestone` y `reconcile-hito` en este ticket.
**Supersesión:** el registro C6 del 2026-12-14 (bloques Incidente y Clave local) y el colateral C5-260 quedan superados por el borrado post-C6 del 2026-12-15 y el inventario 2026-12-16; no se reescribe el texto histórico. Las 3 user-managed sin expiración que siguen vivas (2 de bot-admin + 1 de deploy) conservan su deuda trackeada aparte; este ticket solo deja constancia documental, sin borrar ni rotar claves.
**Borrado (C5-271):** clave `35023c6a5d39a84e3080e91fbf6f9ae4739094fb` de `bot-admin@tiendalasmotos.iam.gserviceaccount.com` borrada el `2026-12-15T01:46:54Z`; audit log `insertId=h7x8y3d6cxb`, `DeleteServiceAccountKey`, principal `tobiasgaitan@gmail.com`, `from-script/True` (gcloud no interactivo). Ejecutor DSH: declaración de Tobias + `from-script/True`; sin transcript localizado no se afirma más; corroboración futura se appendea, nunca se reescribe.
**Inventario 2026-12-16 (C5-272):** `bot-admin@` 4 claves vivas (2 USER_MANAGED sin expiración: `de7dfcda…`, `084f7f51…`; 2 SYSTEM_MANAGED con expiración: `c118fb56…` exp. 2027-04-02, `f70d48a8…` exp. 2028-11-17). `github-actions-deploy@` 3 claves vivas (1 USER_MANAGED sin expiración: `bb7f6d3c…`; 2 SYSTEM_MANAGED con expiración exp. 2027-04-02). Total: 3 user-managed sin expiración.
**Clave local huérfana (C5-273):** `key.json` en el working tree ya no existe; el archivo con clave muerta es `~/.gcloud-keys/tiendalasmotos-bot-admin-key.json` (`private_key_id=35023c6a…`, clave borrada: no autentica, no se tocó). Consumidores locales detectados: `scripts/normalize_imagen_url.py:101-114` (`KEY_FILE` > `GOOGLE_APPLICATION_CREDENTIALS` > `../key.json`) y `tests/test_fix_e_firestore_parity_guard.py:36` (`ROOT/key.json`); ambos apuntan a `key.json` en raíz del repo, ausente; el riesgo real solo existe si `KEY_FILE`/`GOOGLE_APPLICATION_CREDENTIALS` apuntan al archivo de `~/.gcloud-keys/`; uso real **NO VERIFICADO**.
**Org policy (C5-274):** `constraints/iam.serviceAccountKeyExpiryHours` sin regla efectiva (describe solo `constraint` + `etag`); sin organización padre visible; política fijable a nivel proyecto; herencia externa **NO VERIFICADO**. La clave `bb7f6d3c…` se creó el `2026-12-14T04:01:49Z` con `valid_before_time.seconds=253402300799` (9999-12-31), audit log `insertId=12m4a59eekx4y` (evento de creación de clave, no de org policy).
**Rotación sin fail-closed (C5-277):** dos deletes fallidos el `2026-12-14T04:14:28Z` sobre claves SYSTEM_MANAGED de `github-actions-deploy@`: `insertId=ldf6a0e4o59n` → `5b3a9506…` y `insertId=hs9x6if1s54p3` → `1b80a8e4…`, ambos `status.code=5` ("does not exist"), sin efecto (las claves siguen vivas en el inventario).
**Forma (C5-253/C5-275/C5-276):** tokens propuestos verificados por probe de parseo antes de editar; se usan `PARCIAL` (C5-253) y `CERRADO — superado` (C5-260), que parsean idénticos en STATE/Maestro/ROADMAP (el fallback `PARCIALMENTE MITIGADO`/`CERRADO` parsea igual y queda declarado, no usado). `State.Next` corregido (C5-275) y nota M4-003 añadida (C5-276). Numeración: los ids 265–270 del ledger vivo pertenecen al gate del hito 86; las propuestas previas 265–272 del Auditor quedan retiradas por colisión; 271–272 se reasignan y 273–277 son nuevos. **NO VERIFICADO:** ejecutor DSH (más allá de la declaración + `from-script/True`), uso real de consumidores de `key.json`, objeto de julio en `run-sources`, herencia externa de org policy, coordinación de rotación de `bb7f6d3c…`.

**Ratificación (C5-278/C5-279):** ticket `BOT-BUILD-C5-278-279-PIN-RATIFY-001` (plan F3 `BOT-PLAN-C5-278-PIN-RATIFY-001`), solo documentación + pin; sin bump, sin hito nuevo, sin tag; `v10.78.41` / hito 86 intactos.
**Ratificación del pin (C5-278):** el mantenimiento de 2 líneas en `tests/test_f5_ledger_sync.py` (`governed == 42`→`49` y `"42 gobernados, 42 sincronizados"`→`"49 gobernados, 49 sincronizados"`, commit `186dd48`) queda ratificado por diseño: el pin es un snapshot exacto del repo real y actualizarlo preserva la única cobertura del ledger físico; el rollback habría dejado el eval en 1 failed. Evidencia F4.5: `f5 check` 49/49/0 (19 avisos), pytest del ledger 25 passed, eval 1928 passed + 1 skipped, Score 1.000, Δ denominador 0, subsecuencia 0 fallos, sin tag ni push. Causa raíz: la lista de archivos editables del plan F3/F4 omitió `tests/test_f5_ledger_sync.py`; gap de diseño compartido PLANNER/Auditor, no del BUILDER. Identificador canónico: commit `186dd48`.
**Protocolo del snapshot (C5-279):** toda alta legítima de un id gobernado (bullet en `### Colaterales abiertos` de STATE + ventana `### C5 nuevos (A–B)` en Maestro/ROADMAP) obliga, en el mismo commit y bajo F4: (1) actualizar `assert len(report.governed) == N` y el texto `"N gobernados, N sincronizados"`; (2) verificar `f5 check` con N/N/0 y los avisos esperados; (3) pytest del ledger y eval verdes; (4) declarar la aritmética `N_previo + altas` en el ticket. Dueño: BUILDER. Verificación: revisor externo F4.5 revisa el diff del pin (solo las 2 líneas de conteo/texto; ninguna otra aserción relajada); el Auditor dictamina sobre el concepto externo antes de F5. Alternativas descartadas: `>=` (umbral muerto), pin derivado del propio ledger (tautología), lista exacta de ids (misma fragilidad, más ruido), eliminar el pin (pierde la única cobertura del repo real). El gate excluye del conteo gobernado los bullets con token de estado DESCARTADO (evidencia: C5-247 excluido); la aritmética declarada es N = gobernados_previos + altas_gobernadas - exclusiones; prohibido asumir la regla sin probe. Primera aplicación: ventana 278–279, N=51.
**Mapping O5:** la tarea superior de ROADMAP usa el alias `BOT-BUILD-CREDENCIALES-DOCSYNC-003` para no incluir ids C5 en su texto; el id real es `BOT-BUILD-C5-260-271-DOCSYNC-003` (commit `186dd48`, bloque C6 de STATE/Maestro/ROADMAP). El alias es solo una etiqueta de la tarea superior; el id real es canónico en el ledger y en el commit. Interpretación ratificada: O5 se cumple con alias + mapping explícito; no exige el id literal en la tarea superior.
**Graphify (C5-280):** ticket `BOT-PLAN-C5-280-GRAPHIFY-001` (LOW herramienta/infra, REGRESSION_ANALYSIS). Evidencia física: graphify 0.9.111 no parsea `.dsh/presets/tienda-agent-presets/cordis.patch.yml` (tracked; último cambio `ae47c2f50ad9707ca5d272bd51820589b9497f65`, 2026-12-14, ancestro de `186dd48` y `1a354b4`); el hook no versionado `.git/hooks/post-commit`: _rebuild_code devuelve True/False (no None); la inconsistencia está en el hook al reutilizar **_summary en el segundo emit: GRAPHIFY_REBUILD_FAILED sale con ok:true si _ok fue True. Output físico del hook **NO VERIFICADO** (no persistido; consta en transcript). Arreglo (a): patrón exacto en `.graphifyignore` (config, cero código; efecto en el grafo **NO VERIFICADO** hasta ejecución autorizada). Señal (b): queda ABIERTO, parked `BOT-PLAN-C5-280-SIGNAL-002` (HIGH, herramienta/infra): semántica `ok:false`/evento coherente + persistencia del output físico; requiere plan F2/F3/F4 separado; hook intacto. Aritmética del pin: 51 gobernados + 1 alta gobernada − 0 exclusiones = 52; protocolo C5-279 aplicado en el mismo commit (líneas 402/406 de `tests/test_f5_ledger_sync.py`).

### C6 — IAM/ADC/docs/rules (2026-12-21)
**Ticket:** BOT-DOCS-C6-IAM-001 (MEDIUM, DOC_SYNC). Solo documentación: sin bump de versión, sin hito nuevo, sin tag; `v10.78.41` / hito 86 intactos. Base `beta = 1f3c435`; `fix/bot-sec-docs-priv-impl-001` no se usa ni se mergea; sin push a `main` ni deploy de prod.
**INCIDENTE (credenciales):** la clave `35023c6a…` de `bot-admin@` viajó en el zip fuente del `2026-05-10` y quedó expuesta 218 días; revocada el `2026-12-15T01:46:54Z` (`insertId=h7x8y3d6cxb`, `from-script/True`; C5-271). Los 145 zips con `gha-creds-*` son todos de `aaea7ffe…` (revocada el `2026-12-14T04:14:29Z`). Uso de la clave **NO VERIFICABLE** por Data Access logs apagados. Mitigación: guard `766f0de` (BOT-SEC-IGNORE-GUARD-001) y 8 patrones en `.gcloudignore`/`.dockerignore`. Conteo de zips y días de exposición **NO VERIFICADOS** en esta sesión (dato del ticket).
**IAM:** plan `BOT-IAM-LEAST-PRIV-001`; SAs `bot-runtime-prod@` y `bot-runtime-beta@`; custom roles `botVertexInvoke`, `botFirestoreData`, `botAuditWriter`, `botStorageDocuments` (verificados con `gcloud iam roles describe`); `secretAccessor` acotado a 6 secretos (`FIREBASE_CREDENTIALS`, `OPENROUTER_API_KEY`, `QWEN_BASE_URL`, `QWEN_OMNI_API_KEY`, `QWEN_TURBO_API_KEY`, `WHATSAPP_TOKEN`; verificado por recurso); binding `botAuditWriter` al dataset `audit_logs` (verificado) y `botStorageDocuments` al bucket `tiendalasmotos-documents` (verificado); `serviceAccountUser` acotado para CI (`github-actions-deploy@`, `bot-deployer@`, `firebase-adminsdk-xsbbd@`; verificado); beta migrada y prod migrada (revisión `00495-qpg`, merge `9159204`); Audit Logs de Secret Manager y GCS habilitados.
**ADC:** commit `1f3c435` (Fase 4); beta rev `00573-x9h`; prod rev `00495-qpg` (merge `9159204`, 100 % tráfico, SA `bot-runtime-prod@`); cero lecturas de `FIREBASE_CREDENTIALS` por `bot-runtime-prod@` tras el deploy (Data Access); soak prod 72 h hasta `2026-12-24T15:22Z` (`aut_29932b180001ZPhVbdBg4IPDUL` health 30 m, `aut_29932b184001SB5IH87pmAyA3w` logs 2 h); rollback pin a `00494-d4p`; `de7dfcda…`/`FIREBASE_CREDENTIALS` vivos hasta el soak; `bot-admin@` conserva 4 roles y ACL como respaldo (sin revocar claves ni roles).
**DOCS PRIVADOS:** hallazgo 0 objetos/0 URLs; rama bot `4d64bf1` (upload privado, `documentos/{uuid}`, registro en Firestore, `doc_cedula_id`/`doc_recibo_gas_id`); panel local (gateway streaming, auditoría fail-closed, denies); pendiente release coordinado.
**REGLAS:** panel `9e2162f` desplegado; ruleset `84be8566-2de4-4ea8-8f08-5771be549379`; Hosting release `1797647348803000`; SSR `ssrtiendalasmotos-00580-fin` (revisión verificada); `prospectos` con `create=false` y permisos por rol activo; `submitLead` con allowlist; preflight 3 admins activos; modal UI **NO VERIFICADO** por rate-limit de Auth. IDs de panel/ruleset/Hosting **NO VERIFICADOS** en esta sesión (dato del ticket).

### C6 — Docs privados, bucket, role shrink, WIF y legacy (2026-12-25)
**Ticket:** BOT-DOCS-C6-IAM-002 (MEDIUM, DOC_SYNC). Solo documentación + pin de gobernados: sin bump, sin hito nuevo, sin tag; `v10.78.41` / hito 86 intactos; sin cambios en `app/`, workflows, buckets, roles, claves, secretos ni C4. Este push beta/main produce el **segundo deploy verde WIF por ambiente** (gate de 2 deploys); `GCP_CREDENTIALS` y `bb7f6d3c…` siguen vivos en este ticket (sin borrar ni revocar).
**DOCS PRIVADOS:** bot `4d64bf1` integrado (`386c222`, `d0696e6`, `10ee108`; merge a main `30c5094`); panel `3bcd515`/`a2e6aaa`; revisiones beta `00576-00577`, prod `00496-00497`; eval 1942 físico / 1941 passed / 1 skipped / Score 1.000; sin `doc_*_url`; **smoke autenticado del gateway PENDIENTE** (C5-281 PARCIAL).
**BUCKET:** `tiendalasmotos-documents` y `tiendalasmotos-documents-beta` con UBLA y PAP `enforced`; `STORAGE_BUCKET` fijado por ambiente en workflows (commit `8790f7c` en beta / merge `bf380a8` a main); 0 cruce entre SAs de runtime (C5-286 CERRADO).
**ROLE SHRINK:** el custom role `botStorageDocuments` quedó solo en `storage.buckets.get` + `storage.objects.create`; pruebas negativas 403 y positivas OK; owner humano sin `storage.objects.get` tras UBLA (break-glass explícito pendiente, C5-297).
**WIF:** pool `github-actions` y provider `github-actions-provider` (issuer GitHub, condición repo `tobiasgaitan/Bot-TiendaLasMotos`); SAs `bot-ci-beta@` (binding acotado a `refs/heads/beta`) y `bot-ci-prod@` (`refs/heads/main`), sin claves; roles acotados por ambiente (`cloudbuild.builds.editor`, `serviceusage.serviceUsageConsumer`, custom `botCISourceList` solo `storage.buckets.list`, `run.developer` solo en su servicio, `iam.serviceAccountUser` solo en su runtime SA, `artifactregistry.writer` en `cloud-run-source-deploy`, `storage.objectAdmin` + `legacyBucketReader` en el bucket de fuentes); runs WIF `51707625905` (beta) y `51708950221` (prod) verdes; eliminados pre-flight de `WHATSAPP_TOKEN` y Make Service Public.
**LEGACY (BOT-IAM-LEGACY-EXEC-001):** `admin-firestore@` — `roles/owner` removido y SA deshabilitada, en cuarentena hasta 2027-01-07 (`aut_2ab25fceb0012BgnuesjHemu3H`); `bot-deployer@` — 7 roles de proyecto removidos y SA deshabilitada, en cuarentena hasta 2026-12-31 (`aut_2ab25fcf0001uXXWopTuTynB6a`); 0 uso en 90 días (Admin Activity y Data Access en storage/secret); **sin claves ni SAs borradas** (`78a734a9…`/`c66484f5…` siguen presentes e inactivas por SA deshabilitada).
**CORRECCIONES:** `firebase-adminsdk-xsbbd@` tiene **9 claves user-managed** (no 10; +2 SYSTEM_MANAGED); `f2ae2a53…` activa es la usada por el CI del panel (`FIREBASE_SERVICE_ACCOUNT_KEY`; repo `tobiasgaitan/TiendaLasMotos`, workflows `deploy-prod.yml`/`deploy-beta.yml`); **datos de Firestore Data Access no disponibles** (sin DATA_READ/DATA_WRITE de datastore: el uso de datos no es verificable por logs actuales); **desviación:** force-push previo en beta en un commit de docs — queda registrado; este ticket no usa force-push.
**Forma/pin (C5-279):** probe de parseo previo a la edición: el token `CUARENTENA` clasifica `DESCONOCIDO`; se usa `ABIERTO` + texto «en cuarentena» en STATE/Maestro para C5-293/C5-296, `PARCIAL` para C5-281 y `CERRADO` para C5-286, idénticos en los tres documentos. Aritmética: **64 gobernados previos + 5 altas (C5-293–297) − 0 exclusiones = 69**; los cambios de estado de C5-281/C5-286 (ya gobernados) no alteran el conteo. Pin actualizado en `tests/test_f5_ledger_sync.py` (solo las 2 líneas de conteo/texto).

### C6 — Cierres IAM post 25-dic: WIF, panel, Lote 1, cuarentenas, guardrails y retiros (2026-12-26)
**Ticket:** BOT-DOCS-C6-IAM-003 (MEDIUM, DOC_SYNC). Solo documentación + pin de gobernados: sin bump, sin hito, sin tag; `v10.78.41` / hito 86 intactos; sin cambios en `app/`, workflows, IAM, claves, buckets ni C4 en este ticket; sin force-push.
**WIF CERRADO (BOT-IAM-CI-WIF-CLOSE-001):** `GCP_CREDENTIALS` borrado de GitHub; clave `bb7f6d3c…` revocada (0 USER_MANAGED; quedan 2 SYSTEM_MANAGED); retirados de `github-actions-deploy@` los 6 roles de proyecto (`artifactregistry.admin`, `cloudbuild.builds.editor`, `iam.serviceAccountUser`, `run.admin`, `serviceusage.serviceUsageConsumer`, `storage.admin`) y el `serviceAccountUser` sobre `bot-runtime-prod@`/`beta@`; SA `disabled` (borrado tras 30 días); re-run WIF beta `51714862507` attempt 2 verde sin la clave ni el secret.
**CI DEL PANEL EN WIF (BOT-IAM-PANEL-CI-WIF-001):** provider `github-actions-panel-provider`; `bot-ci-panel-beta@`/`bot-ci-panel-prod@`; workflows `deploy-beta.yml`/`deploy-prod.yml` sin `FIREBASE_SERVICE_ACCOUNT_KEY` (corte `c435fdf`, `2026-12-25T16:37Z`); secreto borrado; runs verdes por ambiente.
**RUNTIMES DEL PANEL:** `bot-panel-runtime-beta@`/`bot-panel-runtime-prod@`; `botFirestoreData`, `botPanelDocsRead` condicionado y 3 secretos; `botPanelAuthSession` + `serviceUsageConsumer`; login admin y smoke autenticado del gateway OK.
**LOTE 1 FUNCIONES:** 4 SAs (incluye `bot-panel-fn-sendinvitation@`), `bot-panel-invoker@`, Scheduler con OIDC nuevo; runs y smokes OK.
**CUARENTENAS:** `admin-firestore@` hasta 2027-01-07 (`aut_2ab25fceb0012BgnuesjHemu3H`), `bot-deployer@` hasta 2026-12-31 (`aut_2ab25fcf0001uXXWopTuTynB6a`), `firebase-adminsdk-xsbbd@` hasta 2027-01-09 (`aut_2b35b91d2001G5b1HQtLMwFK1u`; roles amplios retirados, SA `disabled`, quedan 9 claves user-managed + 2 roles `firebase.sdkAdminServiceAgent`/`firebaseappcheck.admin`); claves y SAs NO borradas.
**BUCKET:** break-glass owner `objectViewer` con condición `documentos/`; legacy retirado de los 2 buckets; run-sources legacy retirado; UBLA/PAP intactos.
**BOT-BUILD@:** SA sin claves user-managed (única clave observada `d0928c40…`, SYSTEM_MANAGED, exp. 2028-12-24); 4 builds verdes (2 por ambiente); bucket de fuentes y AR acotados; Cloud Build default conserva 4 roles porque Firebase CLI no permite fijar build SA (C5-295; riesgo residual).
**GUARDRAILS (BOT-IAM-KEY-GUARDRAILS-001):** métrica `sa_user_managed_key_attempts` y alert policy `15931436938521329364` (canal email `9147667542869212726`) creadas y `enabled`; org policy de creación/subida de claves BLOQUEADA: `owner` no incluye `orgpolicy.policy.set`, `roles/orgpolicy.policyAdmin` no es otorgable a nivel proyecto ni elegible para rol custom y no hay organización padre (C5-274 PARCIAL, C5-298 ABIERTO).
**RETIROS:** `tiendalasmotos-web` y `tiendalasmotos-bot-beta` congelados, observación 7 d (`aut_2adcdd65f0013FhQfsesJNHmI3`, `aut_2add1bab000125RIHTYaYueNDB`), borrado pendiente ~2027-01-01; 3 workloads externos con owner Tienda-las-motos/Jorge Guzman pendientes de signoff.
**LECCIONES:** Firebase CLI reescribió invoker/OIDC tras el deploy (verificar siempre después); el runtime SA nuevo necesitó permisos de Auth para `createSessionCookie`.
**Forma/pin (C5-279):** probe de parseo previo: `CUARENTENA` y `EN CUARENTENA` clasifican `DESCONOCIDO`; se usa `ABIERTO` + texto «en cuarentena» para C5-294, `PARCIAL` para C5-274, `CERRADO` para C5-281/C5-297, idénticos en los tres documentos. Aritmética: **69 gobernados previos + 1 alta (C5-298) − 0 exclusiones = 70**. Pin actualizado en `tests/test_f5_ledger_sync.py` (solo las 2 líneas de conteo/texto).
**Forma/pin C5-299:** 70 gobernados previos + 1 alta gobernada (C5-299) − 0 exclusiones = 71; ventana nueva `### C5 nuevos (299–299)` en Maestro/ROADMAP; pin actualizado en `tests/test_f5_ledger_sync.py` (solo las 2 líneas de conteo/texto).

### Colaterales abiertos
- **C5-253** (LOW documental, PARCIAL): título/versión del header actualizados a `v10.78.41` por el hito 86; la narrativa parentética con `v10.78.34` y la línea `Estado: … v10.78.23 PUSH 2026-08-25` siguen stale; versión vigente `v10.78.41`. Pendiente decidir si se corrige ese bloque (sin bump en este ticket).
- **C5-254** (LOW, ABIERTO): refs `origin/*` stale y uso de `ls-remote`; verificar antes de comparar ramas.
- **C5-255** (MEDIUM, ABIERTO): sin namespacing de entorno; beta y prod escriben las mismas colecciones de Firestore.
- **C5-256** (MEDIUM, ABIERTO): deriva config prod vs workflow: `8/120`, 14 env vars, sin Langfuse antes del deploy; `deploy.yml` no fija concurrencia ni timeout.
- **C5-257** (LOW, ABIERTO): tag `v10.76.8` ausente y checkpoints lightweight (no anotados).
- **C5-258** (MEDIUM, ABIERTO): pipeline de prod sin ejercerse de julio a diciembre; revisiones manuales sin trazabilidad.
- **C5-259** (MEDIUM, ABIERTO): roles amplios del SA de deploy (`github-actions-deploy`).
- **C5-260** (SEGURIDAD, CERRADO — superado): el inventario del 2026-12-14 (5 claves vivas; 3 user-managed sin expiración, incluida la de `key.json` `35023c6a…`; 2 system-managed con expiración) quedó superado por el borrado del 2026-12-15 y el inventario del 2026-12-16 (bot-admin 4 claves con 2 user-managed sin expiración; deploy 3 claves con 1); `key.json` huérfano. Detalle y supersesión en el bloque C6 — Supersesión post-auditoría.
- **C5-261** (LOW, ABIERTO): bucket `run-sources-tiendalasmotos-us-central1` sin lifecycle y 480 objetos (zips).
- **C5-262** (LOW, ABIERTO): `beta` tiene v10.78.37 (2 commits docs/harness) sin promover a `main`.
- **C5-263** (LOW, ABIERTO): schedule de triage con `gcloud` no creado.
- **C5-264** (LOW, ABIERTO): verificaciones de observabilidad pendientes (filtro de logs y drill de canal).
- **BOT-PLAN-HARNESS-CAVEMAN-PROXY-002 (parked):** evaluar @lornatang/dsh-caveman para compresión de tool-results y ahorro de ~42.9% en tokens de entrada. Prerequisitos: DSH rc.2 probado, perfil desechable, telemetría off, verificación de fuga cavecrew-*. Riesgos: C5-HARNESS-009/010/011.
- **C5-052:** greeting whitespace-only en `_build_canonical_paso1_caption` (preexistente, ruta `str(user_name or "").strip()`); evaluar normalización.
- **C5-037:** CERRADO EN VIVO 2026-08-12 (v10.71.0) — backstop PRICE-LOCK v2; prueba en vivo ✅ 6:24 p.m.: precio $8.329.000 visible + imagen + Ficha + cierre (escenario "moto automática a crédito").
- **C5-060:** text-only path PASO 1 con crédito (URL-Lock reject sin sustituto) decapita $ en _send_whatsapp_message :2782 sin wrapper. Diferido.
- **C5-061:** CERRADO (v10.74.0) — getter chains de ai_brain.py preferían price (int) sobre formatted_price en 9 sitios (redefinido 7→9 con evidencia física: L1390, L1442, L2243, L2269, L2347, L2438, L2457, L2581, L3335) → 💰 sin $ en rutas deterministas. Cerrado vía _canonical_top_price (recompute-first + guard price>0) bajo orden literal C-29.
- **C5-062:** CERRADO — espejo STATE/ROADMAP de v10.70.0 y tags faltantes curados en este WARP-SYNC (tag retroactivo v10.70.0 en 3f41148 + v10.71.0).
- **C5-063:** sin log del caption pre-coerción verbatim (forense de egreso ciego al contenido). Diferido; R3 mitiga con reason de T3.
- **C5-064:** CERRADO (v10.73.0) — _price_lock_failure_reason emite anchor_merged_but_truncated cuando el merge existió pero se perdió post-coerción; no_compact_anchor solo sin merge posible. Verificado por mordida P20 + log en vivo.
- **C5-065:** CERRADO (v10.74.0) — ancla SOAT duplicada visible por pre-check literal case-sensitive evadible. Cerrado vía _SOAT_MENTION_RE (\bsoat\b IGNORECASE) idempotente bajo orden literal C-29; contrato P3b pineado (sign-off Finding 1).
- **C5-066:** otel trace_exporter ERROR "Failed to export span batch"; sin impacto de negocio. Incluir en monitoreo Beta. Diferido.
- **C5-050 + C5-039:** CERRADO EN VIVO 2026-08-14 (v10.72.0) — cliente genai por-request reemplazado por singleton compartido + warm-up anti-zombie; verificación en vivo 02:50Z: 0×429, /health sano.
- **C5-067** (LOW): ROADMAP.md aún lista colaterales de PRICE-LOCK-037 sin C5-065/C5-066 (micro-deriva documental). Diferido.
- **C5-068** (LOW): identidad git local sin configurar — commits autoralizados con hostname (tobiasgaitangallego@MacBook-Air-de-Tobias.local); configurar user.name/user.email.
- **C5-069** (CERRADO, v10.78.35): warm-up GenAI sin retry → 503 permanente hasta restart. Cerrado por `BOT-BUILD-C5-069-GENAI-WARMUP-RETRY-001`; commit de código `3fdb8132a7b7dc1c4d0b37eb83c81dc7a16c6e4e`; commit de certificación `5260258f7159d72fc50df1c018d02e12ad1c18cb`; tag `v10.78.35`. Implementación: retry acotado N=3 (presupuesto 30s por intento, drenaje acotado 5s, backoff 1s/3s con jitter ×U(0.5,1.5)); peor caso de la franja GenAI 111.0s; fail-closed conservado (`genai_client_ready` antes de `catalog_ready`); `/health` con claves aditivas (`readiness_phase`, `genai_warmup_attempts`, `genai_warmup_exhausted`, `genai_last_error_class`, `genai_warmup_elapsed_s`). Evidencia: pytest 1858 passed ×2; colección física 1858 = 1797 tests/ + 61 scripts/; `npx agent-cli eval` Score 1.000; F3.5 y F4.5 sin CRITICAL; push `7148eff..5260258`; deploy run `49185806389` success; Beta live PASS (`HTTP 200`, `status` healthy, `readiness_phase` ready, `genai_warmup_attempts` 1, `genai_warmup_exhausted` false). NO VERIFICADO en vivo: el camino de reintento (solo se ejerció el camino feliz del intento 1; los reintentos están cubiertos por pines unitarios).
- **C5-070** (LOW): typo legacy de proyecto en audio ("tiendali_las_motos") preexistente; sin regresión con R2. Diferido.
- **C5-071** (LOW): alertas/dashboards GCP que filtren por el tag viejo [GEMINI 429 FORENSIC] requieren update manual (0 refs en repo; análogo a C5-053).
- **C5-072** (LOW): acoplamiento implícito test_audio_regression ↔ fixture isolate_genai_shared_clients (documentado; sin acción).
- **C5-073** (LOW): warm-up hardcodea project="tiendalasmotos" mientras audio resuelve vía env/ADC; divergencia = 1 creación extra de cliente en primer uso de audio (no regresión).
- **C5-074:** CERRADO EN VIVO (v10.73.0) — Rescue T3 _price_lock_rescue_top4 + pines P17-P22 (P22 greeting-filter determinista). Prueba en vivo 2026-08-14 12:06 p.m. GMT-5 (Beta run #466): $8.329.000 visible post-coerción, rescue T3 operando, 0×429.
- **C5-075** (LOW): prefijo '💰 Precio:' duplicado en saludo no-canónico que ya lo contiene — cosmético, fuera de scope, documentado en P22.
- **C5-076** (LOW): Rescue T3 price-only sin nombre de modelo en el texto. Detección: prueba en vivo v10.73.0, turno 2026-08-14 12:06 p.m. GMT-5 (escenario "Hola, quiero una moto automática a crédito"): _FICHA_MODEL_RE no matcheó y _price_lock_rescue_top4 inyectó solo la línea "💰 Precio: $8.329.000 (incluye SOAT, Matrícula, y trámites)" (caso COND-1 price-only del build 074); la imagen llegó vía CANON-015 pero el caption no nombra la moto ni lleva "Ficha Tecnica: <modelo>". PASO 1 pide información detallada + imagen + precio; el texto cumple precio pero omite el detalle del modelo. Impacto cosmético-comercial; sin pérdida de $ ni regresión. Adyacentes: C5-075 (prefijo 💰 duplicado), familia C5-060/C5-064. Estado propuesto: DIFERIDO (cola P5 de colaterales). Evidencia física: captura WhatsApp 12:06 p.m. (caption sin modelo + imagen Victory New Life) + commit 46f3a94 (v10.73.0) en origin/beta.
- **C5-077** (LOW): getter chain int-over-formatted en L2728 (builder de contexto LLM, callback search_catalog) — mismo anti-patrón de C5-061 alimentando contexto del modelo, no la línea 💰 de egreso. Fuera de scope C-29 y fuera del universo vigilado de P6. Diferido.
- **C5-078** (LOW): `_build_pcc_fallback` en `ai_brain.py` es ciego a fase: si se activa durante `PHASE_2_HABEAS_DATA` post-habeas con identidad pendiente, puede emitir una respuesta con $/imagen, violando la instrucción de fase. Mitigado por el bypass estrecho de PCC-076 en `agentic_loop_service.py` para respuestas de recolección de identidad, pero el fallback en sí no fue modificado (requeriría orden literal C4). Diferido; monitorear en Beta.
- **C5-080** (CLOSED EN VIVO, v10.75.0): hot reload manual de `<REGLA_DE_CIERRE_DE_FASE>` en Firestore `configuracion/juan_pablo_personality` aplicado en producción. Cerrado bajo orden literal C-31 con injerto verbatim en `app/core/prompts.py` + `app/core/personality.json` y re-sync por `scripts/sync_full_prompt.py`. Evidencia archivada: `scripts/evidence/fix_e_prompt_sync_20260815T150101Z.json` (`parity_byte_exact=true`).
- **C5-083** (CLOSED, v10.75.0): deriva no autorizada repo↔Firestore causada por el hot reload de C5-080: ventana de mutación 2026-08-15 03:30→05:25 UTC, remote sha `d719107b…`, local sha `bce83315…`; el remoto revirtió silenciosamente la regla de consentimiento confirmado y el gas-gate de rutas R2–R4. Resuelto por canonicalización repo→Firestore tras gate D4; eval 881/881. Pendiente operacional: `POST /api/admin/refresh-config` en Beta para invalidar caché de instancias calientes.
- **C5-045:** gate F5 debe exigir explícitamente 0 failed en stdout antes del push (exit-code del deploy-gate no basta).
- **C5-046:** flaky tests/test_regression_203.py::test_raider_125_helper_path_414444.
- **C5-047:** pregunta de identidad "¿con quién tengo el gusto?" fuera de orden en PASO 1 con crédito.
- **C5-058:** perímetro M4-003 del Maestro decía 817+5=822; CURADO en este WARP-SYNC a 824+5=829.
- **C5-059:** snapshot KB Documento Maestro.docx queda desactualizado tras este WARP-SYNC (header F5 + perímetro); realinear en el próximo hito documental (gobernanza C5-054: el repo vivo prevalece).
- **C5-053:** alertas externas por eliminación del tag `[GEMINI ERROR MESSAGE]` en Fix-B (0 referencias restantes en repo; no verificables, observación pasiva).
- **C5-028:** enriquecer _build_pcc_fallback con summary del catálogo.
- **C5-031 (H4):** revisar GEMINI_CALL_TIMEOUT_S (18s → Turn 1 TimeoutError en frío).
- **C-21:** flag canonical=False.
- **C5-033 (C-24):** compuerta paso_1_completed en _determine_funnel_phase (diferida).
- **C5-034 (L1):** call site :1689 (_create_tools, log-only) no consume fase congelada → inconsistencia cosmética de log vs tag Langfuse.
- **C5-035 (L4):** edge case fc múltiples simultáneos (handoff + search_catalog) y condición T1; también cubre exposición extra de trigger_human_handoff en ventana T1 (inerte sin rama de ejecución).
- **C5-036 (F3):** interacción T1 con max_turns=3 — dos desobediencias (re-search + crédito) pueden consumir el budget antes del texto final → _build_pcc_fallback. Trade-off acotado; evaluar bump a 4 como tarea propia.
- **C5-042 / C5-043:** registrados (BOT-BUILD-TOOLLOOP-025).
- **C5-049:** paridad judge vs router — el juez no acota a post-reset (docstring soft-claimed); evaluar espejar frontier o añadir pins dedicados.
- **C5-128** (LOW): formatter de logging del `hybrid_router.py` emite `KeyError: trace_id` en registros de info/warning; registros ZSF estructurados funcionan, solo el pretty-print se rompe. Cosmético, no funcional. Diferido.
- **C5-129** (LOW): el facade se cachea en `_SHARED_LLM_CLIENTS` por key; el flip del flag solo afecta a nuevas construcciones de facade. En producción el efecto operacional es post-TTL de 30s o post-redeploy de instancias Cloud Run. Nota operativa F5: tras flip ejecutar `reset_shared_llm_clients` o redeployar beta; documentado en suite `tests/test_hybrid_router_flag_factory.py::TestFlagAndFailClosed::test_hot_rollback_true_to_false`.
- **C5-130** (LOW/MEDIUM): `_HybridAioNamespace` no exponía `aio.chats.create`, que es la superficie productiva usada por `ai_brain.py:2204`. Solucionado en BOT-BUILD-HYBRID-CHATS-FIX-096: `HybridAioChat` subclase de `DualProviderChat` con `send_message` (y alias `send_message_async`), ruteo híbrido, backstop doble y micro-fix del extractor para soportar `str` y `types.Part` sueltos. Tests en `tests/test_hybrid_router_chats.py`.
- **C5-143** (CLOSED, v10.78.0): backstop determinista del HybridLLMRouter acotado a contexto MATRIZ para no interferir con PASO 2. Implementación en `app/services/hybrid_llm_router.py` (`_is_matrix_context`), 18 pines en `tests/test_hybrid_router_backstop_matrix_context.py`, escenario `paso2_cuota` en corpus. Eval 971/971; fix desplegado en beta (revisión `00499-mqd`).
- **C5-147** (REGISTRADO, v10.78.0): varianza de modelo en simulación ciega de PASO 2 — live run `paso2-fix-20260825-1038` reportó ROJO por "egreso no contiene cuota/simulación de crédito" (el modelo no invocó `calculate_credit_score`). Clasificado como varianza de modelo, no como fallo del fix 100; el backstop MATRIZ permanece inerte en PASO 2. Seguimiento en ventana F4.5.
- ~~**C5-041:** CERRADO — minScale=1 físico en Cloud Run confirmado en revisión 00447; header de consola stale (cosmético).~~
- **C5-212 (OBSERVABILIDAD / LOW):** `_pipeline_egress` no propaga `turn_id` por la ruta unificada `_process_and_send_egress_message`. En ruta normal, `_send_whatsapp_image` recibe `turn_id=None`; `[PRICE-LOCK] turn_id=N/A` / `[PRICE-LOCK]` sin correlación. `PHASE_GATE`, `needs_inject`, `_competitor_pivot_context.trace_id` no cubren esta ruta. Registrado; no corregido por hito68.
- **C5-213 (INFRA / LOW):** warnings del hook post-commit `.git/hooks/post-commit` (graphify). Hook verificado: imprime `[graphify hook] N file(s) changed - rebuilding graph...`, y en error `[graphify hook] Rebuild failed: <exc>` + `sys.exit(1)`. Payload exacto de warnings del commit `5bc8d65` no está persistido en repo. No reconstruir graphify ni modificar hook sin orden. Referencia frescura `[STALE-GRAPHIFY]`. Estado: REGISTRADO (pendiente de output físico del hook); no declarar `Rebuild failed` si no hubo mensaje.
- **C5-214 (F5 / HIGH; IMPLEMENTADO + verificado, orden literal F5/Push):** `f5_doc_sync.py` añade `append-milestone` + `reconcile-hito`. `append-milestone` inserta hito `last_hito+1` + matriz + STATE + ROADMAP a versión actual sin bump; sin `version_policy=next`. `reconcile-hito` completa artifacts parciales + repara solo token de versión accidental + artifacts ausentes con `proof_ref`, `from/to`, match exacto + token único; no reescribe hitos `1..N`. `State.Next` al próximo pendiente; rechaza hito recién añadido + versión anterior. `noop_already_documented` no eval. Journal `.f5_transaction.json` + `.f5tmp` + `.f5bak`; `.f5tmp` orphan recovery; `recover_pending_transaction` al inicio de todo comando F5; `_transactional_write` + `_write_journal_atomic`; backups; `os.replace`; rollback `original_exists`; `committed`; `_verify_written_changes` + `postcheck` antes `committed`. F5 `apply_certify`, `apply_reconcile`, `apply_backfill`, `apply_append_milestone`, `apply_reconcile_hito` usan `_transactional_write`. Fail-closed conflict/partial/desync/denominator; no `sed`, no `sed /g`, no replace global; no `_atomic_write` call sites. `tests/test_f5_append_milestone.py`. Full eval físico actual `1591`; **documental denominador permanece 1564**; no hito69, no bump `v10.78.27`, no `f5 certify`, no rewriting `v10.78.26`. Bash 3.2 OK.

- **C5-225 (P3, cosmético; pendiente):** Graphify comunidades stale. El hook emite ``community set changed since labeling (0 saved labels, 811 communities now; renamed 10 community(ies) by their hub). Run `graphify label` to refresh names with the LLM.``; etiquetas de comunidad con LLM stale. No bloquea producción; acción: ejecutar `graphify label` y actualizar nombres de comunidad.
- **C5-226 (P3, producto; pendiente):** Pregunta de crédito no solicitada en PASO 1. En NKD 150 (16:17 UTC), `¿Te gustaría financiarla?` se cerró sin que el usuario mencionara crédito; puede percibirse como agresivo. Decisión de Tobias: mantener pregunta de crédito en PASO 1 o cambiar a `¿Quieres conocer más detalles?`.
- **C5-227 (P3, contingente; pendiente):** B2-A `features` / `description` completo en `search_items`. `summary` trunca `description` a 10 palabras; sólo si logs post-C5-224 muestran rechazos por contenido ausente en `summary` / `features`, no por conectores, evaluar exponer más fuente verificada.
- **C5-228** (HIGH, CERRADO en v10.78.36): hidratación por etapas A/B/C con reintento acotado N=3, deadline global 60 s, terminal observable en `/health` (`hydration_failed`/`startup_terminal`), single-writer vía C-1. Alcance reducido: sin auto-recuperación tras terminal (sigue requiriendo redeploy; ver C5-N5) y memoria D no fatal. Errata I1 del ticket aprobado: `catalog_ready=True` tras A, B, C y GenAI exitosos; D acotada y no fatal.
- **C5-229** (MEDIUM, CERRADO en v10.78.36): todas las esperas acotadas (timeout+drenaje clampados al deadline, hung terminal sin reintento, memoria offloaded con cota 5 s); alcance reducido a MEDIUM porque `init_memory_service` es una asignación O(1) sin I/O (offload como defensa en profundidad).
- **C5-230** (MEDIUM, ABIERTO): readiness GenAI basada en `is not None` (cliente construido ≠ funcional) y creación síncrona del cliente en el getter sync del facade.
- **C5-231** (MEDIUM, ABIERTO): divergencia de fuentes de credencial en el arranque (ADC en el warm-up vs service account de Secret Manager en el resto del init).
- **C5-232** (LOW, ABIERTO): `/api/admin/health` responde "healthy" incluso con `firestore_available=False`; la rama healthy de `/health` hace I/O preexistente.
- **C5-233** (LOW, PARCIALMENTE MITIGADO): otras tareas de fondo sin política de cancelación; este ticket solo cancela la tarea de init en shutdown.
- **C5-234** (LOW, ABIERTO): sin señal alertable de "instancia atascada en arranque" (solo logs `[GENAI-WARMUP-EXHAUSTED]` / `[DEFERRED-INIT-CRITICAL]`).
- **C5-235** (LOW, ABIERTO): inconsistencia de severidad histórica (ticket HIGH vs C5-069 MEDIUM) y ausencia de kill-switch runtime real en Cloud Run.
- **C5-236** (MEDIUM, ABIERTO): `str(exc)` interpolado en los logs de arranque `[DEFERRED-INIT-CRITICAL]` / `[DEFERRED-INIT-TIMEOUT-FAIL]`, ahora hasta 3 veces por reintento; riesgo de higiene en Cloud Logging.
- **C5-237** (LOW, ABIERTO): el fake de `asyncio.wait_for` de `tests/test_genai_client_warmup_050.py` es frágil: depende del valor exacto 30.0 y del indexado posicional.
- **C5-238** (MEDIUM, ABIERTO): el deadline fijo de 15s de `real_lifespan_client` en `tests/conftest.py` frente a una franja GenAI que ahora puede durar hasta 111s si el factory real fallara lento en CI.
- **C5-239** (LOW, ABIERTO): `/health` en "starting" no distingue severidad operativa entre hidratación normal y estado terminal fail-closed (la distinción existe solo vía claves nuevas).
- **C5-240** (MEDIUM, ABIERTO): la cota de 111s asume disponibilidad del default executor de `asyncio.to_thread`; no está medido en producción.
- **C5-241** (HIGH operativo, CERRADO en v10.78.36): `.planning/.f5_eval.log` refrescado vía `tee` con el eval de 1869 (Score 1.000) antes de certificar; el script exige frescura <300 s con `--no-eval-rerun`.
- **C5-242** (LOW, CERRADO en esta cadena): artifacts de caché del gate (`.npm-cache-tmp/`, `.uv-cache-tmp/`) creados y eliminados.
- **C5-243** (MEDIUM, CERRADO): documentación del hito 76 en el working tree sin commit; consolidada en `93a76642f140f1d074d671a405fb6bd7dbe57411`.
- **C5-244** (LOW, CERRADO): derivas del denominador documental (1851) corregidas a 1858 (1797 + 61) por el certify de v10.78.35.
- **C5-245** (HIGH documental, RESUELTO PARCIAL): el hito 76/v10.78.34 se afirmaba certificado y pusheado sin commit ni tag; hoy existe el commit `93a7664` (pusheado), pero **no** se creó tag `v10.78.34` por decisión A1 y `.planning/.f5_result.env` histórico apuntaba a v10.78.33.
- **C5-246** (MEDIUM, CERRADO): dos commits locales sin pushear (`933e6d0`, `77c3418`) viajaron en el push `7148eff..5260258`; pre-check confirmó que no tocan `app/`.
- **C5-247** (MEDIUM entorno, REFUTADO en v10.78.36): la hipótesis de caché npm root-owned no fue reproducible; `npx agent-cli eval` corrió sin EPERM usando `npm_config_cache` en el temporal aprobado. Sin acción de máquina.
- **C5-248** (LOW, ABIERTO): `.planning/.f5_result.env` es un artefacto regenerado por cada F5 y queda permanentemente como path sucio; se declaró en el allowlist del certify. Documentar como artefacto esperado, no como cambio ajeno.
- **C5-249** (MEDIUM, ABIERTO): gitleaks sin regla para `ghp_` ni `github_pat_`; el `.npmrc` usa placeholder correcto y no hay secreto que rotar. Registrado en v10.78.36; sin corrección en este build.
- **C5-250** (LOW, ABIERTO): `.npmrc.bak` con placeholder, no ignorado por git, sin secreto. Registrado en v10.78.36.
- **C5-251** (LOW, ABIERTO): `hydration_attempts` puede quedar en 0 si el deadline de hidratación vence antes del primer intento. Registrado en v10.78.36.
- **C5-252** (MEDIUM, ABIERTO): `app/routers/admin.py:349` (ConfigLoader) y `:404/:470` (memory_service) leen singletons sin guard `catalog_ready`; acotado (RLock + assign-at-end, sin lectura rasgada). Registrado en v10.78.36.
- **C5-HARNESS-008** (HIGH, ABIERTO; fusiona C5-HARNESS-001, mismo hallazgo duplicado): no existe superficie model-facing para que el modelo/subagente consulte su consumo de tokens; el contrato token_consumption está definido en §5 del plan BOT-PLAN-HARNESS-ORCHESTRATOR-FIX-001 pero sin mecanismo implementable en el harness actual. Dependencia: plugin nuevo subagent_usage fuera del bundle tienda-agent-presets. Ticket futuro: BOT-PLAN-HARNESS-TOKEN-USAGE-001.
- **C5-N1** (MEDIUM, ABIERTO): `_ensure_services` corre antes del guard en otros call sites, hace Secret Manager sin caché por request y no usa `app.state.db`. C-1 solo mitiga el arranque.
- **C5-N2** (MEDIUM, ABIERTO): `FinanceConfigLoader` no se hidrata en el arranque; el primer `get_financial_config()` dispara lectura síncrona de Firestore en el event loop. Requiere decisión de Tobias.
- **C5-N3** (MEDIUM, ABIERTO): `ConfigLoader.load_all` enmascara errores con defaults; `catalog_ready` puede convivir con personalidad/routing por defecto. Preexistente como fail-safe deliberado; cambio exige decisión de Tobias.
- **C5-N4** (MEDIUM, ABIERTO): el swap del catálogo no es atómico como grupo (siete refs asignadas secuencialmente); el diseño asume un único escritor. Sin cambio en v10.78.36.
- **C5-N5** (HIGH operativo, ABIERTO): sin liveness/readiness probe ni alerta, una instancia en terminal fail-closed permanece viva sirviendo 503 indefinidamente (el terminal no auto-sana; requiere redeploy manual). Siguiente HIGH operativo recomendado tras v10.78.36.
- **H-3 F4.5** (LOW): `detail="Catalog initialization in progress"` junto a `readiness_phase="failed_closed"` en terminal de hidratación; fusionado en C5-239 (el plan exigía `detail` intacto).
- **H-5/H-6/H-7 F4.5** (LOW/CERRADO): H-5 artefacto de entorno (el hook graphify cerró limpio en `4402509`); H-6 `RuntimeWarning` de Langfuse preexistente (código no modificado); H-7 cosmético de espacios cerrado en v10.78.36.
- **C5-265** (LOW documental, ABIERTO): Familias no numéricas (`C5-N1..N5`, `C5-HARNESS-008`) fuera del dominio del gate; requieren umbral por familia.
- **C5-266** (LOW documental, ABIERTO): Contradicción doctrinal: `AUDITOR_INSTRUCTIONS.md:198` / `BUILDER_F5.md:63` dicen que el script es el único escritor, mientras los bullets del ledger se escriben a mano; requiere cláusula de excepción o propagación automática (ticket v2). Registrado, no corregido.
- **C5-267** (LOW documental, ABIERTO): Heterogeneidad de estado en el Maestro: la sección 253–264 no lleva token de estado y la 228–248 sí; por eso D3 solo bloquea si ambos lados declaran estado.
- **C5-268** (LOW, ABIERTO): gate C5 — si TODOS los bullets del ledger se marcan con `~~`, el gate responde NO-OP aun con ventanas declaradas; falta pin de esa conducta y decisión de política de tachado en el ledger (rúbrica v2).
- **C5-269** (LOW, ABIERTO): gate C5 — desactivación total posible borrando simultáneamente el encabezado del ledger y las cuatro ventanas `### C5 nuevos (A–B)`; inherente al modelo auto-descriptivo de markdown; documentarlo como invariante de forma en el manual de F5 requiere orden literal de Tobias.
- **C5-270** (LOW cosmético, ABIERTO): gate C5 — `validate_ledger_sync` re-parsea las ventanas dos veces; extraer helper único en v2.
- **C5-271** (SEGURIDAD, CERRADO): borrado de la clave `35023c6a…` de `bot-admin@tiendalasmotos` el `2026-12-15T01:46:54Z`; audit log `insertId=h7x8y3d6cxb`, principal `tobiasgaitan@gmail.com`, `from-script/True`; ejecutor DSH por declaración de Tobias, sin transcript no se afirma más. Registrado; sin más borrados ni rotaciones en este ticket.
- **C5-272** (SEGURIDAD, CERRADO): inventario verificado el 2026-12-16 — `bot-admin@` 4 claves (2 USER_MANAGED sin expiración, 2 SYSTEM_MANAGED con expiración); `github-actions-deploy@` 3 claves (1 USER_MANAGED sin expiración, 2 SYSTEM_MANAGED con expiración); total 3 user-managed sin expiración.
- **C5-273** (SEGURIDAD, ABIERTO): `key.json` huérfano — el archivo en `~/.gcloud-keys/tiendalasmotos-bot-admin-key.json` declara `private_key_id=35023c6a…`, clave borrada (no autentica; no se tocó). Consumidores locales (`scripts/normalize_imagen_url.py:101-114`, `tests/test_fix_e_firestore_parity_guard.py:36`) apuntan a `key.json` en raíz del repo, ausente; riesgo real solo si `KEY_FILE`/`GOOGLE_APPLICATION_CREDENTIALS` apuntan al archivo de `~/.gcloud-keys/`; uso real NO VERIFICADO. Retiro/cuarentena pendiente de orden literal de Tobias; purgar el archivo no cierra el colateral de rotación.
- **C5-274** (SEGURIDAD, PARCIAL): `constraints/iam.serviceAccountKeyExpiryHours` sin regla efectiva (solo `constraint` + `etag`); sin organización padre visible; política fijable a nivel proyecto; herencia externa NO VERIFICADO. La clave `bb7f6d3c…` se creó con `valid_before_time.seconds=253402300799` (9999-12-31), `insertId=12m4a59eekx4y`. Org policy `iam.disableServiceAccountKeyCreation`/`Upload`: enforce NO aplicable (C5-298); control compensatorio: métrica `sa_user_managed_key_attempts` + alerta `15931436938521329364`. Rotación a vencimiento acotado pendiente de orden literal.
- **C5-275** (LOW documental, CERRADO): `State.Next` estaba en `Pendiente de definición.`; corregido a la higiene de credenciales pendiente. Solo se cierra con el campo realmente editado.
- **C5-276** (LOW documental, CERRADO): nota M4-003 añadida al Maestro — 1929 recolectados = 1868 tests/ + 61 scripts/; denominador de recolección 1929; denominador del Score 1928 (passed + failed); 1928 PASSED + 1 skipped que no puntúa; filas históricas intactas.
- **C5-277** (SEGURIDAD, ABIERTO): procedimiento de rotación sin fail-closed — dos deletes fallidos el `2026-12-14T04:14:28Z` sobre claves SYSTEM_MANAGED de `github-actions-deploy@` (`insertId=ldf6a0e4o59n` → `5b3a9506…`; `insertId=hs9x6if1s54p3` → `1b80a8e4…`), ambos `status.code=5` sin efecto (las claves siguen vivas). Documentar el procedimiento fail-closed; purgar `key.json` no cierra este colateral.

- **C5-278** (LOW documental, CERRADO): ratificación retroactiva del mantenimiento del pin `test_repo_real_ledger_y_ventana_parseables` — `governed == 42` y texto `42 gobernados…` actualizados a 49 en el commit `186dd48` (2 líneas, sin cambio de lógica) para sostener la supersesión documental; pin conservado como snapshot exacto. Identificador canónico: commit `186dd48`. Evidencia F4.5: `f5 check` 49/49/0, pytest 25 passed, eval 1928 passed + 1 skipped, Score 1.000, subsecuencia 0 fallos, sin tag ni push. Causa raíz: la lista de archivos editables del plan omitió el archivo de test; gap compartido PLANNER/Auditor.
- **C5-279** (LOW documental, CERRADO): protocolo vigente de mantenimiento del snapshot del ledger — dueño BUILDER bajo F4; disparador: toda alta legítima de id gobernado (bullet en STATE + ventana declarada en Maestro/ROADMAP); en el mismo commit: actualizar `governed == N` y el texto `"N gobernados, N sincronizados"`, `f5 check` N/N/0, pytest del ledger y eval verdes, y declarar la aritmética `N_previo + altas`. Verificación: revisor externo F4.5 revisa el diff del pin (solo las 2 líneas de conteo/texto; ninguna otra aserción relajada); el Auditor dictamina sobre el concepto externo antes de F5. Alternativas descartadas: `>=`, pin derivado del ledger, lista exacta de ids, eliminación (degradan la detección o la vuelven tautológica); la regla de exclusión de tokens se declara en el bloque C6 y se verifica por probe. Primera aplicación: esta ventana, N=51.
- **C5-280** (LOW herramienta/infra, ABIERTO): graphify 0.9.111 no parsea `.dsh/presets/tienda-agent-presets/cordis.patch.yml` (`failed_source` preexistente desde `ae47c2f`, anterior a `186dd48`/`1a354b4`); el hook post-commit emite `GRAPHIFY_REBUILD_FAILED` con `ok:true` (inconsistencia de señal). Arreglo (a): patrón en `.graphifyignore` (config, sin código); señal (b) queda ABIERTO parked en ticket HIGH de herramienta/infra (plan F2/F3/F4 separado). Output físico **NO VERIFICADO** (no persistido; consta en transcript).
- **C5-281** (HIGH, CERRADO): docs privados desplegados (bot `4d64bf1` integrado; panel `3bcd515`/`a2e6aaa`; sin `doc_*_url`); smoke autenticado del gateway OK (registrado en BOT-DOCS-C6-IAM-003).
- **C5-282** (HIGH, CERRADO): `firestore.rules` de `prospectos` permisivas; corregido y desplegado (`9e2162f`).
- **C5-283** (HIGH, ABIERTO): resto de reglas Firestore permisivas y `rolActual` sin `active`.
- **C5-284** (HIGH, CERRADO): `submitLead` con passthrough y `set merge`; corregido y desplegado (`9e2162f`).
- **C5-285** (MEDIUM, ABIERTO): SA del panel `compute default` con `editor`/`firebase.admin`/`tokenCreator`/`secretAccessor`.
- **C5-286** (MEDIUM, CERRADO): bucket de documentos compartido beta/prod; separado por ambiente (`tiendalasmotos-documents` / `tiendalasmotos-documents-beta`, UBLA + PAP `enforced`, `STORAGE_BUCKET` por ambiente; commits `8790f7c`/`bf380a8`).
- **C5-287** (LOW, ABIERTO): objeto huérfano si falla el registro de metadata.
- **C5-288** (MEDIUM, ABIERTO): `AuditService.log_interaction` no cableado.
- **C5-289** (MEDIUM, ABIERTO): secretos inyectados en env plano.
- **C5-290** (LOW, ABIERTO): `/health` expone nombre del bucket.
- **C5-291** (LOW, ABIERTO): Antigravity falla Gitleaks por `GITLEAKS_LICENSE` ausente (run `50831635851`, 2026-12-21).
- **C5-292** (LOW, ABIERTO): `deploy.sh:52` apunta a `deploy-key.json` inexistente.
- **C5-293** (CRITICAL, ABIERTO): `admin-firestore@` con `roles/owner` y clave user-managed `78a734a9…`; roles retirados y SA deshabilitada (BOT-IAM-LEGACY-EXEC-001), en cuarentena hasta 2027-01-07; sin borrado de clave ni de SA en este ticket.
- **C5-294** (HIGH, ABIERTO): `firebase-adminsdk-xsbbd@` en cuarentena desde 2026-12-26 (SA `disabled`; 9 claves user-managed + 2 roles `firebase.sdkAdminServiceAgent`/`firebaseappcheck.admin` restantes; roles amplios retirados; observación hasta 2027-01-09, `aut_2b35b91d2001G5b1HQtLMwFK1u`); CI del panel ya en WIF; claves y SA NO borradas.
- **C5-295** (MEDIUM, ABIERTO): SA de Cloud Build default conserva 4 roles (`builds.builder`, `compute.instanceAdmin.v1`, `firebase.admin`, `run.admin`); `bot-build@` ya es la build SA de los deploys, pero Firebase CLI no permite fijar build SA en todos los caminos; riesgo residual.
- **C5-296** (LOW, ABIERTO): `bot-deployer@` sin uso (0 uso en 90 días), clave `c66484f5…` viva; roles retirados y SA deshabilitada (BOT-IAM-LEGACY-EXEC-001), en cuarentena hasta 2026-12-31; sin borrado de clave ni de SA en este ticket.
- **C5-297** (LOW, CERRADO): bindings legacy de bucket (`projectOwner`/`projectEditor`/`projectViewer`) retirados; break-glass del owner con `objectViewer` condicionado a `documentos/`; run-sources legacy retirado; UBLA/PAP intactos; sin acceso público.
- **C5-298** (SEGURIDAD, ABIERTO): org policy `iam.disableServiceAccountKeyCreation`/`Upload` sin enforce: `roles/owner` no incluye `orgpolicy.policy.set`; `roles/orgpolicy.policyAdmin` no otorgable a nivel proyecto ni elegible para rol custom; sin organización padre visible. Requiere admin de organización. Alerta de clave creada como control compensatorio (`15931436938521329364`).
- **C5-299** (HIGH, CERRADO — beta 507a20d; fix 6cea7ae; F4.5 liberado; UAT post-fix 2026-12-28T21:56–22:00Z: 573121234567 bare IN_PROGRESS sin +57, toggle 573001234568 y reactivar 573192564288 con human_help_requested correcto en el doc bare, +57 intactos; acuse failed 131026 persistido en el doc objetivo; no se declara delivered): `MemoryService.transition_to_in_progress` no es atómico (get + `if status == PENDING` + update sin transacción ni precondición; dos requests concurrentes pueden reclamar y enviar ambos) y `_find_prospect_ref`/`get_ref` normaliza a `+57XXXXXXXXXX`, por lo que no encuentra los 17 PENDING vivos con docId `57XXXXXXXXXX` (19 IN_PROGRESS + 1 otro con `+57…`; 0 contrapartes `+` para los PENDING). Afecta el flujo normal del bot (`whatsapp.py:770`). Ticket separado HIGH `BOT-STATE-LATCH-ATOMIC-001`; NO absorbido por BOT-CAMPAIGN-TARGETS-001 (que usa su propio claim transaccional con resolución dual).

### Hallazgos descartados
- **C5-203:** DESCARTADO (evidencia física, 2026-12-08) — hipótesis refutada; sin acción pendiente. Evidencia: `tests/test_f5_doc_sync.py::test_neg_08_npx_or_uv_missing` inyecta `FileNotFoundError` vía `monkeypatch` sobre `f5.subprocess.run` (`_patch_run`); `tests/test_f5_doc_sync.py::test_neg_10_score_not_1` inyecta `run_eval_and_capture` vía `monkeypatch`; ambos testcases pasan (`2 passed`). No existía registro previo de `C5-203` en el repo. Estado: DESCARTADO (no CERRADO).

**Previous:** BOT-BUILD-FRONTERA-WEB-CONSENT-001 (v10.78.43) — fix(campaign): gate fail-closed de consentimiento Habeas Data en preflight saliente.
**Current:** BOT-BUILD-FRONTERA-WEB-BONO-001 (v10.78.44) — fix(catalog): precio contado con bono vigente (price - bonusAmount) y TTL de cache semantica.
**Next:** BOT-BUILD-FRONTERA-WEB-BONO-001: precio contado con bono vigente y TTL de caché semántica; F4.5 liberado; LOW aceptados.

### Tooling local (MCP, sin bump documental — BOT-BUILD-GRAPHIFY-MCP-024)
- `graphify-backend` MCP registrado en ~/.config/opencode/opencode.json (bloque local vía /opt/homebrew/bin/uv + graphifyy 0.9.38 + graph.json; timeout 30000; enabled true). Invariante serena intacto (SHA-256 canónico 24545b4f…bbffc). Completado: reinicio + panel MCP verificado (graphify-backend Connected + serena Connected) + graph_stats coherente con GRAPH_REPORT.md — 2026-08-11.

### Glosario
- **DeepSeek Harness (DSH):** Arnés local de orquestación de agentes (planner/builder/reviewer/tester). Rutas: `.dsh/`. Hitos: 72-79, 80-81. No confundir con 'Higiene de Arnés' (Milestone 4, purga de scripts) ni con IDs de modelo (`opencode/deepseek-v4.1-flash`).
- **Higiene de Arnés:** Milestone 4 (hitos 25-29): purga de scripts zombie, verify_*.py obsoletos, import-time no-saneado. No es la app DSH.
- **opencode/deepseek-v4.1-flash:** ID de modelo certificado para planner/orquestador. Display name en UI: 'DeepSeek V4.1 Flash 1017'. No es la herramienta OpenCode ni la app DSH.

---
*Last updated: 2026-12-29 (BOT-BUILD-FRONTERA-WEB-BONO-001 completado; hito 89; v10.78.44)*
