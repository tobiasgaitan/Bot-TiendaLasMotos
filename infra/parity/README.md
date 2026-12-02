# Paridad financiera 154V2 — artefactos offline

[BOT-BUILD-FINANCIAL-PARITY-154V2]

Este directorio contiene el oráculo de paridad entre el motor financiero del
bot (`app/services/financial_service.py`) y la cascada literal del simulador
web oficial (`calculateQuote`, módulo `3848` del bundle Next.js).

El gate es **100 % offline**: no consulta Firestore, no descarga el bundle y no
usa credenciales. Por eso puede ejecutarse dentro del build de Docker y en
`deploy.sh` sin red.

## Fuente de verdad

| Capa | Artefacto | Origen |
|---|---|---|
| Motor web | `engine_chunk_68b11fb6.min.js` | `https://tiendalasmotos.com/_next/static/chunks/68b11fb6d3aea1f8.js` |
| Módulo extraído | `engine_module_3848.min.js` | módulo `3848` (`calculateQuote`) del chunk anterior |
| Configuración | `config_snapshot_154v2.json` | `financial_config/general/{global_params,financieras/brilla,financieras/banco_bogota}` |
| Capturas Tier A | `captures_154v2.json` | salidas oficiales del motor web (Apache 160, 12/24/36/48 m) |
| Referencia Python | `reference_calculator_154v2.py` | port literal de `calculateQuote` (sin imports de `app.*`) |
| Golden Tier B | `golden_154v2.json` | 6 plazos × 2 entidades × 2 motos (24 vectores) |
| Gate | `parity_gate_154v2.py` | compara las tres capas + invariantes |
| Refresco | `refresh_154v2.py` | descarga/actualiza snapshot, capturas y golden |

Hashes vigentes:

- chunk: `0c89ec07b6ecc8dd8925fc4a9f611f79601a7a48fb09a5ef14c45e52dd96dce0`
- módulo 3848: `370b22790888f74c3b6838c4e87434ab2b30a15f2e6e117bf8e54370b4a0bd6e`

El gate falla cerrado (`exit 2`) si cualquiera de estos hashes deja de coincidir
con el snapshot. Eso evita certificar contra un motor web distinto al capturado.

## Contrato del motor literal

```
base  = precio - inicial
if financeDocsAndSoat: base += matricula + documentation_fee
if fngRate > 0:        fng = round(base * fngRate / 100); base += fng
if managementRate > 0: gestion = round(base * managementRate / 100)
P2    = base + gestion
if coverageRate > 0:   cobertura = round(P2 * coverageRate / 100)
pmt   = anualidad(P2, interestRate / 100, plazo)   # P2, NO P2 + cobertura
cuota_ano_1      = round(pmt + seguro + desempleo + round(cobertura / 12))
cuota_ano_2_plus = round(pmt + seguro + desempleo)
total            = inicial + (pmt + seguro + desempleo) * plazo + cobertura
```

- `precio` es el precio de lista **neto de matrícula** (convención web
  `moto.precio`). El helper del bot resta la matrícula del precio de catálogo
  antes de llamar al motor; por eso el motor recibe el precio neto.
- `js_round(x) = floor(x + 0.5)` (ECMAScript `Math.round`).
- `fixed_per_million` usa `ceil((monto / 1.000.000) * valor)`.
- FNG por defecto es `0.0`: nunca se aplica `20.66` si la entidad no lo declara.
- La cobertura se cobra una sola vez en `total`; la cuota del año 1 la incluye
  vía `round(cobertura / 12)` y la del año 2+ ya no.

### Excepción conocida H1 (`cc=0`)

El motor web busca la matrícula por `cc >= minCC` sin mirar `maxCC`, así que
`cc=0` elegiría la banda más alta. El bot conserva su guard SSOT de la banda
0-99 (`BOT-BUILD-200`). El helper de la Raider 125 (H1) queda fuera de alcance
de este ticket; el gate **no alimenta `cc=0`** y la excepción está acotada a ese
caso. Cualquier otro `cc` se compara contra la búsqueda literal.

## Ejecución

```bash
# Gate (falla con exit 1 si hay divergencia, exit 2 si falta un artefacto)
.venv/bin/python infra/parity/parity_gate_154v2.py --fail-on-divergence

# Solo reporte (no bloquea)
.venv/bin/python infra/parity/parity_gate_154v2.py --report-only

# Salida JSON para CI
.venv/bin/python infra/parity/parity_gate_154v2.py --json
```

En CI/Docker sin `.venv` local, sustituir por `uv run --no-sync python ...`.

Integración:

- `Dockerfile` etapa `parity`: el build de la imagen de runtime depende del
  marcador `/parity.ok`; si el gate falla, el build falla.
- `deploy.sh`: guard antes de cualquier llamada a GCP. Override de emergencia:
  `PARITY_SKIP=1 ./deploy.sh`.

## Refresco

```bash
# Todo (requiere red + ADC con lectura de Firestore + node)
uv run python infra/parity/refresh_154v2.py --download --firestore --node --reference

# Solo verificar hashes
uv run python infra/parity/refresh_154v2.py --check
```

`--download` actualiza el chunk y extrae el módulo 3848; `--firestore` refresca
el snapshot; `--node` re-ejecuta el módulo oficial y regenera las capturas Tier A;
`--reference` regenera el golden Tier B desde la referencia Python.

## Rollback

`global_params.parity_engine` acepta `"literal"` (default) o `"legacy"`.
`"legacy"` restaura el motor anterior de factores 24/36/48 sin cambiar el
contrato de salida (`cuota_mensual`, `total_pagar`, etc. siguen presentes).
