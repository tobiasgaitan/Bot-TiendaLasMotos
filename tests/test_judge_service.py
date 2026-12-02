import pytest
import asyncio
from unittest.mock import MagicMock, AsyncMock, patch
from app.services.judge_service import JudgeService
from app.services.scoring_service import ScoringService

@pytest.fixture
def judge_service():
    # Mock cerebro_ia to avoid actual API calls during basic tests
    mock_cerebro = MagicMock()
    service = JudgeService(cerebro_ia=mock_cerebro)
    # Disable semantic audit by default for unit tests
    service._client = None
    return service

@pytest.mark.asyncio
async def test_judge_visual_lock_fail(judge_service):
    # Mention bike but no price
    response = "Te recomiendo la TVS Apache 160, es una excelente moto."
    approved, reason = await judge_service.analyze_response("hola", response)
    assert not approved
    assert "C1_VISUAL_LOCK" in reason
    assert "precio" in reason.lower()

@pytest.mark.asyncio
async def test_judge_visual_lock_fail_image(judge_service):
    # Mention bike and price but no image
    response = "Te recomiendo la TVS Apache 160 por solo $8.990.000."
    approved, reason = await judge_service.analyze_response("hola", response)
    assert not approved
    assert "C1_VISUAL_LOCK" in reason
    assert "imagen" in reason.lower()

@pytest.mark.asyncio
async def test_judge_visual_lock_success(judge_service):
    # Mention bike, price and image
    response = "Te recomiendo la TVS Apache 160 por solo $8.990.000. ![moto](https://link.com/foto.jpg)"
    approved, reason = await judge_service.analyze_response("hola", response)
    assert approved

@pytest.mark.asyncio
async def test_judge_one_question_rule(judge_service):
    # Three questions to trigger the C5 rule (limit is 2)
    response = "¿Cómo estás? ¿Te interesa alguna moto? ¿Cuál es tu presupuesto?"
    approved, reason = await judge_service.analyze_response("hola", response)
    assert not approved
    assert "C5_TWO_QUESTION_RULE" in reason

@pytest.mark.asyncio
async def test_judge_habeas_data_accepted_violation(judge_service):
    # Profiling without habeas data
    response = "¿En qué trabajas actualmente?"
    prospect_data = {"habeas_data_accepted": False}
    approved, reason = await judge_service.analyze_response("hola", response, prospect_data=prospect_data)
    assert not approved
    assert "C3_HABEAS_DATA_VIOLATION" in reason

@pytest.mark.asyncio
async def test_judge_city_discovery_fail(judge_service):
    # Move to credit without city
    # [BOT-BUILD-ETAPA3-POST-RESET-C9-GRACE-001] El historial incluye el turno
    # actual; C9 exige >= 2 mensajes legítimos de usuario para disparar.
    response = "Para iniciar tu crédito necesito unos datos."
    prospect_data = {"ciudad": ""}
    history = [
        {"role": "user", "content": "hola"},
        {"role": "user", "content": "financiar"},
    ]
    approved, reason = await judge_service.analyze_response("financiar", response, prospect_data=prospect_data, history=history)
    assert not approved
    assert "C9_CITY_MISSING" in reason

@pytest.mark.asyncio
async def test_judge_c9_condoned_first_legitimate_turn(judge_service):
    """
    [BOT-BUILD-ETAPA3-POST-RESET-C9-GRACE-001] Ventana de gracia de 1 turno.

    GIVEN: Un historial con exactamente 1 mensaje legítimo de usuario (el turno
    actual, post-reset o primer contacto) y prospect_data SIN ciudad.
    WHEN: La respuesta del bot habla de crédito (keyword de _detect_credit_advance).
    THEN: C9_CITY_MISSING se condona y la respuesta es APROBADA (los demás
    criterios permanecen activos y pasan).
    """
    response = "Claro, te cuento cómo funciona el crédito con nosotros."
    prospect_data = {"ciudad": ""}
    history = [
        {"role": "user", "content": "quiero financiar una moto"},
    ]
    approved, reason = await judge_service.analyze_response(
        "quiero financiar una moto", response, prospect_data=prospect_data, history=history
    )
    assert approved, f"C9 debió condonarse en el primer turno legítimo: {reason}"


@pytest.mark.asyncio
async def test_judge_c9_ignores_control_messages(judge_service):
    """
    [BOT-BUILD-ETAPA3-POST-RESET-C9-GRACE-001] Los mensajes de control NO cuentan
    para el umbral de C9 (semántica BOT-206: '/reset', notas de sistema y la
    confirmación de reinicio se excluyen; los mensajes 'model' nunca cuentan).

    GIVEN: Historial post-reset con '/reset' (user), confirmación (model), una
    nota '[System Note:' (user) y 1 solo mensaje legítimo (el turno actual).
    THEN: El conteo legítimo es 1 → C9 condonado.
    """
    response = "Te explico las opciones de crédito disponibles."
    prospect_data = {}
    history = [
        {"role": "user", "content": "/reset"},
        {"role": "model", "content": "✅ Tu sesión ha sido reiniciada por completo. Cuéntame, ¿en qué moto estás interesado?"},
        {"role": "user", "content": "[System Note: contexto restaurado]"},
        {"role": "user", "content": "cuánto es la cuota mensual"},
    ]
    approved, reason = await judge_service.analyze_response(
        "cuánto es la cuota mensual", response, prospect_data=prospect_data, history=history
    )
    assert approved, f"C9 debió condonarse: solo 1 mensaje legítimo tras excluir control: {reason}"


@pytest.mark.asyncio
async def test_judge_c9_reactivates_second_turn(judge_service):
    """
    [BOT-BUILD-ETAPA3-POST-RESET-C9-GRACE-001] Los dientes de C9: la gracia es de
    exactamente 1 turno.

    GIVEN: Un historial con 2 mensajes legítimos de usuario (2.º turno) y
    prospect_data SIN ciudad.
    WHEN: La respuesta del bot intenta avanzar a crédito.
    THEN: C9_CITY_MISSING RECHAZA — el criterio recupera plena vigencia.
    """
    response = "Para iniciar tu crédito necesito unos datos."
    prospect_data = {"ciudad": ""}
    history = [
        {"role": "user", "content": "hola"},
        {"role": "model", "content": "¡Hola! Soy Juan Pablo."},
        {"role": "user", "content": "quiero crédito"},
    ]
    approved, reason = await judge_service.analyze_response(
        "quiero crédito", response, prospect_data=prospect_data, history=history
    )
    assert not approved
    assert "C9_CITY_MISSING" in reason

@pytest.mark.asyncio
async def test_judge_brilla_protocol_fail(judge_service):
    # Brilla without requirements (gas present so C6 passes; C7 catches missing docs).
    response = "Podemos financiarte con Crédito Brilla."
    prospect_data = {
        "ciudad": "Cali",
        "score_resultado": 450,
        "tiene_gas_natural": "Sí",
    }
    approved, reason = await judge_service.analyze_response("brilla", response, prospect_data=prospect_data)
    assert not approved
    assert "C7_BRILLA_PROTOCOL" in reason

@pytest.mark.asyncio
async def test_judge_scoring_inconsistency(judge_service):
    # Low score recommending bank
    response = "Te recomiendo financiar con un Banco."
    prospect_data = {
        "ciudad": "Cali",
        "extracted": {
            "ocupacion": "informal",
            "datacredito": "reportado",
            "ingresos": "minimo"
        }
    }
    approved, reason = await judge_service.analyze_response("banco", response, prospect_data=prospect_data)
    assert not approved
    assert "C6_SCORING_INCONSISTENCY" in reason

@pytest.mark.asyncio
async def test_judge_link_check_fail(judge_service):
    # Unauthorized URL
    response = "Mira más en https://autecomobility.com/motos"
    approved, reason = await judge_service.analyze_response("ver mas", response)
    assert not approved
    assert "C8_CONVERSION_PATH" in reason
    assert "URL no autorizada" in reason


@pytest.mark.asyncio
async def test_c6_banco_ruta1_aprobada(judge_service):
    """
    [BOT-BUILD-LEGACY-JUDGE-012] Banco con score >= 750 (ruta 1) debe pasar C6.
    """
    response = "Con tu perfil puedes financiar con Banco de Bogotá."
    prospect_data = {"ciudad": "Cali", "score_resultado": 800, "tiene_gas_natural": "No"}
    approved, reason = await judge_service.analyze_response("banco", response, prospect_data=prospect_data)
    assert approved, reason


@pytest.mark.asyncio
async def test_c6_banco_banda_media_rechazada(judge_service):
    """
    [BOT-BUILD-LEGACY-JUDGE-012] Banco en banda 500-749 (ruta 2) debe ser
    rechazado por C6 (banda canónica R-A).
    """
    response = "Te recomiendo financiar con un Banco."
    prospect_data = {
        "ciudad": "Cali",
        "ocupacion": "independiente",
        "datacredito": "sin experiencia",
        "ingresos_mensuales": "1500000",
    }
    approved, reason = await judge_service.analyze_response("banco", response, prospect_data=prospect_data)
    assert not approved
    assert "C6_SCORING_INCONSISTENCY" in reason
    assert "R-A" in reason


@pytest.mark.asyncio
async def test_c6_brilla_sin_gas_rechazada(judge_service):
    """
    [BOT-BUILD-LEGACY-JUDGE-012] Brilla sin gas afirmativo (ruta != 3)
    debe ser rechazada por C6 (gate R-B).
    """
    response = "Puedes tramitar por Brilla."
    prospect_data = {"ciudad": "Cali", "score_resultado": 450, "tiene_gas_natural": "No"}
    approved, reason = await judge_service.analyze_response("brilla", response, prospect_data=prospect_data)
    assert not approved
    assert "C6_SCORING_INCONSISTENCY" in reason
    assert "R-B" in reason


@pytest.mark.asyncio
async def test_c6_brilla_con_gas_aprobada(judge_service):
    """
    [BOT-BUILD-LEGACY-JUDGE-012] Brilla con score <= 499 y gas afirmativo
    (ruta 3) debe pasar C6 y C7.
    """
    response = "Puedes tramitar por Brilla. Envíame tu cédula y los últimos recibos de gas."
    prospect_data = {"ciudad": "Cali", "score_resultado": 450, "tiene_gas_natural": "Sí"}
    approved, reason = await judge_service.analyze_response("brilla", response, prospect_data=prospect_data)
    assert approved, reason


@pytest.mark.asyncio
async def test_c6_score_resultado_prevalece_sobre_perfil(judge_service):
    """
    [BOT-BUILD-LEGACY-JUDGE-012] score_resultado autoritativo (AUD-SCORE-PERSIST-001)
    debe prevalecer sobre campos de perfil contradictorios.
    """
    response = "Te recomiendo financiar con un Banco."
    prospect_data = {
        "ciudad": "Cali",
        "score_resultado": 800,
        "ocupacion": "informal",
        "datacredito": "reportado",
        "ingresos": "minimo",
    }
    approved, reason = await judge_service.analyze_response("banco", response, prospect_data=prospect_data)
    assert approved, reason


# --- BOT-BUG-2.1 CERTIFICATION TESTS ---

@pytest.mark.asyncio
async def test_judge_financial_parity_fake_quota_rejected(judge_service):
    """
    CERTIFICACIÓN REQUERIDA (BOT-BUG-2.1):
    Inyectar cuota falsa ($9.999.999) con contexto financiero real.
    El Juez DEBE emitir REJECTED C2_FINANCIAL_PARITY.
    """
    # Mock calculate_payment to return the canonical cuota (e.g. $589.787 for Apache 160)
    canonical_cuota = 589787.0
    fake_cuota = 9999999.0  # Wildly wrong — simulates hallucinated amount

    with patch("app.services.judge_service.financial_service.calculate_payment") as mock_calc:
        mock_calc.return_value = {"cuota_mensual": canonical_cuota}

        # Response contains a fake cuota in Colombian format
        response = (
            f"Tu cuota mensual quedaría en ${fake_cuota:,.0f} con Crediorbe a 24 meses. "
            "![moto](https://img.com/apache.jpg)"
        )
        prospect_data = {
            "ciudad": "Medellín",
            "habeas_data_accepted": True,
            "financial_context": {
                "precio": 11100000,
                "inicial": 1500000,
                "plazo_meses": 24
            }
        }

        approved, reason = await judge_service.analyze_response(
            "cuanto queda la cuota", response, prospect_data=prospect_data
        )

    assert not approved, f"El Juez debería rechazar la cuota falsa, pero aprobó: {reason}"
    assert "C2_FINANCIAL_PARITY" in reason, f"Código de rechazo incorrecto: {reason}"
    assert "difiere" in reason.lower(), f"El motivo no explica la desviación: {reason}"


@pytest.mark.asyncio
async def test_judge_financial_parity_correct_quota_approved(judge_service):
    """
    No-regresión: La cuota correcta (dentro del margen 1%) debe ser APPROVED.
    """
    canonical_cuota = 589787.0

    with patch("app.services.judge_service.financial_service.calculate_payment") as mock_calc:
        mock_calc.return_value = {"cuota_mensual": canonical_cuota}

        # Response contains the exact correct cuota
        response = (
            "Tu cuota mensual quedaría en $589.787 con Crediorbe a 24 meses. "
            "![moto](https://img.com/apache.jpg)"
        )
        prospect_data = {
            "ciudad": "Medellín",
            "habeas_data_accepted": True,
            "financial_context": {
                "precio": 11100000,
                "inicial": 1500000,
                "plazo_meses": 24
            }
        }

        approved, reason = await judge_service.analyze_response(
            "cuanto queda la cuota", response, prospect_data=prospect_data
        )

    assert approved, f"La cuota correcta fue rechazada inesperadamente: {reason}"


@pytest.mark.asyncio
async def test_judge_financial_parity_accepts_both_biphasic_quotes(judge_service):
    """
    [BOT-BUILD-FINANCIAL-PARITY-154V2] La cuota web es bifásica: año 1 incluye
    la cobertura y año 2+ la descuenta. El Juez debe aceptar cualquiera de las
    dos fases como canónica, no solo `cuota_mensual`.
    """
    with patch("app.services.judge_service.financial_service.calculate_payment") as mock_calc:
        mock_calc.return_value = {
            "cuota_mensual": 572908.0,
            "cuota_ano_1": 572908.0,
            "cuota_ano_2_plus": 539500.0,
        }
        prospect_data = {
            "ciudad": "Medellín",
            "habeas_data_accepted": True,
            "financial_context": {
                "precio": 11100000,
                "inicial": 1500000,
                "plazo_meses": 24
            }
        }

        for amount in (572908.0, 539500.0):
            response = (
                f"Tu cuota mensual quedaría en ${amount:,.0f} con Crediorbe a 24 meses. "
                "![moto](https://img.com/apache.jpg)"
            )
            approved, reason = await judge_service.analyze_response(
                "cuanto queda la cuota", response, prospect_data=prospect_data
            )
            assert approved, (
                f"El Juez rechazó la fase ${amount:,.0f} de la cuota bifásica: {reason}"
            )


@pytest.mark.asyncio
async def test_judge_financial_parity_no_context_passes(judge_service):
    """
    Sin financial_context, el juez no puede validar y debe dejar pasar (no false-positive).
    """
    response = "Tu cuota mensual quedaría en $9.999.999 con Crediorbe."
    prospect_data = {"ciudad": "Bogotá", "habeas_data_accepted": True}

    approved, reason = await judge_service.analyze_response(
        "cuota", response, prospect_data=prospect_data
    )
    # Without context, C2 cannot fire — other criteria may still reject
    assert "C2_FINANCIAL_PARITY" not in reason


# --- BOT-BUG-2.1 ScoringService._get_points word-boundary fix ---

def test_scoring_no_reportado_not_zero():
    """
    'no reportado' NUNCA debe coincidir con la clave 'reportado' (0 pts).
    Debe devolver el default o una clave más específica.
    WHY: El bug de subcadena `if k in key` causaba score=0 en perfiles válidos.
    """
    svc = ScoringService()
    # 'no reportado' is not a key in POINTS_HABIT; should return default (500)
    pts = svc._get_points(svc.POINTS_HABIT, "no reportado", default=500)
    assert pts == 500, (
        f"'no reportado' no debe activar la clave 'reportado' (0 pts). Obtuvo: {pts}"
    )


def test_scoring_reportado_is_zero():
    """No-regresión: 'reportado' exacto sigue dando 0 pts."""
    svc = ScoringService()
    pts = svc._get_points(svc.POINTS_HABIT, "reportado", default=500)
    assert pts == 0, f"'reportado' debe dar 0 pts. Obtuvo: {pts}"


def test_scoring_al_dia_exact_match():
    """No-regresión: 'al dia' sigue dando 1000 pts."""
    svc = ScoringService()
    pts = svc._get_points(svc.POINTS_HABIT, "al dia", default=0)
    assert pts == 1000, f"'al dia' debe dar 1000 pts. Obtuvo: {pts}"
