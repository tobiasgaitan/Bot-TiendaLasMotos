# Auditoría de coherencia conductual de Juan Pablo

Ticket `BOT-AUD-COHERENCIA-JUAN-PABLO-001`. Base `586d401` (`beta`).

| Archivo | Uso |
|---|---|
| [informe.md](informe.md) | Dictamen breve, hallazgos P1/P2, decisiones y límites |
| [contrato_conductual.json](contrato_conductual.json) | Afirmaciones atómicas con autoridad, precedencia, enforcement, evidencia y estado |
| [matriz_rutas.json](matriz_rutas.json) | Rutas, límites de score/gas, conducta esperada vs actual y casos de evaluación |
| [evidencia.json](evidencia.json) | Hashes, comandos, resultados de tests/mutaciones, snapshot de deployment |
| [rollback.md](rollback.md) | Reversión local y consideraciones si se llegara a desplegar |
| [cambio_candidato.diff](cambio_candidato.diff) | Diff exacto del candidato local |

El ticket no tocó Firestore, no hizo commit/push/deploy y no ejecutó una
elección de marca, texto legal, copy de cierre ni regla de crédito.
