"""Pines E2E de coherencia de identidad de moto (BOT-BUILD-E2E-01).

Reproducen el incidente E2E-01: en un mismo turno dos búsquedas del catálogo
dejaban `_catalog_top_name` en TVS RAIDER 125 (caption) mientras
`moto_interest`/cotización seguían en TVS RAIDER 125 RACING. El recibo del
PASO 1 se rechazaba por copia no canónica y la cuota se enviaba igual.

Contratos:
  - Una sola identidad canónica por turno en caption, CRM, cotización y recibo.
  - "Raider 125" ambiguo se resuelve determinísticamente a la misma variante.
  - Nombres exactos resuelven su propia ficha y precio.
  - Cambio de modelo en el mismo turno propaga la última decisión canónica.
  - Guarda fail-closed: identidad/precio inconsistente => sin cotización.
  - PASO 1 canónico => recibo; PASO 1 no canónico => sin followup de cuota.
"""
from __future__ import annotations

import logging
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

import app.routers.whatsapp as wa
from app.core.exceptions import HabeasDataBypassInterrupt
from app.services import paso1_gate
from app.services.ai_brain import CerebroIA, Paso1CreditExceptionFollowupError
from app.services.catalog_service import CatalogService
from app.services.paso1_presentation import build_canonical_paso1_caption

GUARD_MESSAGE = (
    "Antes de cotizar necesito confirmar el modelo exacto de la moto y su "
    "precio vigente. ¿Me confirmas cuál de las variantes quieres?"
)

PHONE = "+573192564288"
BASE_NAME = "TVS RAIDER 125"
RACING_NAME = "TVS RAIDER 125 RACING"
BASE_PRICE_NUM = 8_579_999
RACING_PRICE_NUM = 8_829_999
BASE_PRICE_TXT = "$8.579.999"
RACING_PRICE_TXT = "$8.829.999"
BASE_IMAGE = "https://img.test/raider125.jpg"
RACING_IMAGE = "https://img.test/raider125-racing.jpg"
CREDIT_TEXT = "Hola, quiero la Raider 125 a crédito"


# ---------------------------------------------------------------------------
# Fixtures / builders
# ---------------------------------------------------------------------------

@pytest.fixture(autouse=True)
def _isolated_env(monkeypatch):
    paso1_gate.reset_paso1_gate_state()
    monkeypatch.delenv("PASO1_GATE_ENABLED", raising=False)
    monkeypatch.delenv("PASO1_CREDIT_EXCEPTION_ENABLED", raising=False)
    monkeypatch.setenv("PAYLOAD_ORDER_DELAY_S", "0")
    with patch("app.services.config_service.config_service") as cfg:
        cfg.get_registration_cost.return_value = 0
        with patch.object(CerebroIA, "_get_competitor_brands", return_value=[]):
            yield
    paso1_gate.reset_paso1_gate_state()


def _items():
    return [
        {
            "id": "tvs_raider_125",
            "name": BASE_NAME,
            "price": BASE_PRICE_NUM,
            "category": "sport",
            "image_url": BASE_IMAGE,
            "summary": "Raider 125 estándar",
            "searchBy": ["sport", "raider"],
            "search_tokens": ["tvs", "raider", "125", "sport"],
            "search_text": "tvs raider 125 sport",
            "cc": 125,
        },
        {
            "id": "tvs_raider_125_racing",
            "name": RACING_NAME,
            "price": RACING_PRICE_NUM,
            "category": "sport",
            "image_url": RACING_IMAGE,
            "summary": "Raider 125 Racing",
            "searchBy": ["sport", "raider", "racing"],
            "search_tokens": ["tvs", "raider", "125", "racing", "sport"],
            "search_text": "tvs raider 125 racing sport",
            "cc": 125,
        },
    ]


def _catalog() -> CatalogService:
    cat = CatalogService()
    cat._items = _items()
    cat._items_by_id = {i["id"]: i for i in cat._items}
    cat._category_aliases = {}
    return cat


class _RecordingMotor:
    """Cuota distinguible por precio/base usada en el cálculo."""

    def __init__(self):
        self.calls = []

    def calculate_payment(self, precio, inicial, plazo_meses, entidad=None, **kwargs):
        self.calls.append(
            {
                "precio": float(precio),
                "inicial": float(inicial),
                "plazo_meses": plazo_meses,
                "entidad": entidad,
                "kwargs": dict(kwargs),
            }
        )
        if abs(precio - BASE_PRICE_NUM) < 2:
            cuota = 431_000
        elif abs(precio - RACING_PRICE_NUM) < 2:
            cuota = 479_505
        else:
            cuota = 999_999
        return {"cuota_mensual": cuota}


class _FC:
    def __init__(self, name, args):
        self.name = name
        self.args = args


class _Part:
    def __init__(self, function_call=None, text=None):
        self.function_call = function_call
        self.text = text
        self.function_response = None


class _Content:
    def __init__(self, parts):
        self.parts = parts


class _Candidate:
    def __init__(self, content):
        self.content = content


class _Response:
    def __init__(self, candidates):
        self.candidates = candidates
        self.usage_metadata = None
        self.text = None


def _fc_response(*calls):
    return _Response([
        _Candidate(_Content([
            _Part(function_call=_FC(name, args)) for name, args in calls
        ]))
    ])


def _text_response(text="Respuesta sintética."):
    return _Response([_Candidate(_Content([_Part(text=text)]))])


def _brain(cat, motor):
    brain = CerebroIA(catalog_service=cat)
    brain._catalog_service = cat
    brain._model_id = "test-model"
    brain.client = MagicMock()
    brain.motor_financiero = motor
    return brain


def _prospect(**overrides):
    data = {
        "exists": True,
        "phone": PHONE,
        "forma_pago": "credito",
        "habeas_data_accepted": False,
        "habeas_data_accepted_sent": False,
    }
    data.update(overrides)
    return data


async def _script(brain, responses, *, prospect, texto=CREDIT_TEXT, force_tool_path=True):
    """Ejecuta pensar_respuesta con Gemini scriptado.

    `force_tool_path=True` simula el fallo controlado del short-circuit que
    lleva al camino LLM/tool-loop donde se reprodujo E2E-01.
    """
    queue = list(responses)

    async def fake_call(*args, **kwargs):
        if not queue:
            return _text_response("fin")
        return queue.pop(0)

    patches = [
        patch.object(brain, "_call_gemini_with_retry_async", side_effect=fake_call),
        patch("app.services.ai_brain.SDK_AVAILABLE", True),
        patch("app.services.ai_brain.LANGFUSE_AVAILABLE", False),
    ]
    if force_tool_path:
        patches.append(
            patch.object(
                brain,
                "_build_paso1_credit_exception_followup",
                side_effect=Paso1CreditExceptionFollowupError("price_unavailable"),
            )
        )
    for p in patches:
        p.start()
    try:
        return await brain.pensar_respuesta(
            texto, prospect_data=prospect, history=[], skip_greeting=True
        )
    finally:
        for p in reversed(patches):
            p.stop()


def _mock_memory(marked=True):
    ms = MagicMock()
    ms.mark_paso1_delivered = AsyncMock(return_value=marked)
    ms.save_message = AsyncMock()
    return ms


async def _mark_receipt(prospect, caption, cat):
    ms = _mock_memory(True)
    with patch.object(wa.memory_service_module, "memory_service", ms):
        await wa._maybe_mark_paso1_delivered(
            PHONE,
            caption,
            prospect_data=prospect,
            catalog=cat,
            trace_id="trace-e2e-01",
        )
    return ms


async def _send_followup(prospect):
    ms = _mock_memory(True)
    sent_text = AsyncMock(return_value=True)
    delay = AsyncMock(return_value=0.0)
    with patch.object(wa.memory_service_module, "memory_service", ms), \
         patch.object(wa, "_send_whatsapp_message", sent_text), \
         patch.object(wa, "_apply_payload_order_delay", delay):
        ok = await wa._send_habeas_followup(
            PHONE, prospect, phone_number_id="pnid", image_wamid=None
        )
    return ok, sent_text


# ---------------------------------------------------------------------------
# 1. Reproducción E2E-01 (base falla: caption base vs CRM/cuota RACING)
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_e2e_01_dos_busquedas_mismo_turno_una_sola_identidad_y_recibo():
    cat = _catalog()
    motor = _RecordingMotor()
    brain = _brain(cat, motor)
    # Estado de partida del incidente: interés persistido en RACING.
    prospect = _prospect(moto_interest=RACING_NAME)

    # Primera respuesta del LLM: dos búsquedas en el mismo turno (RACING y
    # luego la consulta base). Antes del fix: stash=base, moto/quote=RACING.
    # Segunda respuesta: calcula crédito -> compose caption + followup.
    responses = [
        _fc_response(
            ("search_catalog", {"query": RACING_NAME}),
            ("search_catalog", {"query": BASE_NAME}),
        ),
        _fc_response(("calculate_credit_score", {})),
    ]

    with pytest.raises(HabeasDataBypassInterrupt) as excinfo:
        await _script(brain, responses, prospect=prospect)

    paso1, followup = str(excinfo.value.args[0]), str(excinfo.value.args[1])

    # Decisión canónica final: última búsqueda resuelta (TVS RAIDER 125).
    assert f"Ficha Tecnica: {BASE_NAME}" in paso1
    assert RACING_NAME not in paso1
    assert BASE_PRICE_TXT in paso1
    assert RACING_PRICE_TXT not in paso1
    assert BASE_IMAGE in paso1
    assert RACING_IMAGE not in paso1

    assert prospect["moto_interest"] == BASE_NAME
    assert prospect["_catalog_top_name"] == BASE_NAME
    assert prospect["_catalog_top_image"] == BASE_IMAGE

    # La cuota debe calcularse sobre la MISMA variante mostrada.
    assert motor.calls, "Debe existir un cálculo financiero"
    assert abs(motor.calls[-1]["precio"] - BASE_PRICE_NUM) < 2
    assert f"con la inicial de ${round(BASE_PRICE_NUM * 0.10):,.0f}" in followup
    assert "883,000" not in followup
    assert "479,505" not in followup
    assert "431,000" in followup

    # El recibo PASO 1 califica (no falso PASO1-RECEIPT-REJECT) y se sella.
    ms = await _mark_receipt(prospect, paso1, cat)
    ms.mark_paso1_delivered.assert_awaited_once()
    assert ms.mark_paso1_delivered.call_args.kwargs["moto"] == BASE_NAME
    assert prospect.get("_paso1_receipt_marked") is True

    # Con el recibo marcado, el followup financiero sí se despacha.
    prospect["_habeas_followup"] = followup
    ok, sent_text = await _send_followup(prospect)
    assert ok is True
    sent_text.assert_awaited_once()
    sent = sent_text.await_args.args[1]
    assert "431,000" in sent
    assert f"${round(BASE_PRICE_NUM * 0.10):,.0f}" in sent


# ---------------------------------------------------------------------------
# 2. Ambiguo "Raider 125" y nombres exactos
# ---------------------------------------------------------------------------

def test_resolver_ambiguo_raider_125_es_determinista_indistinto_del_orden():
    from app.services import moto_identity
    cat = _catalog()
    # Con el orden normal del catálogo.
    item = moto_identity.resolve_canonical_item(cat, "Raider 125")
    assert item["name"] == BASE_NAME

    # Aun si el adaptador devuelve las variantes en orden invertido, la
    # resolución es la misma (mínima variante adicional: base gana a RACING).
    reversed_candidates = list(reversed(cat.search_items("Raider 125")))
    item2 = moto_identity.resolve_canonical_item(
        cat, "Raider 125", matches=reversed_candidates
    )
    assert item2["name"] == BASE_NAME


@pytest.mark.asyncio
async def test_ambiguo_raider_125_una_sola_identidad_en_todo_el_turno():
    from app.services import moto_identity
    cat = _catalog()
    motor = _RecordingMotor()
    brain = _brain(cat, motor)
    prospect = _prospect()
    item = moto_identity.resolve_canonical_item(cat, "Raider 125")
    assert item["name"] == BASE_NAME
    responses = [
        _fc_response(("search_catalog", {"query": "Raider 125"})),
        _fc_response(("calculate_credit_score", {})),
    ]
    with pytest.raises(HabeasDataBypassInterrupt) as excinfo:
        await _script(brain, responses, prospect=prospect)
    paso1, followup = str(excinfo.value.args[0]), str(excinfo.value.args[1])
    canonical = item["name"]
    assert f"Ficha Tecnica: {canonical}" in paso1
    assert prospect["moto_interest"] == canonical
    assert prospect["_catalog_top_name"] == canonical
    assert abs(motor.calls[-1]["precio"] - BASE_PRICE_NUM) < 2
    assert "431,000" in followup
    assert "479,505" not in followup

    # El helper determinista también resuelve el ambiguo a la MISMA variante.
    brain2 = _brain(cat, _RecordingMotor())
    paso1_d, followup_d = brain2._build_paso1_credit_exception_followup(
        _prospect(moto_interest="Raider 125"), CREDIT_TEXT, []
    )
    assert f"Ficha Tecnica: {canonical}\n" in paso1_d
    assert "431,000" in followup_d


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "name,price_num,price_txt,image,other_name,other_price,cuota_ok,cuota_bad",
    [
        (BASE_NAME, BASE_PRICE_NUM, BASE_PRICE_TXT, BASE_IMAGE, RACING_NAME, RACING_PRICE_TXT, "431,000", "479,505"),
        (RACING_NAME, RACING_PRICE_NUM, RACING_PRICE_TXT, RACING_IMAGE, BASE_NAME, BASE_PRICE_TXT, "479,505", "431,000"),
    ],
)
async def test_nombres_exactos_resuelven_su_propia_ficha_y_precio(
    name, price_num, price_txt, image, other_name, other_price, cuota_ok, cuota_bad
):
    cat = _catalog()
    motor = _RecordingMotor()
    brain = _brain(cat, motor)
    prospect = _prospect(moto_interest=name)
    paso1, followup = brain._build_paso1_credit_exception_followup(
        prospect, CREDIT_TEXT, []
    )
    assert f"Ficha Tecnica: {name}\n" in paso1
    assert f"Ficha Tecnica: {other_name}\n" not in paso1
    assert price_txt in paso1
    assert other_price not in paso1
    assert image in paso1
    assert abs(motor.calls[-1]["precio"] - price_num) < 2
    assert f"${round(price_num * 0.10):,.0f}" in followup
    assert cuota_ok in followup
    assert cuota_bad not in followup


# ---------------------------------------------------------------------------
# 3. Cambio de modelo en el mismo turno
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_cambio_de_modelo_mismo_turno_propaga_decision_canonica():
    cat = _catalog()
    motor = _RecordingMotor()
    brain = _brain(cat, motor)
    prospect = _prospect(moto_interest=BASE_NAME)  # interés anterior: base
    responses = [
        _fc_response(
            ("search_catalog", {"query": BASE_NAME}),
            ("search_catalog", {"query": RACING_NAME}),
        ),
        _fc_response(("calculate_credit_score", {})),
    ]
    with pytest.raises(HabeasDataBypassInterrupt) as excinfo:
        await _script(brain, responses, prospect=prospect)
    paso1, followup = str(excinfo.value.args[0]), str(excinfo.value.args[1])

    # La última decisión canónica (RACING) manda en todas las capas; el
    # moto_interest anterior (base) no puede gobernar la cotización.
    assert f"Ficha Tecnica: {RACING_NAME}\n" in paso1
    assert f"Ficha Tecnica: {BASE_NAME}\n" not in paso1
    assert RACING_PRICE_TXT in paso1
    assert prospect["moto_interest"] == RACING_NAME
    assert prospect["_catalog_top_name"] == RACING_NAME
    assert abs(motor.calls[-1]["precio"] - RACING_PRICE_NUM) < 2
    assert f"${round(RACING_PRICE_NUM * 0.10):,.0f}" in followup
    assert "479,505" in followup
    assert "431,000" not in followup

    # El recibo también debe corresponder a la variante finalmente mostrada.
    ms = await _mark_receipt(prospect, paso1, cat)
    ms.mark_paso1_delivered.assert_awaited_once()
    assert ms.mark_paso1_delivered.call_args.kwargs["moto"] == RACING_NAME


# ---------------------------------------------------------------------------
# 4. Guarda fail-closed de identidad/precio
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_guarda_identidad_inconsistente_no_cotiza_ni_envia_cuota():
    cat = _catalog()
    motor = _RecordingMotor()
    brain = _brain(cat, motor)
    prospect = _prospect(
        moto_interest=RACING_NAME,
        _catalog_top_name=BASE_NAME,
        _catalog_top_price=BASE_PRICE_TXT,
        _catalog_top_image=BASE_IMAGE,
    )
    # Short-circuit directo: la guarda debe cancelar antes de calcular.
    result = await brain.pensar_respuesta(
        CREDIT_TEXT, prospect_data=prospect, history=[], skip_greeting=True
    )
    assert result == GUARD_MESSAGE
    assert "$" not in result
    assert motor.calls == []
    assert prospect.get("_quote_guard_blocked") == "identity_mismatch"


@pytest.mark.asyncio
async def test_guarda_precio_inconsistente_no_cotiza_ni_envia_cuota():
    cat = _catalog()
    motor = _RecordingMotor()
    brain = _brain(cat, motor)
    prospect = _prospect(
        moto_interest=BASE_NAME,
        _catalog_top_name=BASE_NAME,
        _catalog_top_price=RACING_PRICE_TXT,
        _catalog_top_image=BASE_IMAGE,
    )
    result = await brain.pensar_respuesta(
        CREDIT_TEXT, prospect_data=prospect, history=[], skip_greeting=True
    )
    assert result == GUARD_MESSAGE
    assert "$" not in result
    assert motor.calls == []
    assert prospect.get("_quote_guard_blocked") == "price_mismatch"


@pytest.mark.asyncio
async def test_mutacion_regresion_original_es_detectada_por_guarda(monkeypatch):
    """Mutación: se desactiva la propagación a moto_interest en el mismo turno
    (regresión original: stash=base, moto_interest=RACING). La guarda debe
    bloquear la cotización en vez de mezclar caption base con cuota RACING.
    """
    cat = _catalog()
    motor = _RecordingMotor()
    brain = _brain(cat, motor)
    monkeypatch.setattr(
        CerebroIA, "_commit_canonical_moto", lambda self, data, name: None
    )
    prospect = _prospect(moto_interest=RACING_NAME)
    responses = [
        _fc_response(("search_catalog", {"query": BASE_NAME})),
        _fc_response(("calculate_credit_score", {})),
        _text_response("Cuota inventada $479.505"),
    ]
    result = await _script(brain, responses, prospect=prospect)

    assert result == GUARD_MESSAGE
    assert "$" not in result
    assert motor.calls == []
    assert prospect.get("_quote_guard_blocked") == "identity_mismatch"
    assert prospect["_catalog_top_name"] == BASE_NAME
    assert prospect["moto_interest"] == RACING_NAME  # mutación introducida

    # Además, un followup financiero residual no debe despacharse sin recibo.
    prospect["_habeas_followup"] = "cuota $479.505"
    ok, sent_text = await _send_followup(prospect)
    assert ok is False
    sent_text.assert_not_awaited()


@pytest.mark.asyncio
async def test_herramienta_de_credito_devuelve_error_de_guarda_sin_simular():
    cat = _catalog()
    motor = _RecordingMotor()
    brain = _brain(cat, motor)
    prospect = _prospect(
        moto_interest=RACING_NAME,
        moto_confirmada=True,
        _catalog_top_name=BASE_NAME,
        _catalog_top_price=BASE_PRICE_TXT,
        _paso1_credit_exception=True,
        paso1_delivered_at="2026-01-01T00:00:00Z",
        paso1_delivered_moto=RACING_NAME,
    )
    # Fase PHASE_2: permite calculate_credit_score sin cortocircuito 103.
    responses = [
        _fc_response(("calculate_credit_score", {})),
        _text_response("texto"),
    ]
    result = await _script(
        brain, responses, prospect=prospect, force_tool_path=False
    )
    assert result == GUARD_MESSAGE
    assert "$" not in result
    assert motor.calls == []
    assert prospect.get("_quote_guard_blocked") == "identity_mismatch"


# ---------------------------------------------------------------------------
# 5. Recibo PASO 1 y followup condicionado
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_followup_no_se_envia_si_paso1_no_fue_entregado():
    prospect = _prospect(
        moto_interest=BASE_NAME,
        _habeas_followup="las cuotas a 24 meses serían $431.000",
    )
    ok, sent_text = await _send_followup(prospect)
    assert ok is False
    sent_text.assert_not_awaited()
    assert "_habeas_followup" not in prospect


@pytest.mark.asyncio
async def test_m01_no_regresion_paso1_canonico_sella_recibo_y_habilita_n1():
    cat = _catalog()
    caption = build_canonical_paso1_caption(
        top_name=BASE_NAME,
        top_price=f"{BASE_PRICE_TXT} (incluye SOAT, Matrícula, y tramites)",
        top_image=BASE_IMAGE,
        user_name="",
    )
    assert paso1_gate.is_paso1_candidate(
        caption, BASE_NAME, image_delivered=True
    )

    prospect = _prospect(moto_interest=BASE_NAME)
    ms = await _mark_receipt(prospect, caption, cat)
    ms.mark_paso1_delivered.assert_awaited_once()
    assert ms.mark_paso1_delivered.call_args.kwargs["moto"] == BASE_NAME
    assert prospect.get("_paso1_receipt_marked") is True

    # Turner N+1: con recibo de la MISMA moto, el gate 104 deja avanzar.
    brain = _brain(cat, _RecordingMotor())
    prospect_con_recibo = dict(prospect)
    prospect_con_recibo.pop("_paso1_receipt_marked", None)
    prospect_con_recibo["paso1_delivered_at"] = "2026-01-01T00:00:00Z"
    prospect_con_recibo["paso1_delivered_moto"] = BASE_NAME
    phase = brain._determine_funnel_phase(
        prospect_con_recibo,
        [{"role": "user", "content": "Sí, quiero a crédito"}],
        texto="Sí, quiero a crédito",
    )
    assert phase == "PHASE_2_HABEAS_DATA"


@pytest.mark.asyncio
async def test_paso1_degradado_no_sella_recibo_y_bloquea_followup(caplog):
    cat = _catalog()
    degraded = (
        "¡Qué pena! Tuve un inconveniente procesando esa búsqueda. 😅\n"
        f"Ficha Tecnica: {BASE_NAME}\n"
        f"💰 Precio: {BASE_PRICE_TXT}\n"
        f"![{BASE_NAME}]({BASE_IMAGE})"
    )
    prospect = _prospect(
        moto_interest=BASE_NAME,
        _habeas_followup="cuota $431.000 a 24 meses",
    )
    with caplog.at_level(logging.INFO, logger="app.routers.whatsapp"):
        ms = await _mark_receipt(prospect, degraded, cat)
    ms.mark_paso1_delivered.assert_not_awaited()
    assert "PASO1-RECEIPT-REJECT" in caplog.text
    assert "degraded_or_noncanonical_copy" in caplog.text

    with caplog.at_level(logging.WARNING, logger="app.routers.whatsapp"):
        ok, sent_text = await _send_followup(prospect)
    assert ok is False
    sent_text.assert_not_awaited()
    assert "followup_blocked" in caplog.text
