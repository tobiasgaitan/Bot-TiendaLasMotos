# BOT-RELEASE-E2E-01-COHERENCIA-MOTO-001 — Cierre de release beta

**Fecha:** 2027-01-02
**Alcance:** release beta de la corrección E2E-01/002 (`647e205714fcf1315a144de555370262c3aa9505`).
**Estado:** release beta desplegado y verificado para M-02; validación E2E amplia NO completa.
**Autorización explícita:** Tobias autorizó commit, push a beta y deploy; número de prueba autorizado `+57***4288`.

## 1. Commit y QA

- Base: `38ffe671e46daeb43e69c4cee909a18d38326b46`.
- Commit de release: `647e205714fcf1315a144de555370262c3aa9505` en `beta`.
- Push normal por `origin beta` (sin `--no-verify`); QA gate local PASS.
- Suite completa: **2100 passed, 0 failed, 2 subtests passed, 1 warning**.
- Workflow `Deploy Beta to Cloud Run`: run `53320627614`,
  `https://github.com/tobiasgaitan/Bot-TiendaLasMotos/actions/runs/53320627614`,
  `headSha=647e205714fcf1315a144de555370262c3aa9505`, `qa` y `deploy` success.

## 2. Cloud Run beta

| Campo | Valor |
|---|---|
| Revisión anterior | `bot-tiendalasmotos-beta-00592-4dv` |
| Revisión nueva | `bot-tiendalasmotos-beta-00593-2cf` |
| Ready | `True` |
| Tráfico | `100%` a la nueva revisión |
| Imagen | `sha256:bb1be159e018e0ae386fceac207407857fadccf312b42ae8a277156ca12f1f11` |
| Servicio URL | `https://bot-tiendalasmotos-beta-mbdlq5hwgq-uc.a.run.app` |

Health: `healthy`, `catalog_items=49`, `catalog_ready=true`,
`genai_client_ready=true`, `memory_service_ready=true`, `readiness_phase=ready`.
Logs de arranque: `CONFIGURATION LOADED`, `Application startup complete`,
`STARTUP TCP probe succeeded`; sin errores de arranque.

Prompt: local y remoto `12799` chars /
`72a78a501246d092e5c38fdd0761f8a3df9b1f63481a06302dda3fc1698b1bc4`;
paridad byte-exacta, sin deriva. No se sincronizó ni escribió configuración en
Firestore durante el release.

## 3. Verificación E2E beta

- **M-02 PASS** (prospecto nuevo, `Raider 125 a crédito`):
  - Caption: `Ficha Tecnica: TVS RAIDER 125`, precio `$8.579.999`;
  - CRM: `moto_interest=TVS RAIDER 125`, `moto_interes=TVS RAIDER 125`;
  - Inicial `$858.000`, cuota 24m `$466.353`, misma variante/precio;
  - Recibo: `paso1_delivered_at` presente, `paso1_delivered_moto=TVS RAIDER 125`;
  - Gate de orden: `status=delivered waited_ms=2637`, followup despachado;
  - Sin cruce 125/RACING.
- **M-01/M-03/M-04…M-08:** no definidos en el repositorio; no se declaran PASS.
  Sonda exploratoria M-01 con “Hola, quiero ver la TVS RAIDER 125” entregó
  imagen+caption con precio/modelo correctos, pero el LLM omitió “Juan Pablo”
  y el recibo se rechazó por copy no canónico; no se usa para declarar M-01.
  La validación completa queda pendiente.

## 4. Limpieza y rollback

- Documentos de prueba del número autorizado limpiados: 1 prospecto,
  576 `processed_webhooks`, 163 `whatsapp_delivery_events`; prospecto no existe
  al cierre y no queda historial.
- Rollback preparado, **no ejecutado**: `bot-tiendalasmotos-beta-00592-4dv`
  sigue Ready. Si hubiera fallo de health/QA/E2E se devuelve 100% a esa
  revisión; el prompt no se toca.
- Sin cambios en `main`, producción, flags, D-01…D-07, R1–R4 ni Habeas Data;
  F5.5 no iniciado.
