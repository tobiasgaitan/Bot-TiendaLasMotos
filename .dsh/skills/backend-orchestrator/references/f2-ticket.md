# F2 — Ticket a PLANNER

Usar cuando el fallo reside en código o infraestructura. No usar para prompts (F1). El ticket no debe indicar carpetas exactas, código ni solución.

```json
{
  "ticket_id": "[BOT-...]",
  "priority": "CRITICAL|HIGH|LOW",
  "type": "ARCHITECTURE_DESIGN|REGRESSION_ANALYSIS",
  "detected_problem": "Problema concreto observado, sin causa raíz asumida.",
  "system_objective": "Resultado verificable que debe lograr el sistema.",
  "auditor_hypothesis": "Hipótesis del auditor, explícitamente falible.",
  "evidence": [
    {
      "kind": "file|command|test|log|remote",
      "ref": "path:line | comando | URL",
      "observed": "Salida o hecho observado",
      "timestamp": "YYYY-MM-DDTHH:MM:SSZ"
    }
  ],
  "alternative_causes": [
    "Causa alternativa 1 y cómo verificarla",
    "Causa alternativa 2 y cómo verificarla"
  ],
  "planner_directives": [
    "Validar con evidencia física.",
    "Buscar causas alternativas.",
    "Prohibido codificar o modificar.",
    "Entregar plan de diseño arquitectónico en español."
  ],
  "mandatory_conditions": [
    "Condición obligatoria para aceptar el plan"
  ],
  "conditional_conditions": [
    "Condición condicional"
  ],
  "c5_findings": [
    {
      "id": "C5-...",
      "severity": "CRITICAL|HIGH|MEDIUM|LOW",
      "finding": "Hallazgo",
      "impact": "Impacto",
      "proposal": "Propuesta",
      "condition": "Condición"
    }
  ],
  "not_verified": [
    "Dato no verificado y motivo"
  ],
  "scope": {
    "in": ["..."],
    "out": ["..."]
  }
}
```

Reglas: no incluir código, carpetas exactas ni solución de implementación; incluir evidencia, hipótesis, causas alternativas, condiciones, C5 y no verificado. planner_directives es obligatorio.
