"""
[BOT-BUILD-FRONTERA-WEB-CONSENT-001] Gate determinista de elegibilidad para la
campaña saliente (empuje por template de Meta iniciado por el bot).

WHY: `_preflight_targets` admitía como target de campaña cualquier prospecto
PENDING sin leer `habeas_data_accepted`. Un lead importado masivamente —que
según el contrato web puede carecer de consentimiento Habeas Data— podía
recibir marketing saliente sin consentimiento verificable. El embudo
conversacional ya retiene en PHASE_2_HABEAS_DATA; este módulo cubre la ruta
saliente, que corre ANTES de cualquier conversación.

Doctrina (fail-closed, espejo de la doctrina 168 pero pre-conversacional):
  - Elegible solo si `habeas_data_accepted is True` Y existe evidencia de
    aceptación persistida en el documento:
      * `habeas_data_accepted_source == HABEAS_CONSENT_SOURCE`, o
      * `habeas_data_accepted_at` presente (timestamp de aceptación).
  - `habeas_data_accepted_sent=True` NO acredita aceptación: deriva solo de
    que el link de la política estuvo en la conversación (ai_brain.py:5193-5197)
    y `_determine_funnel_phase` lo usa como `consent_evidence` junto con
    `is_accepted` verificado, jamás como sustituto.
  - La exención legacy nombre+ciudad de `paso1_gate` NO aplica al push de
    campaña (decisión D3 del plan): sin source marker ni timestamp no hay
    consentimiento demostrable.
  - Hook de edad (`age_required`) queda wired pero APAGADO por defecto (D2):
    el campo `edad` no existe en ningún prospecto y activarlo exige ticket de
    producto que defina la fuente del dato.

Módulo puro: sin I/O, sin LLM, sin prompts, sin dependencia de ai_brain.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Optional

from app.services import paso1_gate

MIN_AGE = 18


@dataclass(frozen=True)
class EligibilityResult:
    """Resultado determinista del gate (sin PII en `detail`)."""

    eligible: bool
    reason: str = ""
    detail: str = ""


def _has_accepted_at(value: Any) -> bool:
    """True si `habeas_data_accepted_at` contiene un timestamp persistido."""
    if value is None or isinstance(value, bool):
        return False
    if isinstance(value, str):
        return bool(value.strip())
    # Firestore devuelve DatetimeWithNanoseconds (subclase de datetime).
    return hasattr(value, "isoformat")


def _has_persisted_acceptance_evidence(prospect_data: dict[str, Any]) -> bool:
    """Evidencia persistida de aceptación: source marker canónico o timestamp.

    `habeas_data_accepted_sent` se ignora deliberadamente: solo acredita que el
    script legal fue enviado, no que el usuario lo aceptó.
    """
    source = str(prospect_data.get("habeas_data_accepted_source") or "").strip()
    if source == paso1_gate.HABEAS_CONSENT_SOURCE:
        return True
    return _has_accepted_at(prospect_data.get("habeas_data_accepted_at"))


def evaluate_campaign_eligibility(
    prospect_data: Optional[dict[str, Any]],
    *,
    consent_required: bool = True,
    age_required: bool = False,
) -> EligibilityResult:
    """Evalúa elegibilidad de un prospecto para campaña saliente.

    Args:
        prospect_data: documento del prospecto (dict plano).
        consent_required: default seguro True; False es SOLO rollback
            autorizado y documentado del flag `CAMPAIGN_CONSENT_GATE_ENABLED`.
        age_required: hook de edad; default False en v1 (D2).

    Returns:
        EligibilityResult con `eligible=False` y `reason` determinista ante
        cualquier dato faltante o ambiguo (fail-closed).
    """
    data = prospect_data if isinstance(prospect_data, dict) else {}

    if consent_required:
        if data.get("habeas_data_accepted") is not True:
            return EligibilityResult(
                eligible=False,
                reason="missing_consent",
                detail="habeas_data_accepted is not True",
            )
        if not _has_persisted_acceptance_evidence(data):
            return EligibilityResult(
                eligible=False,
                reason="consent_without_evidence",
                detail=(
                    "habeas_data_accepted True without persisted source marker "
                    "or accepted_at"
                ),
            )

    if age_required:
        edad = data.get("edad")
        if edad in (None, ""):
            return EligibilityResult(
                eligible=False,
                reason="missing_age",
                detail="edad is not persisted",
            )
        if isinstance(edad, bool) or not isinstance(edad, int) or edad < MIN_AGE:
            return EligibilityResult(
                eligible=False,
                reason="minor",
                detail="edad is not an integer >= 18",
            )

    return EligibilityResult(eligible=True)
