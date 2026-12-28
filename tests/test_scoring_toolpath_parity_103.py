"""
[BOT-BUILD-SCORING-TOOLPATH-103] Paridad Vía A (herramienta) ↔ Vía B (Juez).

Denominador aditivo: 21 pines. El defecto que se ancla:
  - `calculate_credit_score` recibía la OCUPACIÓN (`Empleado`, `Independiente`)
    como si fuera el tipo de CONTRATO y caía al default de 300 puntos.
  - El ingreso crudo (`"3411810"`, `"2 SMLV"`) no se bandeaba en el path
    herramienta, mientras el Juez sí lo bandeaba antes de calcular.
  - El string `"No"` de gas natural es truthy en Python y contaminaba la
    decisión de estrategia/ruta.

Arreglo:
  - `contrato` es campo de primera clase, keyword-only y SIN inferencia desde
    la ocupación (`"empleado"` → `None`, no `"fijo"`).
  - Un único normalizador de ingreso, idempotente sobre `POINTS_INCOME`.
  - Vocabulario accent-insensitive (`Sí`/`Si`, `mínimo`/`minimo`).
  - `is_gas_affirmative` como SSOT del booleano de gas.
  - Telemetría `[SCORE-TRACE]` sin PII y `[SCORE-DRIFT]` solo post-deploy.

Los 8 datos de la MATRIZ se evalúan con `CerebroIA._evaluate_profiling_matrix`
para que el pin 825/R1 no sea un caso aislado del scorer: exige matriz COMPLETA.
"""

import inspect
import logging
import re
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

import app.services.ai_brain as ai_brain_module
from app.services.ai_brain import (
    BLIND_CREDIT_DEFAULTS,
    CerebroIA,
    EXTRACTION_SCHEMA,
    _apply_blind_credit_defaults,
)
from app.services.financial_service import FinancialService
from app.services.judge_service import JudgeService
from app.services.memory_service import MemoryService
from app.services.scoring_service import (
    SCORING_MODEL_VERSION,
    ScoringService,
    is_gas_affirmative,
)


# ──────────────────────────────────────────────────────────────────────
# Fixtures / helpers
# ──────────────────────────────────────────────────────────────────────

def _matriz_completa(**overrides):
    """Los 8 datos de la MATRIZ en sus llaves canónicas del CRM."""
    data = {
        "exists": True,
        "nombre": "Ana",
        "ciudad": "Cali",
        "forma_pago": "Crédito",
        "moto_interest": "TVS SPORT 100 ELS",
        "habeas_data_accepted": True,
        "habeas_data_accepted_sent": True,
        # 1. Ocupación
        "ocupacion": "Empleado",
        # 2. Contrato (primera clase)
        "contrato": "Indefinido",
        # 3. Ingresos
        "ingresos_mensuales": "2 SMLV",
        # 4. Reportes Datacrédito
        "datacredito": "Sin experiencia",
        # 5. Gastos mensuales
        "gastos_mensuales": "800000",
        # 6. Gas natural (Brilla)
        "tiene_gas_natural": "Sí",
        # 7. Vivienda
        "vivienda": "Propia",
        # 8. Plan celular
        "plan_celular": "Sí",
    }
    data.update(overrides)
    return data


def _tool_args(prospect):
    """Argumentos que el LLM envía a calculate_credit_score (Vía A)."""
    return dict(
        ocupacion_y_contrato=prospect["ocupacion"],
        contrato=prospect["contrato"],
        ingresos_demostrables=prospect["ingresos_mensuales"],
        historial_datacredito=prospect["datacredito"],
        plan_celular=prospect["plan_celular"],
    )


@pytest.fixture
def service():
    return ScoringService()


# ──────────────────────────────────────────────────────────────────────
# PINES 1-4 — Reproducción del defecto y objetivos de negocio
# ──────────────────────────────────────────────────────────────────────

def test_pin_01_reproduccion_460_del_defecto(service):
    """Repro histórica del defecto: 300*0.35 + 500*0.45 + 400*0.20 + 50 = 460.

    El 460 exigía TRES fallos simultáneos: ocupación tomada como contrato
    (300), hábito neutral (500) e ingreso crudo no bandeado (default 400).
    El pin reconstruye esos puntos legacy y demuestra que el path herramienta
    ya no los produce: el mismo ingreso crudo ahora se bandea (1000).
    """
    legacy_points = (
        service._get_points(service.POINTS_CONTRACT, "Empleado", 300),
        service._get_points(service.POINTS_HABIT, "Sin experiencia", 500),
        service._get_points(service.POINTS_INCOME, "3411810", 400),
    )
    assert legacy_points == (300, 500, 400)
    legacy_score = int(round(
        legacy_points[0] * 0.35 + legacy_points[1] * 0.45
        + legacy_points[2] * 0.20 + 50
    ))
    assert legacy_score == 460

    # Mismo insumo, nuevo path: ingreso bandeado y contrato aún ausente → 580.
    assert service.calculate_score(
        "Empleado", "Sin experiencia", "3411810", "Sí"
    ) == 580
    assert service.calculate_score(
        "Empleado", "Sin experiencia", "3411810", "Sí"
    ) != 460


def test_pin_02_toolpath_judge_paridad_sobre_los_8_datos(service):
    """Vía A y Vía B deben puntuar idéntico con los mismos 8 datos crudos."""
    prospect = _matriz_completa()
    args = _tool_args(prospect)

    tool_score = service.calculate_score(
        args["ocupacion_y_contrato"],
        args["historial_datacredito"],
        args["ingresos_demostrables"],
        args["plan_celular"],
        contrato=args["contrato"],
    )
    judge_score, _ = service.score_from_prospect_data(prospect)

    assert tool_score == judge_score == 825


def test_pin_03_ocho_datos_matriz_completa_producen_825_ruta_1(service):
    """Los 8 datos de la MATRIZ, completos, cierran en 825/R1 (Banco)."""
    cerebro = CerebroIA()
    prospect = _matriz_completa()

    rows, next_pending = cerebro._evaluate_profiling_matrix(prospect)
    assert len(rows) == 8
    assert all(value for _, value in rows), f"Fila sin capturar: {rows}"
    assert next_pending is None

    score, _ = service.score_from_prospect_data(prospect)
    assert score == 825
    assert service.resolve_cierre_route(score, prospect["tiene_gas_natural"]) == 1


def test_pin_04_paso_2_ciego_540_ruta_2(service):
    """Crédito Ciego (PASO 2): defaults deterministas → 540/R2, NUNCA 825.

    El blind no debe inyectar `contrato`: si lo hiciera, el score saltaría a
    825 y se cerraría una ruta Banco sin contrato declarado.
    """
    args = _apply_blind_credit_defaults({}, {"exists": True})

    assert "contrato" not in args
    assert "contrato" not in BLIND_CREDIT_DEFAULTS
    assert args["ocupacion_y_contrato"] == "Empleado"
    assert args["historial_datacredito"] == "Sin experiencia"
    assert args["ingresos_demostrables"] == "SMLV"

    score = service.calculate_score(
        args["ocupacion_y_contrato"],
        args["historial_datacredito"],
        args["ingresos_demostrables"],
        args["plan_celular"],
        contrato=args.get("contrato") or None,
    )
    assert score == 540
    assert service.resolve_cierre_route(score, False) == 2


# ──────────────────────────────────────────────────────────────────────
# PINES 5-10 — Normalización única (ingreso, vocabulario, plan, gas)
# ──────────────────────────────────────────────────────────────────────

def test_pin_05_normalizador_de_ingreso_idempotente(service):
    """`_income_to_band` es idempotente y respeta los cortes del SMLV."""
    canonical = (
        "mayor a 2 smlv",
        "1-2 smlv",
        "menos del minimo",
        "2 millones",
        "variable",
    )
    for band in canonical:
        first = service._income_to_band(band)
        assert first == band, f"Banda canónica re-mapeada: {band!r} -> {first!r}"
        assert service._income_to_band(first) == first

    numeric_band = service._income_to_band("3411810")
    assert numeric_band == "mayor a 2 smlv"
    assert service._income_to_band(numeric_band) == numeric_band

    # Cortes exactos: 2*SMLV, 1*SMLV y por debajo.
    assert service._income_to_band(str(2 * service.SMLV_COP)) == "mayor a 2 smlv"
    assert service._income_to_band(str(service.SMLV_COP)) == "1-2 smlv"
    assert service._income_to_band(str(service.SMLV_COP - 1)) == "menos del minimo"


def test_pin_06_vocabulario_de_contrato(service):
    """El vocabulario real del contrato mapea a sus puntos canónicos."""
    expected = {
        "Indefinido": 1000,
        "Término fijo": 800,
        "Obra labor": 600,
        "Independiente": 500,
        "Informal": 300,
        "Desempleado": 0,
        "Empleado": 300,  # sin contrato declarado → default, jamás "fijo"
    }
    for value, points in expected.items():
        assert service._get_points(service.POINTS_CONTRACT, value, 300) == points


def test_pin_07_vocabulario_de_habito_y_guarda_de_negacion(service):
    """Hábito de pago y guarda anti-falso-positivo ('no reportado' ≠ reportado)."""
    expected = {
        "Al día": 1000,
        "Al dia": 1000,
        "Mora < 30": 700,
        "Mora reciente": 700,
        "Mora > 60": 300,
        "Reportado": 0,
        "Castigado": 0,
        "Sin experiencia": 500,
    }
    for value, points in expected.items():
        assert service._get_points(service.POINTS_HABIT, value, 500) == points

    # La negación no debe disparar la llave positiva: cae al default neutral.
    assert service._get_points(service.POINTS_HABIT, "No reportado", 500) == 500
    assert service._get_points(service.POINTS_HABIT, "Sin reportes", 500) == 500


def test_pin_08_vocabulario_de_ingreso(service):
    """Lenguaje real de ingresos → banda categórica de POINTS_INCOME."""
    expected = {
        "2 SMLV": "mayor a 2 smlv",
        "dos salarios mínimos": "mayor a 2 smlv",
        "el mínimo": "1-2 smlv",
        "un smlv": "1-2 smlv",
        "menos de un SMLV": "menos del minimo",
        "3411810": "mayor a 2 smlv",
        "$3.411.810": "mayor a 2 smlv",
        "2 millones": "2 millones",
        "variable": "variable",
    }
    for value, band in expected.items():
        assert service._income_to_band(value) == band, f"{value!r} → banda incorrecta"


def test_pin_09_plan_celular_accent_insensitive(service):
    """'Sí'/'Si'/'SÍ' otorgan +50; 'No' (y vacío) no otorgan bonus."""
    base = service.calculate_score("Obra labor", "Sin experiencia", "1-2 smlv", "No")
    assert base == 595

    for affirmative in ("Sí", "Si", "SÍ", "si", "sí", True, 1):
        assert service.calculate_score(
            "Obra labor", "Sin experiencia", "1-2 smlv", affirmative
        ) == 645, f"Plan afirmativo no bonificó: {affirmative!r}"

    for negative in ("No", "NO", "no", "Nunca", False, 0, "", None):
        assert service.calculate_score(
            "Obra labor", "Sin experiencia", "1-2 smlv", negative
        ) == 595, f"Plan negativo bonificó: {negative!r}"


def test_pin_10_gas_bool_paridad_entre_paths(service):
    """El string 'No' jamás debe comportarse como gas afirmativo."""
    assert is_gas_affirmative(True) is True
    assert is_gas_affirmative(1) is True
    for affirmative in ("Sí", "Si", "sí", "si", "SÍ"):
        assert is_gas_affirmative(affirmative) is True
    for negative in ("No", "NO", "no", "", None, False, 0, "tal vez"):
        assert is_gas_affirmative(negative) is False

    # Ruta: con "No", 499 no puede caer en Brilla (R3); con "Sí", sí.
    assert service.resolve_cierre_route(499, "No") == 4
    assert service.resolve_cierre_route(499, "Sí") == 3

    # Estrategia: reportado + gas "No" no activa la prioridad Brilla.
    strategy = service.determine_strategy(
        score=850, tiene_gas_natural="No", historial_datacredito="Reportado"
    )
    assert strategy["strategy"] == "BANCO"
    strategy_gas = service.determine_strategy(
        score=850, tiene_gas_natural="Sí", historial_datacredito="Reportado"
    )
    assert strategy_gas["strategy"] == "BRILLA"


# ──────────────────────────────────────────────────────────────────────
# PINES 11-16 — Contrato de primera clase y wiring de handlers
# ──────────────────────────────────────────────────────────────────────

def test_pin_11_contrato_prevalece_sobre_ocupacion(service):
    """`contrato` explícito manda; la ocupación sola NO infiere contrato."""
    sin_contrato = service.calculate_score(
        "Empleado", "Sin experiencia", "2 SMLV", "Sí"
    )
    assert sin_contrato == 580  # contrato default 300, no 800 ("fijo")

    con_contrato = service.calculate_score(
        "Empleado", "Sin experiencia", "2 SMLV", "Sí", contrato="Indefinido"
    )
    assert con_contrato == 825

    # Si `contrato` viene vacío, se conserva el campo fusionado legacy.
    assert service.calculate_score(
        "Indefinido", "Sin experiencia", "2 SMLV", "Sí", contrato=""
    ) == 825


def test_pin_12_contrato_es_keyword_only_y_no_rompe_posicionales(service):
    """`contrato` va al final y keyword-only: las llamadas posicionales siguen."""
    params = list(inspect.signature(ScoringService.calculate_score).parameters.values())
    assert params[-1].name == "contrato"
    assert params[-1].kind is inspect.Parameter.KEYWORD_ONLY

    # 3 y 4 posicionales siguen siendo legales.
    assert service.calculate_score("Indefinido", "Al día", "mayor a 2 smlv") == 1000
    assert service.calculate_score(
        "Indefinido", "Al día", "mayor a 2 smlv", "Sí"
    ) == 1000

    with pytest.raises(TypeError):
        service.calculate_score(
            "Indefinido", "Al día", "mayor a 2 smlv", "Sí", "Indefinido"
        )


def test_pin_13_score_from_prospect_data_lee_contrato(service):
    """El Juez lee `contrato` (y sus alias) tanto plano como en `extracted`."""
    base = {
        "ocupacion": "Empleado",
        "ingresos_mensuales": "2 SMLV",
        "datacredito": "Sin experiencia",
        "plan_celular": "Sí",
    }

    for key in ("contrato", "tipo_contrato", "tipo_de_contrato"):
        prospect = dict(base)
        prospect[key] = "Indefinido"
        score, _ = service.score_from_prospect_data(prospect)
        assert score == 825, f"El Juez ignoró {key!r}"

    nested = {"extracted": dict(base, contrato="Indefinido")}
    assert service.score_from_prospect_data(nested)[0] == 825


def test_pin_14_financial_service_forward_contrato():
    """FinancialService (path legacy) reenvía `contrato` al scoring SSOT."""
    financial = FinancialService()
    financial._config_service = MagicMock()
    financial._config_service.get_partners_config.return_value = {
        "link_banco_bogota": "https://example.test/banco"
    }

    result = financial.evaluate_profile(_matriz_completa())

    assert result["score"] == 825
    assert result["strategy"] == "BANCO"
    assert result["entity"] == "Banco de Bogotá"
    # [BOT-BUILD-CIERRE-RUTA-LEGACY-H1] 825 cierra en R1 (Banco).
    assert result["cierre_ruta"] == 1


@pytest.mark.asyncio
async def test_pin_15_handler_scoring_service_pasa_contrato(monkeypatch):
    """Handler `is_scoring_service`: el contrato del tool-call llega al scorer."""
    cerebro = CerebroIA()
    cerebro.motor_financiero = ScoringService()
    prospect = _matriz_completa()

    captured = {}
    real_calculate = cerebro.motor_financiero.calculate_score

    def spy(*args, **kwargs):
        captured["args"] = args
        captured["kwargs"] = kwargs
        return real_calculate(*args, **kwargs)

    cerebro.motor_financiero.calculate_score = spy

    class _Part:
        def __init__(self, function_call=None, text=None):
            self.function_call = function_call
            self.text = text

    class _Content:
        def __init__(self, parts):
            self.parts = parts

    class _Candidate:
        def __init__(self, content):
            self.content = content

    class _Response:
        def __init__(self, candidates):
            self.candidates = candidates

    def _tool_response():
        fc = MagicMock()
        fc.name = "calculate_credit_score"
        fc.args = dict(
            ocupacion="Empleado",
            contrato="Indefinido",
            ingresos_demostrables="2 SMLV",
            datacredito="Sin experiencia",
            plan_celular="Sí",
            tiene_gas_natural="Sí",
        )
        return _Response([_Candidate(_Content([_Part(function_call=fc)]))])

    def _text_response(text):
        return _Response([_Candidate(_Content([_Part(text=text)]))])

    calls = {"n": 0}

    async def mock_call(*args, **kwargs):
        calls["n"] += 1
        if calls["n"] == 1:
            return _tool_response()
        return _text_response("Listo, tu estudio de crédito quedó calculado.")

    with patch.object(cerebro, "_call_gemini_with_retry_async", side_effect=mock_call), \
         patch.object(ai_brain_module, "LANGFUSE_AVAILABLE", False), \
         patch.object(ai_brain_module, "SDK_AVAILABLE", True):
        await cerebro.pensar_respuesta(
            "ya respondí todo",
            prospect_data=prospect,
            history=[{"role": "model", "content": "Política de privacidad"}],
        )

    assert captured["kwargs"]["contrato"] == "Indefinido"
    assert captured["kwargs"]["ocupacion_y_contrato"] == "Empleado"
    assert prospect["_score_resultado"]["score"] == 825


def test_pin_16_handler_legacy_y_declaracion_de_tool(monkeypatch):
    """Handler legacy reenvía `contrato` y la tool lo declara como parámetro."""
    src = inspect.getsource(CerebroIA._generate_with_retry_async)
    assert 'contrato=f_args.get("contrato") or (prospect_data or {}).get("contrato", "")' in src
    assert "contrato=contrato_val or None" in src

    extracted = EXTRACTION_SCHEMA["properties"]["extracted"]["properties"]
    assert extracted["contrato"]["type"] == "STRING"
    assert "PROHIBIDO inferirlo" in extracted["contrato"]["description"]

    cerebro = CerebroIA()
    with patch.object(ai_brain_module, "SDK_AVAILABLE", True):
        tools = cerebro._create_tools({})
    declarations = [
        decl for tool in (tools or []) for decl in (tool.function_declarations or [])
    ]
    credit = next((d for d in declarations if d.name == "calculate_credit_score"), None)
    assert credit is not None
    props = (credit.parameters.properties if credit.parameters else {}) or {}
    assert "contrato" in props


# ──────────────────────────────────────────────────────────────────────
# PINES 17-21 — Blind, matriz, telemetría y drift post-deploy
# ──────────────────────────────────────────────────────────────────────

def test_pin_17_blind_defaults_no_pisan_datos_reales():
    """Los defaults ciegos no inyectan contrato ni pisan ingreso/ocupación."""
    args = _apply_blind_credit_defaults({}, {"exists": True})
    assert "contrato" not in args

    # Un contrato explícito del LLM evita el default de ocupación (alias).
    args_contrato = _apply_blind_credit_defaults({"contrato": "Indefinido"}, None)
    assert args_contrato["contrato"] == "Indefinido"
    assert "ocupacion_y_contrato" not in args_contrato

    # Un ingreso real del CRM evita el default "SMLV".
    args_ingreso = _apply_blind_credit_defaults(
        {}, {"ingresos_mensuales": "3411810"}
    )
    assert "ingresos_demostrables" not in args_ingreso


def test_pin_18_matriz_contrato_primera_clase_sin_inferencia():
    """Contrato se captura solo con señal explícita; 'Empleado' no infiere."""
    cerebro = CerebroIA()

    assert cerebro._evaluate_profiling_matrix({})[1] == "Ocupación"
    assert cerebro._evaluate_profiling_matrix({"ocupacion": "Empleado"})[1] == "Contrato"
    assert cerebro._evaluate_profiling_matrix(
        {"ocupacion": "Empleado", "contrato": "Indefinido"}
    )[1] == "Ingresos"

    # Señal explícita de contrato dentro de la ocupación legacy sí cuenta.
    assert cerebro._evaluate_profiling_matrix({"ocupacion": "Independiente"})[1] == "Ingresos"
    assert cerebro._evaluate_profiling_matrix(
        {"ocupacion": "Empleada término fijo"}
    )[1] == "Ingresos"

    checklist = cerebro._build_profiling_checklist(
        {"ocupacion": "Empleado", "contrato": "Indefinido"}
    )
    assert '<item nombre="Contrato" estado="CAPTURADO">Indefinido</item>' in checklist

    pendiente = cerebro._build_profiling_checklist({"ocupacion": "Empleado"})
    assert '<item nombre="Contrato" estado="PENDIENTE"/>' in pendiente


def test_pin_19_score_trace_sin_pii(service, caplog):
    """`[SCORE-TRACE]` solo expone puntos/versión: ni ingresos ni teléfonos."""
    prospect = _matriz_completa(ingresos_mensuales="3.411.810")

    with caplog.at_level(logging.INFO, logger="app.services.scoring_service"):
        tool_score = service.calculate_score(
            prospect["ocupacion"],
            prospect["datacredito"],
            prospect["ingresos_mensuales"],
            prospect["plan_celular"],
            contrato=prospect["contrato"],
        )
        judge_score, _ = service.score_from_prospect_data(prospect)

    assert tool_score == judge_score == 825

    traces = [r.getMessage() for r in caplog.records if "[SCORE-TRACE]" in r.getMessage()]
    assert len(traces) == 2, f"Se esperaban 2 trazas (tool + judge): {traces}"
    assert all(trace.startswith("[SCORE-TRACE] model_version=103") for trace in traces)

    for trace in traces:
        assert "3.411.810" not in trace
        assert "3411810" not in trace
        assert "3001234567" not in trace
        # Ningún campo del trace legítimo supera 4 dígitos (puntos máx. 1000).
        assert not re.search(r"\b\d{7,}\b", trace), f"Posible PII en trace: {trace}"


def test_pin_20_score_drift_solo_para_documentos_sellados(caplog):
    """`[SCORE-DRIFT]` solo se emite para docs con `scoring_model_version` vigente."""
    judge = JudgeService(cerebro_ia=MagicMock())
    judge._client = None

    drifteado = _matriz_completa()
    drifteado["score_resultado"] = 999
    drifteado["scoring_model_version"] = SCORING_MODEL_VERSION

    with caplog.at_level(logging.WARNING, logger="app.services.judge_service"):
        approved, reason = judge._check_scoring_consistency("Texto neutral.", drifteado)
    assert approved is True and reason == ""
    assert "[SCORE-DRIFT] persisted=999 recomputed=825" in caplog.text

    # Doc legacy sin marca: exento de drift aunque el score persistido difiera.
    caplog.clear()
    legacy = _matriz_completa()
    legacy["score_resultado"] = 999
    with caplog.at_level(logging.WARNING, logger="app.services.judge_service"):
        judge._check_scoring_consistency("Texto neutral.", legacy)
    assert "[SCORE-DRIFT]" not in caplog.text

    # Doc sellado con versión anterior: tampoco participa.
    caplog.clear()
    viejo = _matriz_completa()
    viejo["score_resultado"] = 999
    viejo["scoring_model_version"] = SCORING_MODEL_VERSION - 1
    with caplog.at_level(logging.WARNING, logger="app.services.judge_service"):
        judge._check_scoring_consistency("Texto neutral.", viejo)
    assert "[SCORE-DRIFT]" not in caplog.text


@pytest.mark.asyncio
async def test_pin_21_persistencia_sella_model_version():
    """Todo score persistido post-deploy queda sellado con la versión 103."""
    db = MagicMock()
    memory = MemoryService(db=db)
    txn = MagicMock()
    txn._begin = AsyncMock()
    txn._rollback = AsyncMock()
    txn._commit = AsyncMock()
    txn.set = MagicMock()
    db.transaction.return_value = txn

    parent_doc = MagicMock()
    hist_doc = MagicMock()
    parent_doc.collection.return_value.document.return_value = hist_doc
    parent_doc.get = AsyncMock(
        return_value=MagicMock(exists=True, to_dict=lambda: {})
    )
    db.collection.return_value.document.return_value = parent_doc

    await memory.persist_credit_score_result(
        "573001234567", 825, "✅ Score: 825 | BANCO"
    )

    parent_payload = txn.set.call_args_list[0].args[1]
    assert parent_payload["score_resultado"] == 825
    assert parent_payload["scoring_model_version"] == SCORING_MODEL_VERSION == 103
