# F4 — Ticket a BUILDER

Solo con plan F3 certificado. No incluir código fuente crudo. La autopsia de tests es obligatoria.

```json
{
  "ticket_id": "[BOT-BUILD-...]",
  "priority": "CRITICAL|HIGH|LOW",
  "type": "SURGICAL_REFACTORING|BUGFIX_EXECUTION",
  "system_objective": "Resultado verificable.",
  "approved_architecture_plan": "Plan F3 completo, íntegro, sin resumir.",
  "certified_sha": "[SHA_40_HEX]",
  "scope": {
    "in": ["..."],
    "out": ["..."]
  },
  "f3_conditions": {
    "mandatory": ["..."],
    "conditional": ["..."]
  },
  "required_test_autopsy": [
    "Tests ejecutados y resultado",
    "Tests no ejecutados y motivo",
    "Fallas, causa raíz y evidencia",
    "Regresiones y cobertura"
  ],
  "architectural_constraints": [
    "Inmutabilidad carácter por carácter fuera del fallo.",
    "logger.exception obligatorio en excepciones relevantes.",
    "Zero-Silent-Failures.",
    "No PII.",
    "No test relaxation.",
    "No tocar ai_brain.py, juan_pablo_personality.docx, prompts.py ni personality.json.",
    "No hallazgos C5.",
    "No push/main antes de gates."
  ],
  "required_verification_command": "npx agent-cli eval",
  "post_build_gate": [
    "pytest ×2",
    "npx agent-cli eval con Score >= 0.9",
    "F4.5 externo"
  ],
  "c5_findings": [],
  "not_verified": []
}
```

Reglas: el builder no rediseña, no renombra fuera de alcance, no borra ni desactiva tests para pasar. Tests nuevos o pins son aditivos. Si un test es incorrecto, se corrige abiertamente con evidencia, sin cambiar el requisito sin acuerdo.
