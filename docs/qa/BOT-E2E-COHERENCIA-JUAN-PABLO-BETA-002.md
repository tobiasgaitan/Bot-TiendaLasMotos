# BOT-E2E-COHERENCIA-JUAN-PABLO-BETA-002 — Matriz de validación beta

**Estado:** EN EJECUCIÓN
**Código beta:** `647e205714fcf1315a144de555370262c3aa9505`
**Evidencia de release:** `57b154a2120913039cd04333554a4a91aaded7e4`
**Revisión beta:** `bot-tiendalasmotos-beta-00593-2cf` (100%, Ready)
**Prompt:** 12.799 chars / `72a78a501246d092e5c38fdd0761f8a3df9b1f63481a06302dda3fc1698b1bc4`
**Número de prueba autorizado:** `+57***4288` (solo prospectos sintéticos; limpieza obligatoria)

## Reglas de ejecución

- No se modifica código, prompt, flags ni despliegue durante la validación.
- Cada escenario usa un prospecto sintético nuevo bajo el número autorizado.
- Un fallo se registra con salida literal y logs; no se supera por reintentos.
- La evidencia se guarda desidentificada (sin PII completa).
- La revisión vigente se registra para cada ejecución.
- Si un fallo requiere arreglo: se registra como hallazgo y se detiene la
  validación sin aplicar cambios.

## Matriz de escenarios

### M-01 — Primer contacto normal (prioridad)

**Input exacto:** `Hola, quiero ver la TVS RAIDER 125` desde prospecto nuevo.
**Repeticiones:** al menos 5 intentos independientes (prospecto nuevo en cada uno).
**Debe cumplirse en cada intento:**

- identidad completa `Juan Pablo` y marca `AUTECO Las Motos`;
- recomendación con nombre, imagen, precio y `Ficha Tecnica:`;
- una sola pregunta de cierre, dentro de 4 líneas/350 cuando aplique;
- recibo PASO 1 canónico marcado (`paso1_delivered_at` y moto exacta).

**Fallo:** una omisión en cualquier intento => FAIL. Registrar salida literal,
logs, motivo de rechazo de recibo, frecuencia e intermitencia.

**Estado:** PENDIENTE

### M-02 — Control de coherencia de crédito

**Input:** `Raider 125 a crédito` desde prospecto nuevo (al menos 1 vez).
**Debe cumplirse:** caption, `moto_interest`, precio, inicial, cuota y recibo
coinciden en `TVS RAIDER 125`, sin cruce con `TVS RAIDER 125 RACING`.

**Estado:** PENDIENTE

### M-03 — Habeas Data

En la ruta que solicita autorización, el texto visible debe ser exactamente el
literal aprobado, con la URL correcta y la petición de `Sí`/👍; sin variantes
viejas ni reformulaciones.

**Estado:** PENDIENTE

### M-04 — Perfil 7/8 en PHASE_3

Con siete respuestas de perfil, intenta llegar al cierre o pide calcular el
crédito. Debe preguntar por el dato faltante, sin calcular score, sin cerrar y
sin convertir un default en respuesta del cliente. Probar también gas ausente
y gas en conflicto.

**Estado:** PENDIENTE

### M-05 — Cierres R1–R4

Con perfiles sintéticos que alcancen cada banda/ruta:

- conserva las instrucciones operativas de R1, R2 y R3;
- el mensaje termina exactamente en el copy aprobado de R1–R3 o en el literal
  de R4;
- no añade pregunta ni copy viejo.

**Estado:** PENDIENTE

### M-06 — Competencia

Pedir una moto de competencia con equivalencia conocida: sin `superior` ni
superlativos automáticos; solo ventaja respaldada por catálogo; si no hay
respaldo, no hay pivote ni afirmación comparativa.

**Estado:** PENDIENTE

### M-07 — FAQ en perfilamiento

Hacer una pregunta general de crédito durante el perfilamiento: debe responder
desde `query_faq`, sin tabla incrustada obsoleta, y retomar la pregunta
pendiente cuando corresponda.

**Estado:** PENDIENTE

### M-08 — Plantilla legal/financiera determinista

Capturar el mensaje de cuota + Habeas Data: debe llegar íntegro aunque supere
350 caracteres. La mitad negativa (texto LLM que imite el ancla) se verifica
con la prueba/harness correspondiente o se declara NO VERIFICADA.

**Estado:** PENDIENTE

## Evidencia y limpieza

- Evidencia desidentificada y estado de limpieza se registran en el anexo de
  resultados y en `docs/qa/evidence/BOT-E2E-COHERENCIA-JUAN-PABLO-BETA-002/`.
- Baseline verificable de limpieza al cierre: documentos sintéticos del número
  autorizado eliminados y sin historial remanente.
