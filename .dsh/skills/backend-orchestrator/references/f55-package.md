# F5.5 — Paquete de autorización de producción

9 campos. Si un campo obligatorio queda `NO VERIFICADO`, no hay GO.

```json
{
  "ticket_id": "[ID]",
  "sha_beta": "[SHA_BETA_40_HEX]",
  "sha_base_main": "[SHA_MAIN_40_HEX]",
  "que_soluciona": "Problema concreto, evidencia, resultado verificado; alcance y no-alcance.",
  "implicacion_positiva": "Beneficio concreto, destinatarios, qué mejora; solo evidencia; trade-offs positivos.",
  "implicacion_negativa": "Riesgos, regresiones, costos, deuda, efectos secundarios, irreversibilidad; mitigaciones.",
  "evidencia": {
    "f5": "CERTIFIED_SHA; eval + pytest ×2 + sync + tag; F4.5/F3.5; push beta; sha_beta.",
    "beta_live": "Escenarios, PASS/FAIL, timestamps, logs, correlation IDs, responsable, known issues.",
    "review": "F3.5 + F4.5 + críticos=0 + condiciones satisfechas.",
    "ci": "Checks requeridos, diff, tests y migrations/config para el SHA propuesto.",
    "rollback": "Revert SHA; feature flag; restore; owner; monitoring.",
    "c6": "STATE + ROADMAP + DOCUMENTO_MAESTRO cuando aplique; versión/tag; sin reescribir historia.",
    "alcance": "C4 verificado; sin protected files; sin secretos; sin C5; deploy incluido o excluido."
  },
  "recomendacion": "GO | NO GO | GO con condiciones",
  "orden_literal_requerida": "AUTORIZO PRODUCCIÓN beta→main; ticket=<ticket_id>; sha_beta=<SHA_BETA_40_HEX>; confirmo F5.5"
}
```

Orden literal exacta, con valores concretos, emitida por Tobias en un turno propio: AUTORIZO PRODUCCIÓN beta→main; ticket=<ticket_id>; sha_beta=<SHA_BETA_40_HEX>; confirmo F5.5 No la sustituyen F5_PUSH_OK, Allow once, un ticket previo, F4.5, CI ni una aprobación de Beta. Si recomendacion = NO GO, no hay promoción aunque llegue una orden literal, salvo nuevo paquete actualizado y nueva orden.
