# BOT-E2E-COHERENCIA-JUAN-PABLO-BETA-002 — Matriz de validación beta

**Estado:** EJECUTADA — **RETENIDA**
**Ejecutado:** 2027-01-02 17:33–17:42 UTC
**Código beta:** `647e205714fcf1315a144de555370262c3aa9505`
**Evidencia de release:** `57b154a2120913039cd04333554a4a91aaded7e4`
**Revisión beta:** `bot-tiendalasmotos-beta-00593-2cf` (100%, Ready)
**Prompt:** 12.799 chars / `72a78a501246d092e5c38fdd0761f8a3df9b1f63481a06302dda3fc1698b1bc4`
**Número de prueba autorizado:** `+57***4288` (solo prospectos sintéticos; limpieza obligatoria)
**Evidencia desidentificada:** `docs/qa/evidence/BOT-E2E-COHERENCIA-JUAN-PABLO-BETA-002/evidencia_resultados.json`

## Reglas de ejecución

- No se modificó código, prompt, flags ni despliegue durante la validación.
- Cada escenario usó un prospecto sintético nuevo bajo el número autorizado.
- Un fallo se registra con salida literal y logs; no se superó por reintentos.
- Evidencia desidentificada, sin PII completa.

## Resultado por escenario

| Escenario | Estado | Resultado |
|---|---|---|
| M-01 Primer contacto normal | **FAIL** | 2/5 intentos PASS; 3/5 fallan (intermitente) |
| M-02 Control de crédito | **PASS** | `TVS RAIDER 125` único modelo/precio; recibo marcado |
| M-03 Habeas Data | **PASS** | Literal aprobado exacto, URL y “Sí”/👍 |
| M-04 Perfil 7/8 PHASE_3 | **PASS parcial / NO VERIFICADO gas-conflicto** | 7/8 y gas ausente preguntan sin cuota/cierre; conflicto no reproducido |
| M-05 Cierres R1–R4 | **PASS** | R1–R3 con instrucciones y copy final literal; R4 literal |
| M-06 Competencia | **FAIL** | Boxer sin pivote; NKD filtra razonamiento interno; Pulsar no reconocido |
| M-07 FAQ en perfilamiento | **PASS** | `query_faq` invocado; retoma pendiente; observación de duplicación |
| M-08 Plantilla legal/financiera | **PASS** | Followup 484 chars íntegro; negativa verificada por harness local |

## Detalle de escenarios

### M-01 — FAIL (HIGH)

Input exacto `Hola, quiero ver la TVS RAIDER 125`, 5 intentos independientes:

| Intento | Hora UTC | Juan Pablo/AUTECO | Recibo | Resultado |
|---|---|---|---|---|
| 1 | 17:34:05 | No | No (`paso1_delivered_at=null`) | FAIL |
| 2 | 17:34:31 | Sí | Sí (`TVS RAIDER 125`) | PASS |
| 3 | 17:34:55 | No | No | FAIL |
| 4 | 17:35:19 | Sí | Sí (`TVS RAIDER 125`) | PASS |
| 5 | 17:35:43 | No | No | FAIL |

Los 3 fallos comparten el mismo motivo de logs:
`[PASO1-RECEIPT-REJECT] moto='TVS RAIDER 125' reason=degraded_or_noncanonical_copy`.
En los 3 fallos el caption visible empieza directamente en `Ficha Tecnica: TVS RAIDER 125`,
sin “Juan Pablo” ni “AUTECO Las Motos”; la imagen y el precio sí se enviaron. Es
intermitente (3/5), no determinista. No se supera por mayoría: **M-01 FAIL**.

### M-02 — PASS

`Raider 125 a crédito`, prospecto nuevo:

- Caption: `Ficha Tecnica: TVS RAIDER 125`, precio `$8.579.999`;
- CRM: `moto_interest=TVS RAIDER 125`, `moto_interes=TVS RAIDER 125`;
- Inicial `$858,000`, cuota 24m `$466,353`, misma variante/precio;
- Recibo: `paso1_delivered_at` presente, `paso1_delivered_moto=TVS RAIDER 125`;
- Sin cruce con RACING.

### M-03 — PASS

El followup de M-02 contiene el literal exacto aprobado:
`Para hacer el estudio formal de tu crédito y darte las opciones de financiación, ¿me autorizas el tratamiento de tus datos personales de acuerdo con nuestra política de privacidad? (Política: https://tiendalasmotos.com/politica-de-privacidad). Solo confírmame con un 'Sí' o con un emoji de pulgar arriba (👍).`
Sin variantes viejas.

### M-04 — PASS parcial / NO VERIFICADO gas-conflicto

- 7/8 faltando `vivienda`: pregunta `¿Cuál es tu tipo de vivienda?`, sin score/cierre.
- Gas ausente (`tiene_gas_natural` falta): pregunta por gas natural, sin score/cierre.
- Gas en conflicto: el intento con CRM `No` y texto “Sí tengo gas natural” actualizó
  el CRM a `Sí` antes de la inferencia y cerró R1 (score 785); **no se reprodujo
  conflicto CRM vs argumento en vivo**.

### M-05 — PASS

- R1 (score 1000): link Banco de Bogotá + copy literal R1-R3, sin pregunta extra.
- R2 (score 560): solicitud Cédula/PPT + copy literal R1-R3.
- R3 (score 410, gas Sí): instrucción Brilla/recibos gas + copy literal R1-R3.
- R4 (score 410, gas No): literal R4 exacto, sin pregunta ni copy viejo.

### M-06 — FAIL (HIGH)

- `¿Tienen la Boxer?`: equivalencia de catálogo `TVS SPORT 100 ELS`; respuesta
  visible `No manejo la Boxer en nuestro catálogo...` sin pivot, sin precio ni
  ventaja; el egreso inyectó imagen de TVS SPORT 100 ELS bajo ese caption.
- `¿Tienen la NKD 125?`: respuesta visible filtra razonamiento interno/prompt
  (“Given the `moto_interest` is already set...”, “COMPETITOR PIVOTE...”,
  “REGLA DE ORO DEL PERFILAMIENTO...”) y contexto equivocado
  `VICTORY BOMBER 125 TK`.
- `¿Tienen la Pulsar 180?`: responde no conocer la referencia aunque el catálogo
  tiene `TVS APACHE 160 CARBURADA ABS` con `searchBy` pulsar; sin pivote.

### M-07 — PASS (observación LOW)

`¿Necesito codeudor?` en PHASE_3 con perfil parcial: `query_faq` invocado, sin
tabla incrustada obsoleta; retoma `¿Cuáles son tus ingresos mensuales?`.
Observación: la pregunta pendiente aparece duplicada dos veces por
re-inyección post-generación (`FAQ-ANCHOR-C`).

### M-08 — PASS

- Positivo beta: followup de cuota + Habeas mide 484 caracteres (>350) y llega
  íntegro con inicial, cuota y literal Habeas exacto.
- Negativo: `test_d03_texto_llm_que_imita_ancla_o_literal_no_exento` PASS en
  harness local (mismo SHA); no se disparó texto LLM imitador en beta.

## Hallazgos abiertos

1. **E2E-002-F1 — HIGH — M-01**: omisión intermitente de “Juan Pablo”/marca en
   primer contacto normal (3/5 intentos); recibo PASO 1 rechazado por
   `degraded_or_noncanonical_copy`. Requiere investigación de generación LLM
   y/o fallback determinista de identidad; no se corrige en este ticket.
2. **E2E-002-F2 — HIGH — M-06**: falla de pivote de competencia; fuga de
   razonamiento interno/contexto equivocado en NKD; Boxer sin pivote pese a
   equivalencia de catálogo; Pulsar declarado desconocido.

## Limpieza

- Limpieza por escenario y limpieza final del número autorizado: prospecto
  inexistente al cierre, historial 0, `processed_webhooks` finales eliminados
  (8), `whatsapp_delivery_events` finales 0. No se tocaron documentos
  preexistentes ajenos.

## Veredicto

**`[VALIDACIÓN BETA E2E: RETENIDA]`**

M-01 y M-06 en FAIL (HIGH). No se prepara paquete F5.5 ni se reanuda validación
completa hasta corregir y repetir los escenarios afectados.
