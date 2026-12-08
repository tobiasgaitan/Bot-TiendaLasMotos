"""BOT-BUILD-FAQ-BYPASS-COMPETENCIA-001.

Regresión: el bypass FAQ no debe hacer perder el pivote de competencia cuando
`search_catalog` devolvió equivalencias válidas.

Evidencia base: salida cruda real del trace Langfuse
`beed11299128bfef6f35bdac1073576a` (evento Cloud Run 2026-12-08T15:30:32Z,
query "Buenas, que precio tiene la boxer?"). El trace id del ticket
(`bcce4d206a8e0904`) no existe en Langfuse; el evento físico se localizó por
timestamp bajo el trace real citado.

La pérdida demostrada ocurre en la coerción de egreso
(`_coerce_caption_price_lock` → `enforce_length` → `_price_lock_rescue_top4`),
no en `_build_canonical_paso1_caption`.
"""

import re
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from app.routers.whatsapp import (
    _coerce_caption_price_lock,
    _detect_valid_competitor_pivot,
    _pipeline_egress,
    _process_and_send_egress_message,
    _render_competitor_pivot_caption,
    _rescue_competitor_pivot_top4,
)
from app.services import egress_guard_service as egress_guard
from app.services.agentic_loop_service import AgenticOrchestrator
from app.services.ai_brain import (
    CerebroIA,
    _validated_competitor_pivot_context,
)

# --- Evidencia cruda verbatim (512 chars) -----------------------------------
RAW_BOXER_OUTPUT = """¡Hola! Soy Juan Pablo, tu asesor comercial de Auteco Las Motos.

No manejo la Boxer directamente, pero tengo la TVS SPORT 100 ELS que es su equivalente ideal y superior por su eficiencia y diseño.
Ficha Tecnica: TVS SPORT 100 ELS
$6.649.999 (incluye SOAT, Matrícula y trámites)
![TVS SPORT 100 ELS](https://firebasestorage.googleapis.com/v0/b/tiendalasmotos.appspot.com/o/products%2F1772677731765_SPORT-ELS.png?alt=media&token=88e5e2a2-98ab-49f9-8591-0b1a05bf0d61)
¿Te gustaría conocer más detalles de esta moto?"""

IMAGE_URL = (
    "https://firebasestorage.googleapis.com/v0/b/tiendalasmotos.appspot.com/o/"
    "products%2F1772677731765_SPORT-ELS.png?alt=media&token=88e5e2a2-98ab-49f9-8591-0b1a05bf0d61"
)
QUERY = "Buenas, que precio tiene la boxer?"
MATCH = {
    "name": "TVS SPORT 100 ELS",
    "price": "$6.649.999 (incluye SOAT, Matrícula y trámites)",
    "formatted_price": "$6.649.999 (incluye SOAT, Matrícula y trámites)",
    "image_url": IMAGE_URL,
    "summary": "Moto de trabajo económica.",
}
_IMAGE_TOKEN_RE = re.compile(r"!?\[[\s\S]*?\]\s*\((https?://[^\s\)]+)\)")


def _without_image(text: str) -> str:
    return _IMAGE_TOKEN_RE.sub("", text).strip()


def _context(**overrides):
    kwargs = dict(
        ai_response=RAW_BOXER_OUTPUT,
        query=QUERY,
        is_competitor_query=True,
        search_catalog_called=True,
        catalog_returned_results=True,
        matches=[MATCH],
        top_name=MATCH["name"],
        moto_interest=MATCH["name"],
    )
    kwargs.update(overrides)
    return _validated_competitor_pivot_context(kwargs.pop("ai_response"), **kwargs)


def _real_context():
    context = _context()
    assert context is not None
    return context


# --- Reproducción real Boxer ------------------------------------------------
def test_real_boxer_raw_output_is_verbatim_512():
    assert len(RAW_BOXER_OUTPUT) == 512


def test_real_boxer_pivot_is_lost_by_current_coercion():
    """Documenta el bug actual: sin conservación, el pivote desaparece."""
    caption = _without_image(RAW_BOXER_OUTPUT)
    out = _coerce_caption_price_lock(caption, turn_id="repro")
    assert "No manejo la Boxer" not in out
    assert "Ficha Tecnica: TVS SPORT 100 ELS" not in out


def test_real_boxer_pivot_survives_coercion_with_flag():
    caption = _without_image(RAW_BOXER_OUTPUT)
    context = _real_context()
    out = _coerce_caption_price_lock(
        caption,
        turn_id="repro",
        preserve_competitor_pivot=True,
        competitor_pivot_context=context,
    )
    assert context["pivot_line"] in out
    assert "Ficha Tecnica: TVS SPORT 100 ELS" in out
    assert "$6.649.999" in out
    assert "¿Te gustaría conocer más detalles de esta moto?" in out
    assert len(out.splitlines()) <= 4
    assert len(out) <= 350


def test_real_boxer_pivot_rescue_is_idempotent():
    caption = _without_image(RAW_BOXER_OUTPUT)
    context = _real_context()
    once = _coerce_caption_price_lock(
        caption, turn_id="repro",
        preserve_competitor_pivot=True, competitor_pivot_context=context,
    )
    twice = _coerce_caption_price_lock(
        once, turn_id="repro",
        preserve_competitor_pivot=True, competitor_pivot_context=context,
    )
    assert once == twice


# --- Validación del contexto (source verification) -------------------------
@pytest.mark.parametrize(
    "overrides",
    [
        {"query": "Buenas, que precio tiene la raider?"},
        {"is_competitor_query": False},
        {"search_catalog_called": False},
        {"catalog_returned_results": False},
        {"matches": []},
        {"top_name": "TVS SPORT 100 KLS"},
        {"moto_interest": "TVS Raider 125"},
        {"ai_response": "Ficha Tecnica: TVS SPORT 100 ELS\n$6.649.999"},
        {"ai_response": RAW_BOXER_OUTPUT.replace("TVS SPORT 100 ELS", "TVS SPORT 100 KLS", 1)},
    ],
)
def test_invalid_competitor_pivot_is_rejected(overrides):
    assert _context(**overrides) is None


def test_valid_context_extracts_verbatim_pivot():
    context = _real_context()
    assert context["pivot_line"].startswith("No manejo la Boxer directamente, pero tengo la TVS SPORT 100 ELS")
    assert context["competitor"] == "Boxer"
    assert context["match_name"] == "TVS SPORT 100 ELS"
    assert context["match_image"] == IMAGE_URL


# --- Helpers puros de detección/render --------------------------------------
def test_detect_valid_pivot_from_caption():
    parts = _detect_valid_competitor_pivot(_without_image(RAW_BOXER_OUTPUT), _real_context())
    assert parts is not None
    assert parts["model_name"] == "TVS SPORT 100 ELS"
    assert parts["price"].startswith("$6.649.999")


def test_detect_rejects_missing_pivot():
    caption = _without_image(RAW_BOXER_OUTPUT).replace("No manejo la Boxer", "Manejamos la Boxer")
    assert _detect_valid_competitor_pivot(caption, _real_context()) is None


def test_detect_rejects_context_with_other_model():
    context = dict(_real_context())
    context["match_name"] = "TVS SPORT 100 KLS"
    assert _detect_valid_competitor_pivot(_without_image(RAW_BOXER_OUTPUT), context) is None


def test_render_preserves_pivot_and_never_invents_advantage():
    parts = _detect_valid_competitor_pivot(_without_image(RAW_BOXER_OUTPUT), _real_context())
    rendered = _render_competitor_pivot_caption(parts)
    assert rendered is not None
    assert parts["pivot_line"] in rendered
    assert "superior por su eficiencia y diseño" in rendered
    assert len(rendered.splitlines()) <= 4
    assert len(rendered) <= 350


def test_rescue_logs_tier_and_does_not_return_for_invalid_context(monkeypatch):
    logs = []
    monkeypatch.setattr(
        "app.routers.whatsapp.logger",
        SimpleNamespace(info=lambda msg: logs.append(msg), warning=lambda msg: logs.append(msg), error=lambda msg: logs.append(msg), exception=lambda msg: logs.append(msg)),
    )
    assert _rescue_competitor_pivot_top4(_without_image(RAW_BOXER_OUTPUT), {"pivot_line": "x"}) is None
    rescued = _rescue_competitor_pivot_top4(_without_image(RAW_BOXER_OUTPUT), _real_context())
    assert rescued is not None
    assert any("[COMPETITOR-PIVOT-RESCUE]" in line and "tier=Competitor-Pivot-Rescue" in line for line in logs)


# --- Semántica del flag en _coerce ------------------------------------------
def test_flag_false_keeps_legacy_output_byte_identical():
    caption = _without_image(RAW_BOXER_OUTPUT)
    legacy = _coerce_caption_price_lock(caption, turn_id="p")
    explicit = _coerce_caption_price_lock(
        caption, turn_id="p",
        preserve_competitor_pivot=False, competitor_pivot_context=None,
    )
    assert legacy == explicit


def test_flag_true_without_context_keeps_legacy_output():
    caption = _without_image(RAW_BOXER_OUTPUT)
    legacy = _coerce_caption_price_lock(caption, turn_id="p")
    flagged = _coerce_caption_price_lock(
        caption, turn_id="p", preserve_competitor_pivot=True,
    )
    assert flagged == legacy


def test_flag_true_with_invalid_context_keeps_legacy_output():
    caption = _without_image(RAW_BOXER_OUTPUT)
    legacy = _coerce_caption_price_lock(caption, turn_id="p")
    bad = dict(_real_context())
    bad["match_name"] = "TVS SPORT 100 KLS"
    flagged = _coerce_caption_price_lock(
        caption, turn_id="p",
        preserve_competitor_pivot=True, competitor_pivot_context=bad,
    )
    assert flagged == legacy


# --- Propagación por el pipeline de egreso ---------------------------------
def _patch_egress(monkeypatch):
    captured = {}

    async def fake_send_image(to_phone, image_url, caption="", phone_number_id=None, **kwargs):
        captured.setdefault("images", []).append(
            {"to": to_phone, "url": image_url, "caption": caption, "kwargs": kwargs}
        )
        return True

    async def fake_send_text(to_phone, message_text, phone_number_id=None, **kwargs):
        captured.setdefault("texts", []).append({"to": to_phone, "text": message_text})
        return True

    async def fake_mark(*args, **kwargs):
        return None

    monkeypatch.setattr("app.routers.whatsapp._send_whatsapp_image", fake_send_image)
    monkeypatch.setattr("app.routers.whatsapp._send_whatsapp_message", fake_send_text)
    monkeypatch.setattr("app.routers.whatsapp._maybe_mark_paso1_delivered", fake_mark)
    monkeypatch.setattr(
        "app.routers.whatsapp.memory_service_module",
        SimpleNamespace(memory_service=None),
    )
    return captured


@pytest.mark.asyncio
async def test_process_and_send_egress_propagates_preservation_kwargs(monkeypatch):
    captured = _patch_egress(monkeypatch)
    context = _real_context()
    await _process_and_send_egress_message(
        "+573000000000",
        RAW_BOXER_OUTPUT,
        preserve_competitor_pivot=True,
        competitor_pivot_context=context,
    )
    sent = captured["images"][0]
    assert sent["kwargs"].get("preserve_competitor_pivot") is True
    assert sent["kwargs"].get("competitor_pivot_context") is context


@pytest.mark.asyncio
async def test_process_and_send_egress_without_flag_does_not_request_preservation(monkeypatch):
    captured = _patch_egress(monkeypatch)
    await _process_and_send_egress_message("+573000000000", RAW_BOXER_OUTPUT)
    assert not captured["images"][0]["kwargs"].get("preserve_competitor_pivot")


class _FakeMetaSender:
    def __init__(self):
        self.captured = {}

    async def send_image_message(self, to_phone, image_url, caption, phone_number_id=None):
        self.captured.update(
            {"to": to_phone, "url": image_url, "caption": caption,
             "phone_number_id": phone_number_id}
        )
        return {"messages": [{"id": "wamid.TEST"}]}


@pytest.mark.asyncio
async def test_send_whatsapp_image_real_coercion_preserves_pivot():
    from app.routers.whatsapp import _send_whatsapp_image

    meta = _FakeMetaSender()
    context = _real_context()
    ok = await _send_whatsapp_image(
        "+573000000000",
        IMAGE_URL,
        caption=_without_image(RAW_BOXER_OUTPUT),
        meta_sender=meta,
        preserve_competitor_pivot=True,
        competitor_pivot_context=context,
    )
    assert ok
    caption = meta.captured["caption"]
    assert context["pivot_line"] in caption
    assert "Ficha Tecnica: TVS SPORT 100 ELS" in caption
    assert "$6.649.999" in caption
    assert len(caption.splitlines()) <= 4
    assert len(caption) <= 350


@pytest.mark.asyncio
async def test_send_whatsapp_image_without_flag_loses_pivot():
    from app.routers.whatsapp import _send_whatsapp_image

    meta = _FakeMetaSender()
    ok = await _send_whatsapp_image(
        "+573000000000",
        IMAGE_URL,
        caption=_without_image(RAW_BOXER_OUTPUT),
        meta_sender=meta,
    )
    assert ok
    assert "No manejo la Boxer" not in meta.captured["caption"]


@pytest.mark.asyncio
async def test_pipeline_egress_needs_inject_preserves_pivot(monkeypatch):
    captured = _patch_egress(monkeypatch)
    prospect = {
        "_catalog_top_name": "TVS SPORT 100 ELS",
        "_catalog_top_image": IMAGE_URL,
        "_competitor_pivot_validated": True,
        "_competitor_pivot_context": _real_context(),
    }
    response = RAW_BOXER_OUTPUT.replace(f"![TVS SPORT 100 ELS]({IMAGE_URL})\n", "")
    await _pipeline_egress(
        response,
        user_phone="+573000000000",
        prospect_data=prospect,
        catalog=None,
    )
    assert captured["images"], "debió enviarse la imagen canónica"
    assert captured["images"][0]["url"] == IMAGE_URL
    assert "No manejo la Boxer directamente" in captured["images"][0]["caption"]
    assert "_competitor_pivot_validated" not in prospect
    assert "_competitor_pivot_context" not in prospect


@pytest.mark.asyncio
async def test_pipeline_egress_unified_path_preserves_pivot(monkeypatch):
    captured = _patch_egress(monkeypatch)
    prospect = {
        "_catalog_top_name": "TVS SPORT 100 ELS",
        "_catalog_top_image": IMAGE_URL,
        "_competitor_pivot_validated": True,
        "_competitor_pivot_context": _real_context(),
    }
    await _pipeline_egress(
        RAW_BOXER_OUTPUT,
        user_phone="+573000000000",
        prospect_data=prospect,
        catalog=None,
    )
    assert captured["images"], "debió enviarse la imagen"
    assert "No manejo la Boxer directamente" in captured["images"][0]["caption"]
    assert "_competitor_pivot_validated" not in prospect


# --- Source verification en _generate_with_retry_async ---------------------
class _MockFunctionCall:
    def __init__(self, name, args):
        self.name = name
        self.args = args


class _MockPart:
    def __init__(self, function_call=None, text=None):
        self.function_call = function_call
        self.text = text


class _MockContent:
    def __init__(self, parts):
        self.parts = parts


class _MockCandidate:
    def __init__(self, content):
        self.content = content


class _MockResponse:
    def __init__(self, candidates):
        self.candidates = candidates


def _stub_catalog(stub):
    catalog = MagicMock()
    catalog.search_items.return_value = [stub]
    catalog.get_all_items.return_value = [stub]
    catalog.get_catalog_aliases.return_value = {}
    catalog._items = [stub]
    catalog._phonetic_normalize = lambda token: str(token).lower()
    catalog._tokenize = lambda text: str(text).lower().split()
    return catalog


@pytest.mark.asyncio
async def test_generate_with_retry_marks_validated_pivot(monkeypatch):
    cerebro = CerebroIA()
    cerebro.client = MagicMock()
    cerebro._model_id = "gemini-2.0-flash"
    cerebro._catalog_service = _stub_catalog(dict(MATCH))
    cerebro.motor_financiero = None

    tool_response = _MockResponse(
        [_MockCandidate(_MockContent([
            _MockPart(function_call=_MockFunctionCall("search_catalog", {"query": "Boxer"}))
        ]))]
    )
    final_response = _MockResponse(
        [_MockCandidate(_MockContent([_MockPart(text=RAW_BOXER_OUTPUT)]))]
    )
    responses = iter([tool_response, final_response])

    async def fake_call(*args, **kwargs):
        return next(responses)

    monkeypatch.setattr(cerebro, "_call_gemini_with_retry_async", fake_call)
    monkeypatch.setattr("app.services.ai_brain.SDK_AVAILABLE", True)

    prospect = {"nombre": "Ana", "ciudad": "Bogotá", "forma_pago": "Crédito"}
    await cerebro._generate_with_retry_async(
        QUERY, "", prospect, [], False
    )

    assert prospect.get("_competitor_pivot_validated") is True
    context = prospect.get("_competitor_pivot_context") or {}
    assert context.get("pivot_line", "").startswith("No manejo la Boxer directamente")
    assert context.get("match_name") == "TVS SPORT 100 ELS"


@pytest.mark.asyncio
async def test_generate_with_retry_does_not_mark_without_pivot(monkeypatch):
    cerebro = CerebroIA()
    cerebro.client = MagicMock()
    cerebro._model_id = "gemini-2.0-flash"
    cerebro._catalog_service = _stub_catalog(dict(MATCH))
    cerebro.motor_financiero = None

    tool_response = _MockResponse(
        [_MockCandidate(_MockContent([
            _MockPart(function_call=_MockFunctionCall("search_catalog", {"query": "Boxer"}))
        ]))]
    )
    no_pivot = (
        "Ficha Tecnica: TVS SPORT 100 ELS\n$6.649.999\n"
        f"![TVS SPORT 100 ELS]({IMAGE_URL})\n¿Te gustaría conocer más detalles?"
    )
    final_response = _MockResponse(
        [_MockCandidate(_MockContent([_MockPart(text=no_pivot)]))]
    )
    responses = iter([tool_response, final_response])

    async def fake_call(*args, **kwargs):
        return next(responses)

    monkeypatch.setattr(cerebro, "_call_gemini_with_retry_async", fake_call)
    monkeypatch.setattr("app.services.ai_brain.SDK_AVAILABLE", True)

    prospect = {"nombre": "Ana", "ciudad": "Bogotá", "forma_pago": "Crédito"}
    await cerebro._generate_with_retry_async(QUERY, "", prospect, [], False)

    assert not prospect.get("_competitor_pivot_validated")
    assert "_competitor_pivot_context" not in prospect


# --- No-regresión FAQ genérico ---------------------------------------------
@pytest.mark.parametrize(
    "prompt",
    [
        "quiero saber si necesito codeudores",
        "estoy reportado en datacredito",
        "quiero saber los requisitos de inicial",
    ],
)
def test_generic_faq_bypass_is_preserved(prompt):
    result = AgenticOrchestrator().run_checker(
        "Respuesta breve de FAQ.",
        is_catalog_query=True,
        prospect_data={},
        user_prompt=prompt,
    )
    assert result["success"] is True
    assert result["bypass_strict"] is True


# --- No-regresión del builder determinista (PCC fallido) -------------------
def test_build_canonical_paso1_caption_pcc_failed_unchanged():
    cerebro = CerebroIA.__new__(CerebroIA)
    out = cerebro._build_canonical_paso1_caption(
        top_name="TVS SPORT 100 ELS",
        top_price="$6.649.999",
        top_image=IMAGE_URL,
        user_name="",
    )
    assert "Ficha Tecnica: TVS SPORT 100 ELS" in out
    assert "$6.649.999" in out
    assert IMAGE_URL in out
    assert "?" in out

    caption = _IMAGE_TOKEN_RE.sub("", out).strip()
    coerced = _coerce_caption_price_lock(caption, turn_id="pcc-failed")
    assert "Ficha Tecnica: TVS SPORT 100 ELS" in coerced
    assert "$6.649.999" in coerced
    assert "No manejo" not in coerced


# --- F1-F4 revisión externa F4.5 -------------------------------------------
def test_f1_coerce_fast_path_requires_full_detect(monkeypatch):
    """No basta `_pivot` + `_ficha_ok` + `_caption_has_price` + `pivot in post`."""
    caption = _without_image(RAW_BOXER_OUTPUT)
    post = egress_guard.enforce_length(caption)
    context = _real_context()
    calls = []

    def spy_detect(candidate, ctx):
        calls.append((candidate, ctx))
        return {"sentinel": "detected"}

    monkeypatch.setattr("app.routers.whatsapp._detect_valid_competitor_pivot", spy_detect)
    out = _coerce_caption_price_lock(
        caption,
        turn_id="F1",
        preserve_competitor_pivot=True,
        competitor_pivot_context=context,
    )
    assert calls, "_detect_valid_competitor_pivot no se invocó en el fast-path"
    assert calls[0][0] == post
    assert calls[0][1] == context
    assert out == post


def test_f1_coerce_requires_length_and_4_350(monkeypatch):
    caption = _without_image(RAW_BOXER_OUTPUT)
    monkeypatch.setattr(
        "app.routers.whatsapp._detect_valid_competitor_pivot",
        lambda candidate, ctx: {"pivot_line": "x"},
    )
    out = _coerce_caption_price_lock(
        caption,
        turn_id="F1-LENGTH",
        preserve_competitor_pivot=True,
        competitor_pivot_context=_real_context(),
    )
    assert len(out.splitlines()) <= 4
    assert len(out) <= 350


def test_f1_invalid_post_ficha_does_not_pass_shortcut(monkeypatch):
    """Contraejemplo externo: `_ficha_ok` no puede sustituir a `_detect`."""
    pivot = _real_context()["pivot_line"]
    caption = "\n".join([
        pivot,
        "Ficha Tecnica: TVS SPORT 100 KLS",
        "$6.649.999 (incluye SOAT, Matrícula y trámites)",
        "¿Te gustaría conocer más detalles de esta moto?",
    ])
    called = []
    monkeypatch.setattr(
        "app.routers.whatsapp._detect_valid_competitor_pivot",
        lambda candidate, ctx: called.append(candidate) or None,
    )
    monkeypatch.setattr(
        "app.routers.whatsapp._rescue_competitor_pivot_top4",
        lambda candidate, ctx: None,
    )
    _coerce_caption_price_lock(
        caption,
        turn_id="F1-WRONG-FICHA",
        preserve_competitor_pivot=True,
        competitor_pivot_context=_real_context(),
    )
    assert called, "el fast-path no llamó a _detect_valid_competitor_pivot"


def test_f2_rescue_logs_detect_failed(monkeypatch, caplog):
    logs = []
    monkeypatch.setattr(
        "app.routers.whatsapp.logger",
        SimpleNamespace(
            info=lambda msg: logs.append(("info", msg)),
            error=lambda msg: logs.append(("error", msg)),
            warning=lambda msg: logs.append(("warning", msg)),
            exception=lambda msg: logs.append(("exception", msg)),
        ),
    )
    monkeypatch.setattr(
        "app.routers.whatsapp._detect_valid_competitor_pivot",
        lambda candidate, ctx: None,
    )
    out = _rescue_competitor_pivot_top4(
        "pivote inválido + Ficha incorrecta + precio",
        {"trace_id": "F2", "pivot_line": "x"},
    )
    assert out is None
    rendered_logs = "\n".join(msg for _, msg in logs)
    assert "[COMPETITOR-PIVOT-UNPRESERVABLE]" in rendered_logs
    assert "reason=detect_failed" in rendered_logs
    assert "trace_id=F2" in rendered_logs
    assert "pivote inválido" not in rendered_logs


def _detect_caption(price_line: str, match_price: str = "$6.649.999"):
    pivot = _real_context()["pivot_line"]
    caption = "\n".join([
        pivot,
        "Ficha Tecnica: TVS SPORT 100 ELS",
        price_line,
        "¿Te gustaría conocer más detalles de esta moto?",
    ])
    context = dict(_real_context())
    context["match_price"] = match_price
    return _detect_valid_competitor_pivot(caption, context)


def test_f3_rejects_invented_or_wrong_amount():
    assert _detect_caption("$1") is None
    assert _detect_caption("$6.649.999", match_price="$1") is None
    assert _detect_caption("$6.649.998") is None


def test_f3_accepts_canonical_price_formats_without_touching_anchor():
    """SOAT/Matrícula/trámites/PRICE_PACKAGE_ANCHOR no deben romper matching."""
    from app.services.catalog_service import PRICE_PACKAGE_ANCHOR

    assert _detect_caption(
        "$6.649.999",
        match_price="$6.649.999 (incluye SOAT, Matrícula, y tramites)",
    ) is not None
    assert _detect_caption(
        "$6.649.999 (incluye SOAT, Matrícula y trámites)",
        match_price="$6.649.999 (incluye SOAT, Matrícula, y tramites)",
    ) is not None
    assert _detect_caption(
        "$6.649.999 " + PRICE_PACKAGE_ANCHOR,
        match_price="$6.649.999 (incluye SOAT, Matrícula, y tramites)",
    ) is not None
    assert _detect_caption("$6,649,999", match_price="$6.649.999") is not None


LONG_PIVOT = (
    "No manejo la Boxer directamente, pero tengo la TVS SPORT 100 ELS "
    "que es su equivalente ideal y superior por su eficiencia, economía, "
    "durabilidad, respaldo de marca, red de talleres y bajo costo de "
    "mantenimiento en cada uno de sus componentes y servicios."
)
COMPACT_PIVOT = (
    "No manejo la Boxer directamente, pero tengo la TVS SPORT 100 ELS "
    "que es su equivalente ideal y superior por su eficiencia."
)


@pytest.mark.asyncio
async def test_f4_bounded_retry_once_for_verbose_competitor_pivot(monkeypatch):
    """Pivote válido que no cabe en 4/350 → un retry compacto, nunca loop."""
    cerebro = CerebroIA()
    cerebro.client = MagicMock()
    cerebro._model_id = "gemini-2.0-flash"
    cerebro._catalog_service = _stub_catalog(dict(MATCH))
    cerebro.motor_financiero = None

    verbose_output = "\n".join([
        LONG_PIVOT,
        "Ficha Tecnica: TVS SPORT 100 ELS",
        "$6.649.999 (incluye SOAT, Matrícula y trámites)",
        f"![TVS SPORT 100 ELS]({IMAGE_URL})",
        "¿Te gustaría conocer más detalles de esta moto?",
    ])
    compact_output = "\n".join([
        COMPACT_PIVOT,
        "Ficha Tecnica: TVS SPORT 100 ELS · 💰 Precio: $6.649.999 (incluye SOAT, Matrícula y trámites)",
        f"![TVS SPORT 100 ELS]({IMAGE_URL})",
        "¿Te gustaría conocer más detalles de esta moto?",
    ])
    assert len(verbose_output) > 350
    # El texto crudo incluye el token de imagen; el contrato 4/350 aplica al
    # caption renderizado que se envía como caption.
    _compact_ctx = _context(ai_response=compact_output)
    assert _compact_ctx is not None
    _compact_rendered = _render_competitor_pivot_caption(
        _detect_valid_competitor_pivot(compact_output, _compact_ctx)
    )
    assert _compact_rendered is not None
    assert len(_compact_rendered) <= 350

    tool_response = _MockResponse(
        [_MockCandidate(_MockContent([
            _MockPart(function_call=_MockFunctionCall("search_catalog", {"query": "Boxer"}))
        ]))]
    )
    verbose_response = _MockResponse(
        [_MockCandidate(_MockContent([_MockPart(text=verbose_output)]))]
    )
    compact_response = _MockResponse(
        [_MockCandidate(_MockContent([_MockPart(text=compact_output)]))]
    )
    responses = iter([tool_response, verbose_response, compact_response])
    calls = []

    async def fake_call(*args, **kwargs):
        calls.append((args, kwargs))
        return next(responses)

    monkeypatch.setattr(cerebro, "_call_gemini_with_retry_async", fake_call)
    monkeypatch.setattr("app.services.ai_brain.SDK_AVAILABLE", True)

    prospect = {"nombre": "Ana", "ciudad": "Bogotá", "forma_pago": "Crédito"}
    result = await cerebro._generate_with_retry_async(QUERY, "", prospect, [], False)

    # tool turn + verbose + UN retry compacto = 3 llamadas (retry máximo 1).
    assert len(calls) == 3
    retry_prompt = str(calls[2][0][1])
    assert "Conserva" in retry_prompt
    assert "ventaja" in retry_prompt
    assert "No inventes" in retry_prompt
    assert COMPACT_PIVOT in result
    assert LONG_PIVOT not in result
    assert prospect.get("_competitor_pivot_validated") is True
    assert prospect.get("_competitor_pivot_context", {}).get("pivot_line") == COMPACT_PIVOT


@pytest.mark.asyncio
async def test_f4_retry_is_not_recursive_and_fails_explicitly(monkeypatch):
    """Si el retry sigue verbose, no hay loop; queda UNPRESERVABLE + reason."""
    cerebro = CerebroIA()
    cerebro.client = MagicMock()
    cerebro._model_id = "gemini-2.0-flash"
    cerebro._catalog_service = _stub_catalog(dict(MATCH))
    cerebro.motor_financiero = None

    verbose_output = "\n".join([
        LONG_PIVOT,
        "Ficha Tecnica: TVS SPORT 100 ELS",
        "$6.649.999 (incluye SOAT, Matrícula y trámites)",
        "¿Te gustaría conocer más detalles de esta moto?",
    ])
    tool_response = _MockResponse(
        [_MockCandidate(_MockContent([
            _MockPart(function_call=_MockFunctionCall("search_catalog", {"query": "Boxer"}))
        ]))]
    )
    verbose1 = _MockResponse([_MockCandidate(_MockContent([_MockPart(text=verbose_output)]))])
    verbose2 = _MockResponse([_MockCandidate(_MockContent([_MockPart(text=verbose_output)]))])
    responses = iter([tool_response, verbose1, verbose2])
    calls = []

    async def fake_call(*args, **kwargs):
        calls.append((args, kwargs))
        return next(responses)

    monkeypatch.setattr(cerebro, "_call_gemini_with_retry_async", fake_call)
    monkeypatch.setattr("app.services.ai_brain.SDK_AVAILABLE", True)

    prospect = {}
    await cerebro._generate_with_retry_async(QUERY, "", prospect, [], False)
    assert len(calls) == 3  # exactamente un retry, sin recursión
