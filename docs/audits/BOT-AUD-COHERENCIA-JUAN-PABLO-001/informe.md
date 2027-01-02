# Informe — BOT-AUD-COHERENCIA-JUAN-PABLO-001

**Alcance:** Juan Pablo, bot/backend de Bot-TiendaLasMotos, rama `beta`.
**Base auditada:** `586d4013cb36e90847d20295780f1ce60df273e9` (2026-12-29, 19:22 -05:00).
**Fecha del snapshot:** 2026-12-29 22:18 -05:00.
**Cambio candidato:** working tree local únicamente. Sin commit, push, deploy ni escritura en Firestore.

## Dictamen

No hay un P0 confirmado. Hay ocho P1: tres defectos técnicos corregidos en el candidato local (reescritura destructiva del prompt en contacto cálido, gas ausente/ambiguo convertido en rechazo R4 y rechazo FAQ con una copia obsoleta/bloque muerto) y cinco decisiones de autoridad que no se pueden resolver desde ingeniería sin inventar política (marca, texto de Habeas Data, excepción de longitud, copy de cierre contra regla de pregunta, y gate completo de matriz en fase 3). Hay además una debilidad P2 de gobernanza en el guard de paridad.

La paridad Firestore↔repo↔JSON **sí** se verificó en solo lectura: el `system_instruction` vivo y las dos copias locales tienen SHA-256 `dc66f8576b98871ef99821027eb709ce6de4146da65cec2ba23e767e4a2be84c` y 11.539 caracteres. La paridad no demuestra conducta; de hecho, el prompt idéntico puede recibir instrucciones dinámicas que lo contradicen.

No hubo acceso a trazas reales de clientes. Se usó evidencia determinista de código, tests, llamadas de prompt sintéticas y los artefactos de tráfico **sintético** beta del 2026-08-25 (por ejemplo `scripts/f4_5_traffic/results/f5h-fix2-r5-20260825-0536`, scores 685 y 255). El resultado de la suite candidata es **1982 passed, 2 subtests passed, 0 failed** en 122,70 s.

## Hallazgos, por severidad

### P1 — H-01: la reescritura de `skip_greeting` destruía reglas autorizadas e inyectaba un error falso

- **Ruta:** contacto cálido (historia reciente, `skip_greeting=True`), sobre todo FAQ sin `moto_interest`.
- **Evidencia base:** `app/services/ai_brain.py:1611-1691`; reescritura aplicada en `3117`; envelope `<saludo_permitido>NO` en `3140`; mandato final ONE-SHOT en `3195`; `CRITICAL IDENTITY RULE` en `3221`. El prompt transformado contenía a la vez PROHIBIDO saludar y “DEBE empezar con un saludo personalizado”.
- **Mecanismo:** la heurística reemplazaba toda línea que contuviera “paso 1” (por ejemplo, la regla de foco `REGLA_DE_ENGANCHE_UNICO`), comentaba reglas con la subcadena “saludo” (incluida `PROHIBIDO REPETIR SALUDOS` y la prioridad de competencia) y, si no había `moto_interest`, agregaba `ERROR DE REFERENCIA` incluso cuando el usuario sólo preguntaba por requisitos de crédito.
- **Reproducción:** el prompt sintético cálido previo pesaba 13.963 chars, hash `0e09124334830d6acd8447814f96bdb815f6c48f797a16d9366b2e1152a0a8a7`, y contenía `ERROR DE REFERENCIA`, `CRITICAL IDENTITY RULE` y `REGLA SUPRIMIDA POR skip_greeting`. La prueba nueva falla contra `HEAD` y pasa contra el candidato (`tests/test_bot_aud_coherencia_juan_pablo_001.py`). El prompt posterior pesa 13.421 chars y tiene hash `6aa4ab7edd19b8415f269f90a7a3dcbda5c60438642aa02d9e31363633ebd43f`.
- **Remediación aplicada:** se eliminó `_assemble_skip_greeting_prompt` y su llamada; se dejó una sola fuente condicional (la línea base de PASO 1 ya consulta `<saludo_permitido>`); `CRITICAL IDENTITY RULE` se inyecta sólo si `not skip_greeting`. No se agregó prosa nueva. El test `test_warm_faq_no_recibe_reescritura_destructiva_ni_error_de_referencia` fija la conducta. Mutación M1 (volver a inyectar la regla sin condicionar) hace fallar el test.
- **Estado:** **confirmado y corregido en el candidato local**; no desplegado.
- **Riesgo conocido N-3 (BOT-BUILD-COHERENCIA-JUAN-PABLO-001, LOW):** en turnos cálidos (`skip_greeting=True`) el refuerzo dinámico `[PROHIBIDO repetir saludos ni el nombre del cliente al inicio durante la MATRIZ DE PERFILAMIENTO]` de PHASE_3 ya no se inyecta (la rama queda fuera del `elif not skip_greeting`); la protección descansa en la regla base `PROHIBIDO REPETIR SALUDOS` (app/core/prompts.py:66), que ya no es corrompida por la heurística. Cubierto por la prueba sintética `test_n3_warm_phase3_risk_dynamic_antigreeting_absent_base_rule_present`.

### P1 — H-02: gas ausente o ambiguo se convertía en `No` y producía R4

- **Ruta:** cierre con score <500 y `tiene_gas_natural` ausente, vacío o no interpretable; también cuando la fila se “capturó” por `servicios_publicos="Gas natural a su nombre"`.
- **Evidencia base:** `app/services/scoring_service.py:409-417` devuelve R4 cuando `is_gas_affirmative(...)` es falso; `tests/test_cierre_rutas_010.py:104-106` fija expresamente `resolve_cierre_route(score, None) == 4`. El prompt sólo autoriza R4 con gas negativo “No” (`app/core/prompts.py:79-80`). `_evaluate_profiling_matrix` acepta `servicios_publicos` con la palabra “gas” como dato capturado (`app/services/ai_brain.py:1230-1234`), pero ese texto no es un Sí/No canónico.
- **Mecanismo:** la ausencia y el “No” terminaban en el mismo booleano falso. El único rechazo de herramienta en fase 3 era el de FAQ; no había gate PHASE_3 de gas. El resultado es una decisión adversa de crédito no autorizada por la política escrita.
- **Reproducción:** `ScoringService().resolve_cierre_route(499, None)` devuelve `4`; el test nuevo parametriza gas ausente/vacío/“tal vez”/servicios y el prompt PHASE_3. Falla contra `HEAD` en los cuatro casos y pasa contra el candidato. La mutación M2 (desactivar el gate) vuelve a hacer fallar los cuatro.
- **Remediación aplicada:** `is_gas_negative` distingue un “No/Nunca/False/0” explícito; `_resolve_closure_gas` resuelve `f_args` explícito → CRM explícito → ninguno; el gate `PHASE_3` rechaza `calculate_credit_score` y devuelve la pregunta canónica de gas si no hay ninguna respuesta explícita. En la ruta de cierre se usa ese valor resuelto. **La función pura `resolve_cierre_route` no cambió** (varios tests y llamadores la usan con `None`); el candidato bloquea la ruta principal del tool, no todos los llamadores auxiliares. Eso queda como residuo de alcance.
- **Estado:** **confirmado y mitigado en la ruta principal**; residuo en llamadores directos y precedencia f_args>CRM deben revisarse con dueño de crédito.

### P1 — H-03: rechazo FAQ con tabla incrustada obsoleta y referencia a un bloque eliminado

- **Ruta:** turno FAQ_ONLY en el que el modelo invoca `calculate_credit_score` por error.
- **Evidencia base:** `app/services/ai_brain.py:4342-4348` reenvía una tabla fija de requisitos y ordena responder con `<credit_matrix_rules> del system instruction`. Ese bloque ya no existe; el propio código lo llama “referencia muerta” en `app/services/ai_brain.py:1380` (base 586d401). La tabla incrustada omite “(Si presentan solo Cédula, la inicial sugerida es 150%)” que sí está en `app/services/faq_service.py:24-25`.
- **Mecanismo:** la fuente de conocimiento se migró a `faq_service`/`query_faq` (`faq_service.py:1-11`), pero una ruta de rechazo conservó una copia parcial del texto viejo. El modelo puede responder con una versión incompleta de la regla de crédito.
- **Reproducción:** test nuevo `test_faq_only_no_reenvia_tabla_de_credito_obsoleta_ni_bloque_muerto`; falla contra `HEAD`; pasa contra el candidato. Mutación M3 (reintroducir `credit_matrix_rules`) hace fallar la prueba.
- **Remediación aplicada:** el mensaje de rechazo ahora remite a la respuesta de la herramienta `query_faq` y prohíbe sustituirla por memoria/una copia incrustada. No se agregó texto al prompt; se eliminó duplicación obsoleta.
- **Estado:** **confirmado y corregido en el candidato local**. La autoridad final de la respuesta es `faq_service`; conviene que producto confirme que ese dataset es el aprobado.

### P1 — H-04: denominación de marca contradictoria entre rutas

- **Ruta:** cualquier presentación de identidad; afecta especialmente PASO 1 determinista versus salida del LLM.
- **Evidencia:** `app/core/prompts.py:26` y `app/services/ai_brain.py:3182` dicen **“Auteco Las Motos”**. `app/services/ai_brain.py:49`, `app/services/paso1_presentation.py:41-43` y `docs/BUSINESS_RULES.md:1` dicen **“Tienda Las Motos”**; `.planning/PROJECT.md:1` habla de “Asesor de Auteco Las Motos”. El commit `fe6db8e` (2026-02-26) dice “total rebrand to Auteco Las Motos”, pero los captions “Tienda” son posteriores. No existe dueño/fecha de aprobación de marca en el repo.
- **Impacto:** un mismo cliente puede recibir “Soy Juan Pablo, asesor de Tienda Las Motos” desde un caption canónico y “asesor de Auteco Las Motos” desde el modelo; la inconsistencia no es cosmética porque cambia la identidad comercial mostrada.
- **Decisión pendiente D-01:** elegir Tienda, Auteco, o una regla de uso por contexto. Opciones y consecuencias en la sección de decisiones. **No se tocó** para no inventar marca.
- **Estado:** **confirmado; decisión de producto/marca**.

### P1 — H-05: dos literales de Habeas Data presentados como texto exacto

- **Ruta:** PASO 4/consentimiento y `_get_pending_funnel_question(PHASE_2)`.
- **Evidencia:** `app/core/prompts.py:57` contiene el literal A (245 chars, SHA-256 `f0c5b0a8…b212cc`); `app/services/ai_brain.py:59-63` define B (308 chars, SHA-256 `f519edbc…d25998`), usado en las ramas ciegas/followups (`4800`, `4880`, `5588` base). `_get_pending_funnel_question` devuelve A en `1306-1309`. Ambos comparten URL y gesto, pero difieren en el alcance del consentimiento: A pide “tratamiento de tus datos” para validar cupo con “nuestro sistema”; B pide “tratamiento de tus datos personales” para “darte las opciones de financiación”.
- **Historia:** A fue sincronizado al prompt el 2026-08-20; B aparece en el commit `6cd04d7` (2026-12-10, túnel determinista 009). La antigüedad no deroga A y no hay acto legal que apruebe B.
- **Impacto:** el consentimiento que ve el cliente puede variar según la ruta; el registro de auditoría no tiene un texto único que probar. Es riesgo legal, no sólo redacción.
- **Decisión pendiente D-02:** aprobar un único texto (A, B, o uno nuevo revisado) y su hash/versión. Después, una sola constante/dato debe alimentar prompt y código, con prueba de digest.
- **Estado:** **confirmado; `duplicado_divergente`; decisión legal pendiente**.

### P1 — H-06: límite absoluto 4/350 contra exención efectiva para copy legal/financiero

- **Ruta:** PASO 3 + PASO 4 determinista; cualquier texto que contenga el anchor.
- **Evidencia:** `app/core/prompts.py:33` prohíbe exceder 4 líneas/350 caracteres “bajo ningún escenario”. `app/services/egress_guard_service.py:63-65` define `PROTECTED_ANCHORS = ("*Nota: Este es un valor aproximado.*",)`; `361-362` exime si el texto contiene el anchor. Medí `_build_blind_credit_copy(...) + _PASO4_HABEAS_SCRIPT`: **484 chars, 3 líneas**, y `enforce_length` lo devuelve intacto. `tests/test_egress_guard_service.py:212-224` lo exige así.
- **Mecanismo:** el comentario dice que la exención es para scripts deterministas de cuota/Habeas, pero el código depende de una subcadena que cualquier texto del modelo también podría incluir. Además el prompt no documenta la excepción.
- **Decisión pendiente D-03:** (A) mantener la exención legal/financiera y estrecharla a builders/plantillas aprobadas, actualizando la norma del prompt; o (B) aplicar 4/350 sin excepción y dividir cuota y Habeas en dos payloads (cada literal por separado cabe: 245 y 308). Producto/legal y dueño de WhatsApp deben elegir. No se implementó una elección.
- **Estado:** **confirmado; conflicto normativo, decisión pendiente**.

### P1 — H-07: `COPY VERBATIM` de cierre contra la regla de terminar siempre con pregunta

- **Ruta:** cierre R1/R2/R3/R4.
- **Evidencia:** `app/core/prompts.py:52` y `65` obligan a cerrar con una pregunta; `83` obliga `COPY VERBATIM` sin agregar nada; el refuerzo dinámico final en `app/services/ai_brain.py:3195` (base) repite “Tu respuesta debe terminar con UNA (1) sola pregunta”. Pero R2/R4 deterministas no terminan en pregunta (`app/services/ai_brain.py:4589-4600` base: R4 termina en punto) y el prompt no define el literal exacto completo de R1/R2/R3/R4: sólo lo describe. `tests/test_cierre_rutas_010.py` sólo verifica fragmentos, no igualdad de copy.
- **Impacto:** el modelo recibe dos órdenes incompatibles y puede añadir una pregunta al rechazo/copy de revisión o dejar de cumplir la regla de cierre; no hay gate de egreso que compare el copy final con plantillas aprobadas.
- **Decisión pendiente D-04:** aprobar copy literal por ruta y definir si R1–R4 terminan con pregunta. Después, la remediación correcta es un gate determinista de egreso sobre plantillas versionadas, no más texto de prompt.
- **Estado:** **confirmado; conflicto/ambigüedad de policy; decisión producto/legal**.

### P1 — H-08: `calculate_credit_score` no exige la matriz completa en PHASE_3

- **Ruta:** cierre anticipado por error del LLM, especialmente turno MIXED de FAQ en PHASE_3.
- **Evidencia base:** el handler sólo rechaza `PHASE_1` (`app/services/ai_brain.py:4295`) y FAQ abstracta; no consulta `_evaluate_profiling_matrix` en PHASE_3. `_apply_blind_credit_defaults` corre antes de distinguir el cierre consentido (`4362`) e inyecta `Empleado`, `SMLV`, `Sin experiencia`, `plan_celular=Sí`, etc. El freno FAQ MIXED autoriza “Simulación permitida: ejecuta calculate_credit_score” (`1386-1388`) sin exigir matriz completa. La política del prompt exige los 8 datos (`76`). El candidato sólo añadió el gate de gas.
- **Reproducción:** el fixture `_phase3_prospect()` con sólo nombre/ciudad/ocupación y `tiene_gas_natural="No"` llega al handler sin gate de los otros siete campos; los tests existentes toleran ese estado. Se puede reproducir con un `FakeMotor` que devuelva score. No implementé el gate completo porque exige definir si `f_args` puede completar el CRM y cómo se tratan defaults de Crédito Ciego en una rama consentida.
- **Remediación propuesta:** gate en el handler PHASE_3 con `_evaluate_profiling_matrix` combinado con campos explícitos del tool call; rechazar con la pregunta del siguiente pendiente. No agregar prosa. Requiere dueño de crédito/producto para el alcance y precedencia. Test propuesto: matriz con 7/8 y gas explícito → no debe fijar `_score_resultado` ni emitir copy de cierre.
- **Estado:** **confirmado; parcialmente mitigado (gas); gate completo pendiente**.

### P2 — H-09: el guard de paridad se saltaba en la suite y `--check` escribía evidencia

- **Ruta:** gobernanza del prompt, no conversación.
- **Evidencia base:** `tests/conftest.py:20` establece `GOOGLE_APPLICATION_CREDENTIALS=/tmp/fake-key.json`; el subproceso del guard hereda esa variable inexistente. La ejecución real previa dio `1 skipped (integration-sin-credenciales: DefaultCredentialsError /tmp/fake-key.json)`. Además `scripts/sync_full_prompt.py:132` llamaba `archive_evidence(report)` aunque `check_only=True`, contradiciendo “SOLO lectura”.
- **Reproducción:** antes del arreglo, `pytest -q -rs tests/test_fix_e_firestore_parity_guard.py` → 1 skipped. Con el conftest estándar y ADC real, tras quitar la ruta ficticia cuando no existe, el mismo test → **1 passed in 2.80s** y no creó ningún JSON de evidencia. La lectura directa de Firestore ya había confirmado la paridad por SHA.
- **Remediación aplicada:** el test sólo quita la variable si el archivo configurado no existe (permite ADC; sigue siendo skip real sin credenciales); el test también compara el set de archivos de evidencia antes/después; `--check` no llama `archive_evidence` y lo informa. Los tests conductuales nuevos corren sin credenciales. **No se puede afirmar que el guard sea gate duro en CI sin ADC**: sigue siendo integración opcional.
- **Estado:** **confirmado y mitigado localmente**.

### P2 — H-10: la ventaja de competencia exige una frase que la propia instrucción prohíbe inventar

- **Ruta:** pivote de competencia verificado.
- **Evidencia:** `app/core/prompts.py:44` exige “equivalente ideal y superior por [Ventaja]”; `app/services/ai_brain.py:2989-2997` (base) exige la misma frase canónica y a la vez “No inventar ‘potencia’, ‘confort’, ‘mejor’, ‘superior’, ‘ideal’, ‘equivalente’”. El renderer valida la ventaja contra `summary/features`.
- **Interpretación A:** el superlativo es fórmula comercial fija y la ventaja debe estar respaldada. **Interpretación B:** “superior” sólo puede aparecer si la fuente lo dice; si no, no hay pivote. Las salidas difieren (pivote canónico vs `UNKNOWN_REFERENCE`). No hay dueño de marca para resolverlo. **No se tocó.**
- **Estado:** **ambigua; decisión de marca**.

### P2 — H-11: instrucciones de PASO 2 que el esquema de la herramienta no puede recibir

- **Evidencia:** el prompt ordena inyectar `inicial="10%"` (`app/core/prompts.py:55`), pero la `FunctionDeclaration` de `calculate_credit_score` (`app/services/ai_brain.py:2471-2533` base) no declara `inicial`; tampoco declara `vivienda`, que sí forma parte de la matriz de 8. El backend suple inicial con `BLIND_CREDIT_DEFAULTS`/`resolve_initial_amount`; la instrucción literal es `no_aplicable_por_herramientas`.
- **Impacto:** no hay pérdida inmediata porque el default se inyecta en código; el riesgo es que una futura versión del modelo/validador rechace argumentos no declarados y la obligación quede sólo en prosa.
- **Remediación propuesta:** declarar explícitamente los campos que el modelo debe poder aportar (`inicial`, `vivienda`) o retirar del prompt la orden de enviarlos si el backend es su único dueño. No se agregó texto de prompt ni se cambió el esquema en este candidato.
- **Estado:** **no aplicable por herramientas; decisión de contrato de esquema**.

## Decisiones que requieren dueño

| ID | Decisión | Opciones | Consecuencia si no se decide |
|---|---|---|---|
| D-01 | Denominación marca | Tienda / Auteco / uso contextual definido | captions y LLM siguen dando identidades distintas |
| D-02 | Texto Habeas Data | A / B / texto legal nuevo con versión | consentimiento distinto según la ruta; evidencia legal ambigua |
| D-03 | Excepción 4/350 | exención estrecha y documentada / split en dos payloads | el prompt promete algo que el egress no cumple, o se truncaría contenido legal |
| D-04 | Copy R1–R4 vs pregunta | copy verbatim sin pregunta / copia+coletilla aprobada / plantilla por ruta | el modelo puede alterar el cierre por conflicto de órdenes |
| D-05 | Precedencia gas si CRM y tool discrepan | CRM manda / f_args explícito manda / conflicto → preguntar | un estado inconsistente puede producir R4 o R1 distinto |
| D-06 | Gate de matriz completa | exigir 8 campos / aceptar f_args / definir defaults permitidos | score y cierre con perfil incompleto |
| D-07 | “superior” en competencia | fórmula fija verificable / sólo ventaja no valorativa / fuente explícita | pivote reprimido o afirmación no sustentada |

Dueños propuestos, a confirmar: D-01 producto/marca; D-02 legal/Habeas Data; D-03 legal + producto + responsable de WhatsApp; D-04 crédito/producto/legal; D-05/D-06 crédito/producto; D-07 marca/legal.

## Modelo de precedencia

**Observado en el código:** gate determinista/validador/egress > prosa del prompt; dentro del prompt, el bloque dinámico de mayor recencia puede contradecir el bloque base; la reescritura de `skip_greeting` se aplicaba antes del envelope. Firestore no es la especificación completa.

**Objetivo propuesto:**

1. Decisión de dueño con fecha (legal, marca, crédito/producto) cuando exista.
2. Gate determinista, esquema o dato canónico que la implemente.
3. Resultado canónico de herramienta/CRM/máquina de estados.
4. Envelope de sesión/fase.
5. Prompt de voz/estilo.
6. Texto libre del modelo.

Si dos fuentes vigentes piden resultados distintos, se registra decisión y dueño; no se elige por antigüedad ni por implementar lo más cómodo. El detalle por afirmación está en `contrato_conductual.json`; la matriz y los casos de evaluación están en `matriz_rutas.json`.

## Casos semilla: veredictos

| Caso | Veredicto | Alcance |
|---|---|---|
| 1. Rewrite + envelope dinámico | **CONFIRMADO** | P1; corrige en candidato local y test EV-01 / M1 |
| 2. Auteco vs Tienda | **CONFIRMADO** | decisión de marca no resuelta |
| 3. Dos literales Habeas | **CONFIRMADO** | duplicado divergente; decisión legal |
| 4. 4/350 y pregunta vs copy verbatim | **CONFIRMADO** | dos conflictos distintos; decisiones D-03 y D-04 |
| 5. Guard de paridad | **CONFIRMADO** | antes 1 skipped por credencial ficticia; además `--check` escribía; candidato pasa con ADC y añade contrato conductual |

## Evidencia y límites

- **Comandos y resultados:** `evidencia.json` (hash del prompt, hashes de prompts efectivos antes/después, límites de score/gas, esquema de tool, pruebas y mutaciones).
- **Suite candidata:** `.venv/bin/python -m pytest -q tests/` → **1982 passed, 2 subtests passed, 0 failed, 1 warning**.
- **Contrato nuevo:** 7 tests. Contra la copia aislada de `HEAD` (sólo se retiró el import del helper nuevo para poder recolectar), los seis casos conductuales relevantes **fallaron**: 6 failed, 1 deselected. Contra el candidato: 7 passed.
- **Mutaciones:** M1 (reintroducir CRITICAL IDENTITY sin condicionar): 1 fallo; M2 (apagar gate de gas): 4 fallos; M3 (reintroducir `credit_matrix_rules`): 1 fallo.
- **Firestore:** lectura directa, sin escritura. `synced_at=2026-08-20T18:30:19.577662Z`, `synced_by=patch_prompt_ficha_tecnica_086`; `update_time=2026-12-03T05:38:21.980038Z`; lectura `2026-12-30T03:06:37.327243Z`. El log de auditoría de Cloud Logging no devolvió entradas.
- **Deployment:** revisión beta `bot-tiendalasmotos-beta-00590-rmd` (creada `2026-12-30T00:38:48Z`, 100% latest), imagen `sha256:f217368c…3245e`; modelo activo leído `gemini-2.5-flash`; `qwen_enabled=false`, `hybrid_routing_enabled=false`. Cloud Run/Build no anota commit; la descarga del zip de sources respondió 403. Por eso la correspondencia exacta revisión↔SHA local no se declara verificada.
- **Trazas:** no hay credenciales Langfuse en el entorno. Existen artefactos de tráfico sintético beta; no se usaron como conducta real.

## Cambio candidato y rollback

El diff exacto está en `cambio_candidato.diff` (se genera al final). Resumen:

- `app/services/ai_brain.py`: eliminar el rewriter destructivo (87 líneas), condicionar CRITICAL IDENTITY, añadir resolución/gate de gas y reemplazar la tabla FAQ incrustada por remisión a `query_faq`.
- `app/services/scoring_service.py`: `is_gas_negative`, separable de ausencia.
- `scripts/sync_full_prompt.py`: `--check` ya no escribe evidencia local.
- `tests/test_fix_e_firestore_parity_guard.py`: no heredar la credencial ficticia inexistente; comprobar que check-only no crea archivos.
- `tests/test_agentic_loop_async.py`, `tests/test_fix_catalog_profile_001_v2.py`, `tests/test_hybrid_router_flag_factory.py`: adaptar pins y fixture al contrato nuevo (hash C4 del candidato).
- `tests/test_bot_aud_coherencia_juan_pablo_001.py`: nuevo contrato determinista.

**Rollback local:** revertir los archivos anteriores al commit base y borrar el test nuevo; el plan de despliegue (no ejecutado) es no prender el flag ni desplegar el candidato; si se desplegara en una revisión posterior, bastaría volver al 100% a la revisión `bot-tiendalasmotos-beta-00590-rmd` (comando a validar por operador antes de uso). No se tocó Firestore ni se sincronizó prompt; no hay que revertir datos.

**No ejecutado:** commit, push, deploy, merge, sincronización de Firestore, cambios de flags, servicios de campaña. No se inventaron textos legales, reglas de crédito, marca ni copy de cierre.

## Lista corta priorizada

1. **Eliminar:** rewriter de `skip_greeting`, tabla FAQ incrustada, bloque muerto `credit_matrix_rules`. (hecho local)
2. **Mover a código/datos:** gate de gas (hecho); gate de matriz completa, copy de cierre y texto legal único (propuestos, requieren decisión); `inicial`/`vivienda` al esquema o fuera del prompt.
3. **Reescribir prompt:** sólo después de decisión de dueño: excepción 4/350, relación copy/pregunta, marca y Habeas. No añadir más reglas compensatorias.
4. **No tocar:** URL-Lock, parser de catálogo, matriz de 8 campos, consentimiento verificado, lógica de bandas 499/500/749/750, fallback humano y resets.

## Veredicto de cierre

Auditoría y cambio candidato local completos para los defectos deterministas. La política que falta no se sustituyó por prosa: las decisiones de autoridad quedan explícitas, con opciones, dueño y consecuencia. No hay efecto en Firestore, producción ni CI remoto.
