# @tiendalasmotos/dsh-agent-presets

Bundle Cordis con los presets de la cadena backend de Tienda Las Motos para
DeepSeek Harness (DSH). Versión **0.2.2**.

- Ticket de diseño: `BOT-PLAN-HARNESS-SUBAGENT-MODELS-002` (certificado F3).
- Ticket de build: `BOT-BUILD-HARNESS-PRESETS-V020-001`.
- Ticket de cambio de modelo: `BOT-PLAN-HARNESS-PRESETS-V021-001` (certificado F3).
- Ticket de build v0.2.1: `BOT-BUILD-HARNESS-PRESETS-V021-001`.
- Ticket de diseño v0.2.2: `BOT-PLAN-HARNESS-PRESETS-CONSUMO-006` (certificado F3).
- Ticket de build v0.2.2: `BOT-BUILD-HARNESS-PRESETS-CONSUMO-006`.

El bundle declara un único patch (`cordis.patch.yml`) con seis filas
`@deepseek-ai/dsh-agent-preset` y, dentro del preset del orquestador, cuatro
instancias de `@deepseek-ai/dsh-tool-subagent` para delegación por rol.

## Contenido

| Archivo | Rol |
|---|---|
| `package.json` | Manifiesto, `engines.dsh`, peers y declaración `dsh.bundle.patch` |
| `cordis.patch.yml` | Seis presets + cuatro tools de delegación |
| `README.md` | Este documento |

## Matriz rol → (provider, model)

Solo pares exactos del pool del perfil. El preset **no admite campo `model`**:
el modelo por rol se fija en `agentOptions` de cada instancia de
`dsh-tool-subagent`.

| Rol | Preset (`config.id`) | Provider | Model | `maxTokens` |
|---|---|---|---|---|
| Orquestador | `backend-orchestrator` | `deepseek-account` | `deepseek-flash` | — (sesión) |
| Planner | `backend-planner` | `opencode` | `deepseek-v4.1-flash` | 32000 |
| Builder | `backend-builder` | `opencode` | `muse-ember-1.0` | 65536 |
| Reviewer | `backend-reviewer` | `opencode` | `qwen3.8-omni-flash` | 32768 |
| Tester | `backend-tester` | `opencode` | `muse-ember-1.0` | 32768 |
| Sensor | `automation-sensor` | `deepseek-account` | `deepseek-flash` | — (sesión) |

El orquestador y el sensor no pueden fijar modelo en el preset (el schema de
`dsh-agent-preset` no tiene campo `model` y el schedule no lo acepta al crear
la sesión): heredan el default global `deepseek-account/deepseek-flash`,
definido en el patch del perfil (`agent-default-model`), no en este bundle.

Todos los delegados usan IDs de consumo (sin sufijo `-free`). Nunca usar el
display name como ID: "DeepSeek V4.1 Flash 1017" es el nombre visible de
`deepseek-v4.1-flash`; pedir `deepseek-v4.1-flash-1017` devuelve 404.

`reasoningEffort` se omite a propósito: sin effort, cada adaptador usa su
default y se evita `UNSUPPORTED_REASONING_EFFORT` en modelos que no lo soportan.

## Presets

| Preset | fs | bash | jobs | skill | subagent-control | delegaciones |
|---|---|---|---|---|---|---|
| `backend-orchestrator` | read-only | — | — | ✓ | ✓ (`interrupt: false`) | 4 |
| `backend-planner` | read-only | — | — | ✓ | — | — |
| `backend-builder` | completo | ✓ | ✓ | ✓ | — | — |
| `backend-reviewer` | read-only | — | — | ✓ | — | — |
| `backend-tester` | read-only, sin imágenes | ✓ acotado | — | ✓ | — | — |
| `automation-sensor` | read-only | — | — | ✓ | — | — |

`read-only` en `tool-fs` significa `read: true`, `readImage: true`,
`write: false`, `edit: false`, `applyPatch: false`.

El orquestador monta únicamente cuatro tools de delegación:
`delegate_planner`, `delegate_builder`, `delegate_reviewer`, `delegate_tester`.
No monta `subagent` ni `subagent_fork`, así que no existe delegación genérica.

### Contrato de las tools de rol

Las cuatro comparten:

```yaml
provider: spawn
modelSelection: false
modelDiscovery: false
agentPreset: <rol>
maxDepth: 1
agentOptions: { provider, model, maxTokens }
```

- `modelSelection: false` elimina los parámetros de ruta: el hijo no puede
  elegir otro modelo.
- `agentOptions` es configuración de instancia y **no** se valida contra la
  allowlist `allowedModels` del perfil; solo el provider/model enviado por el
  modelo en la llamada pasa por esa política.
- `maxTokens` se fija para no heredar el máximo del padre (`deepseek-flash`,
  384000) ni exceder el máximo declarado de cada modelo: `deepseek-v4.1-flash`
  384000, `muse-ember-1.0` 270000, `qwen3.8-omni-flash` 131072.

## Límites conocidos

1. **Tester no es read-only duro.** `tool-bash` no tiene allowlist de comandos
   (solo `enableRunInBackground` y `promoteOnTimeout`) y el sandbox del hijo se
   hereda del padre (`workspace-write`). La contención es persona + approval +
   auditoría. Endurecerlo requiere un plugin guard de shell (fuera de v0.2.2).
2. **Reviewer no puede generar diffs.** Al no tener bash, `git diff` no está
   disponible: el orquestador debe pasarle el diff o la evidencia en el prompt.
3. **Sensor inerte en el schedule actual.** `schedule-eb778b1d-...` apunta a una
   sesión con preset `standard` y modelo `deepseek-account/deepseek-flash`; el
   preset `automation-sensor` solo aplica a schedules futuros. La restricción
   actual es prompt-level.
4. **`maxDepth` por defecto es 1.** Los hijos de rol no pueden delegar a su vez;
   para ello habría que subir `maxDepth` y `maxActiveSubagents`.
5. **El modelo de un hijo se puede cambiar después** desde la UI
   (`selectModelByUser`). La matriz es el valor inicial, no un candado.
6. **Preset bloqueado tras el primer turno.** Una sesión no puede cambiar de
   preset una vez que un turno corrió bajo el preset grabado.
7. **`seaglass-alpha-free` deprecado (410).** Ya no figura en el catálogo vivo
   del gateway OpenCode. No usarlo ni como default ni como `agentOptions`.
   El arreglo se hizo vía el default global (B: `deepseek-account/deepseek-flash`)
   en el perfil, no en este bundle.
8. **Tier gratuito con cupo diario (429).** Los IDs `-free` comparten la misma
   credencial `OPENCODE_API_KEY` y el mismo endpoint que los de consumo; al
   agotarse el cupo gratuito, el gateway responde 429 `FreeUsageLimitError`
   aunque haya saldo. Saldo insuficiente = 402; sin entitlement Go = 403.
9. **Precio de `deepseek-flash` (default B).** El catálogo pi-ai empaquetado
   lo declara a $0.30 in / $1.20 out (cache read $0.006) por 1M; la ruta
   `deepseek-account` toma nombre, ctx y capacidades del listing vivo de la
   cuenta, que es la autoridad en runtime. Los IDs de consumo OpenCode sí
   aparecen en la consola de OpenCode (columna ID), pero `deepseek-flash` de
   la cuenta no es un modelo de esa consola: para reconciliar el coste, tomar
   el precio del listing de la cuenta / factura DeepSeek, no el de OpenCode.

## Auditoría de delegación y modelo efectivo

En el log del padre:

```bash
zstd -dc ~/.dsh/sessions/<slug>/<parent-id>/session.v4.jsonl.zstd \
  | jq -c 'select(.type=="subagent/start") | {child:.data.id, provider:.data.provider}'
```

En el log del hijo:

```bash
zstd -dc ~/.dsh/sessions/<slug>/<child-id>/session.v4.jsonl.zstd \
  | jq -c 'select(.type=="request/header") | .data.header.config' | head -1
```

Detección de desvíos:

| Síntoma | Causa probable | Acción |
|---|---|---|
| Ruta del hijo distinta de la matriz | Override de perfil, bundle viejo o `agentOptions` editado | Comparar patch del bundle y del perfil |
| `agentPreset` del hijo distinto del rol | Fila `tool-subagent` mal configurada | Corregir `agentPreset` |
| Aparece `subagent`/`subagent_fork` en el orquestador | Override de perfil o fuga de composición | Auditar la fila del preset |
| Modelo cambiado en caliente | `selectModelByUser` desde la UI | Auditar el header efectivo, no solo el YAML |

`list_agents`, `send_message`, `interrupt_agent` y `wait_agent` vienen de
`dsh-tool-subagent-control`; ninguno selecciona modelo.

## Reconciliación bundle ↔ perfil

Precedencia: home patch > patch del perfil > bundle.

Reglas:

1. **Fuente única de verdad:** este `cordis.patch.yml`, versionado en git.
2. **La UI no edita presets.** Un override del perfil reemplaza el
   `config.plugins` completo de la fila y bloquea las mejoras del bundle.
3. **Cambiar el modelo de un rol** = PR al bundle + bump de versión +
   reinstalación desde `plugin_manager`. La UI no puede cambiar el modelo de un
   preset.
4. **Antes de cada upgrade:** auditar overrides por id de fila
   (`preset-backend-*`, `preset-automation-sensor`) y decidir explícitamente:
   descartarlos o incorporarlos al bundle.
5. **No renombrar `config.id`.** Las sesiones guardan ese id; un renombre rompe
   la reanudación en frío (`PRESET_UNAVAILABLE`).
6. **No reducir el pool de modelos** de `subagent-model-selection-settings`
   sin decisión de Tobias. En v0.2.2 el pool quedó en la lista final mínima
   `[opencode/deepseek-v4.1-flash, opencode/muse-ember-1.0,
   opencode/qwen3.8-omni-flash, deepseek-account/deepseek-flash]`.
7. **`agent-default-model` vive en el perfil, no en el bundle.** En v0.2.2 es
   `deepseek-account/deepseek-flash` (default B): cambiarlo afecta a todas
   las sesiones nuevas y automatizaciones del perfil.

Instalación y rollback:

- Instalar con `plugin_manager` → `install_bundle` (requiere
  `danger-full-access` o approval por llamada) usando
  `spec: "file:<ruta absoluta a este directorio>"` y
  `expected: { name: "@tiendalasmotos/dsh-agent-presets", version: "0.2.2" }`.
  Tras instalar: reiniciar DSH y abrir una sesión **nueva** (las sesiones
  existentes conservan preset/modelo grabados).
- Rollback: reinstalar 0.2.1 o `remove_bundle` + reiniciar. Las sesiones que
  grabaron un `config.id` `backend-*` no podrán reanudarse si el bundle
  desaparece. En el perfil, restaurar el backup previo; nunca volver a
  `seaglass-alpha-free` (410): el fallback seguro es
  `opencode/deepseek-v4.1-flash`.
