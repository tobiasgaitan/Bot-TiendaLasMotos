"""
[BOT-BUILD-PASO1-LIVE-VERIFICATION-004] Pines del verificador F5 de PASO 1.

Cubren parsing de logs/statuses, el contrato verbatim del caption y las
mutaciones negativas exigidas por PLANNER (identidad, orden, deadline, gate).
"""
from __future__ import annotations

import copy
import json

import f5_paso1_probe as f5

PHONE = "573770090001"
TRIGGER_AT = "2026-12-10T00:00:00+00:00"
T0 = 1796860800  # epoch de TRIGGER_AT
IMAGE_WAMID = "wamid.IMG"
TEXT_WAMID = "wamid.TXT"
CAPTION = (
    "¡Hola! Soy Juan Pablo, asesor de Tienda Las Motos.\n"
    "Ficha Tecnica: TVS SPORT 100 ELS\n"
    "💰 Precio: $6.649.999 (incluye SOAT, Matrícula y trámites)\n"
    "¿Te interesa esta moto?"
)
FOLLOWUP = (
    "Si te interesa a crédito con la inicial de $832.900, las cuotas a 24 meses "
    "serían aproximadamente de $450.000. *Nota: Este es un valor aproximado.*\n\n"
    "Para hacer el estudio formal, ¿me autorizas el tratamiento de tus datos? "
    "(Política: https://tiendalasmotos.com/politica-de-privacidad)"
)


def _iso(offset: int) -> str:
    from datetime import datetime, timezone

    return datetime.fromtimestamp(T0 + offset, timezone.utc).isoformat()


def _entry(message: str, offset: int) -> dict:
    return {"timestamp": _iso(offset), "textPayload": message}


def _status_entry(wamid: str, status: str, offset: int) -> dict:
    payload = {
        "object": "whatsapp_business_account",
        "entry": [
            {
                "id": "1",
                "changes": [
                    {
                        "value": {
                            "messaging_product": "whatsapp",
                            "metadata": {"phone_number_id": "1"},
                            "statuses": [
                                {
                                    "id": wamid,
                                    "status": status,
                                    "timestamp": str(T0 + offset),
                                    "recipient_id": PHONE,
                                }
                            ],
                        },
                        "field": "messages",
                    }
                ],
            }
        ],
    }
    return _entry(f"RADAR WEBHOOK RAW PAYLOAD: {json.dumps(payload)}", offset)


def _green_entries() -> list:
    # El egreso real loguea repr(dict) (str nativo, emoji sin escapar).
    image_payload = repr(
        {
            "messaging_product": "whatsapp",
            "recipient_type": "individual",
            "to": PHONE,
            "type": "image",
            "image": {"link": "https://firebasestorage.example/x.png", "caption": CAPTION},
        }
    )
    return [
        _entry("[PASO1-CREDIT-EXCEPTION] phone=+573770090001 moto='TVS' source=texto", 0),
        _entry("[EGRESS-FORENSIC] turn_id=turn-abc phone=+573770090001", 1),
        _entry(
            "[PASO1-COMPOSE] phone=+573770090001 moto='TVS' payloads=2 "
            "has_image=True has_price=True",
            1,
        ),
        _entry(f"[META-PAYLOAD] phone_number_id=1 payload={image_payload}", 2),
        _entry(f"[META-PAYLOAD] Imagen enviada a {PHONE} wamid={IMAGE_WAMID}", 2),
        _entry("[PAYLOAD-ORDER] gate_resolved wamid=wamid.IMG status=sent waited_ms=10", 3),
        _entry(f"Mensaje enviado a {PHONE} | ID: {TEXT_WAMID}", 4),
        _entry("[PAYLOAD-ORDER] followup_dispatched wamid=wamid.IMG", 4),
        _status_entry(IMAGE_WAMID, "sent", 2),
        _status_entry(IMAGE_WAMID, "delivered", 3),
        _status_entry(TEXT_WAMID, "sent", 4),
        _status_entry(TEXT_WAMID, "delivered", 5),
    ]


def _green_history() -> list:
    return [
        {"role": "model", "content": CAPTION},
        {"role": "model", "content": FOLLOWUP},
    ]


def _green_evidence() -> dict:
    return f5.build_evidence(
        _green_entries(),
        _green_history(),
        trigger_started_at=TRIGGER_AT,
        phone=PHONE,
        run_id="run-test",
        iteration=1,
        deadline_s=15,
    )


# ── Parsers ──────────────────────────────────────────────────────────────
def test_extract_meta_payloads_pairs_image_and_text_wamids():
    payloads = f5.extract_meta_payloads(_green_entries())
    image = next(p for p in payloads if p["kind"] == "image")
    text = next(p for p in payloads if p["kind"] == "text")
    assert image["wamid"] == IMAGE_WAMID
    assert image["caption"] == CAPTION
    assert text["wamid"] == TEXT_WAMID


def test_extract_meta_payloads_creates_text_record_from_wamid_log_only():
    entries = [_entry(f"Mensaje enviado a {PHONE} | ID: {TEXT_WAMID}", 1)]
    payloads = f5.extract_meta_payloads(entries)
    assert payloads == [
        {"kind": "text", "text": "", "wamid": TEXT_WAMID, "timestamp": _iso(1)}
    ]


def test_extract_status_events_deduplicates_meta_retries():
    duplicated = [_status_entry(IMAGE_WAMID, "sent", 2)] * 2
    events = f5.extract_status_events(duplicated)
    assert len(events) == 1
    assert events[0]["status"] == "sent"


def test_extract_paso1_compose_and_credit_exception():
    entries = _green_entries()
    assert f5.extract_credit_exception_logged(entries) is True
    assert f5.extract_paso1_compose(entries) == {
        "payloads": 2,
        "has_image": True,
        "has_price": True,
    }


# ── Verificación positiva ────────────────────────────────────────────────
def test_verify_green_when_all_pins_hold():
    evidence = _green_evidence()
    result = f5.verify(evidence)
    assert result["errors"] == []
    assert result["verdict"] == "VERDE"
    assert evidence["timestamps"]["image_sent"] < evidence["timestamps"]["text_sent"]


# ── Mutaciones negativas exigidas por PLANNER ────────────────────────────
def _mutated(mutator) -> dict:
    evidence = copy.deepcopy(_green_evidence())
    mutator(evidence)
    return f5.verify(evidence)


def test_mutation_identity_closing_fails():
    def mutate(ev):
        ev["image"]["caption_verbatim"] = CAPTION.replace(
            "¿Te interesa esta moto?", "¿Con quién tengo el gusto?"
        )

    result = _mutated(mutate)
    assert result["verdict"] == "ROJO"
    assert "caption_canonical_closing" in result["errors"]
    assert "caption_no_identity_closing" in result["errors"]


def test_mutation_accentless_identity_closing_fails():
    def mutate(ev):
        ev["image"]["caption_verbatim"] = CAPTION.replace(
            "¿Te interesa esta moto?", "¿Con quien tengo el gusto?"
        )

    assert "caption_no_identity_closing" in _mutated(mutate)["errors"]


def test_mutation_inverted_sent_order_fails():
    def mutate(ev):
        ev["timestamps"]["image_sent"], ev["timestamps"]["text_sent"] = (
            ev["timestamps"]["text_sent"],
            ev["timestamps"]["image_sent"],
        )

    assert "image_sent_before_text" in _mutated(mutate)["errors"]


def test_mutation_followup_after_deadline_fails():
    def mutate(ev):
        ev["timestamps"]["text_delivered"] = ev["trigger_epoch"] + 30

    assert "followup_delivered_within_deadline" in _mutated(mutate)["errors"]


def test_mutation_gate_timeout_fails():
    def mutate(ev):
        ev["payload_order_logs"].append("[PAYLOAD-ORDER] gate_timeout wamid=X waited_ms=1")

    assert "no_gate_timeout" in _mutated(mutate)["errors"]


def test_mutation_missing_followup_text_fails():
    def mutate(ev):
        ev["followup"]["text_verbatim"] = ""

    errors = _mutated(mutate)["errors"]
    assert "followup_text_captured" in errors
    assert "followup_has_paso4" in errors


def test_mutation_failed_status_fails():
    def mutate(ev):
        ev["statuses"].append(
            {"wamid": IMAGE_WAMID, "status": "failed", "timestamp": T0 + 2, "recipient": PHONE}
        )

    assert "no_failed_status" in _mutated(mutate)["errors"]


def test_mutation_same_wamid_fails():
    def mutate(ev):
        ev["followup"]["wamid"] = ev["image"]["wamid"]

    assert "wamids_distinct" in _mutated(mutate)["errors"]


# ── [BOT-BUILD-F5-PROBE-DEBUG-006] Query / correlación / checks robustos ──
def test_build_log_needles_prioritizes_ids_and_dedupes():
    needles = f5.build_log_needles(
        PHONE,
        msg_ids=["f5_run_i01_trigger"],
        wamids=[IMAGE_WAMID, IMAGE_WAMID],
    )
    assert needles == ["f5_run_i01_trigger", IMAGE_WAMID, PHONE]


def test_extract_wamids_from_logs():
    entries = [
        _entry(f"Imagen enviada a {PHONE} wamid={IMAGE_WAMID}", 1),
        _entry(f"Mensaje enviado a {PHONE} | ID: {TEXT_WAMID}", 2),
        _status_entry(IMAGE_WAMID, "sent", 2),
    ]
    assert f5.extract_wamids(entries) == [IMAGE_WAMID, TEXT_WAMID]


def test_dedupe_log_entries_by_insert_id():
    entry = {"insertId": "abc", "timestamp": _iso(1), "textPayload": "x"}
    assert len(f5.dedupe_log_entries([entry, dict(entry)])) == 1


def test_correlate_langfuse_observations_by_session_and_window():
    observations = [
        {"traceId": "t1", "sessionId": f"wa_{PHONE}", "startTime": _iso(5)},
        {"traceId": "t2", "sessionId": f"wa_{PHONE}", "startTime": _iso(120)},
        {"traceId": "t3", "sessionId": "wa_otro", "startTime": _iso(5)},
    ]
    result = f5.correlate_langfuse_observations(
        observations,
        session_id=f"wa_{PHONE}",
        windows=[(1, TRIGGER_AT, 15)],
        tolerance_s=60,
    )
    assert result == {1: ["t1"]}


def test_mutation_canonical_not_final_fails():
    def mutate(ev):
        ev["image"]["caption_verbatim"] = CAPTION + "\n¿Quieres ver cuotas?"

    result = _mutated(mutate)
    assert "caption_final_question_canonical" in result["errors"]
    assert "caption_canonical_closing" not in result["errors"]


def test_mutation_duplicate_paso1_image_fails():
    def mutate(ev):
        ev["egress"]["image_count"] = 2

    assert "paso1_image_count_one" in _mutated(mutate)["errors"]


def test_mutation_missing_payload_order_logs_fails():
    def mutate(ev):
        ev["payload_order_logs"] = []

    errors = _mutated(mutate)["errors"]
    assert "payload_order_logs_captured" in errors
    assert "payload_order_gate_resolved" in errors


# ── [BOT-BUILD-F5-PROBE-RESET-WAMID-012] Alcance explícito del check PASO1 ──
RESET_WAMID = "wamid.RESET"


def test_status_scope_check_replaces_legacy_name_explicitly():
    checks = f5.verify(_green_evidence())["checks"]
    assert "no_unknown_status_wamid_for_paso1" in checks
    assert "no_unknown_status_wamid" not in checks


def test_reset_wamid_accepted_statuses_do_not_affect_paso1_scope():
    def mutate(ev):
        ev["statuses"] += [
            {"wamid": RESET_WAMID, "status": "sent", "timestamp": T0 - 1, "recipient": PHONE},
            {"wamid": RESET_WAMID, "status": "delivered", "timestamp": T0 - 1, "recipient": PHONE},
            {"wamid": RESET_WAMID, "status": "delivered", "timestamp": T0, "recipient": PHONE},
            {"wamid": RESET_WAMID, "status": "read", "timestamp": T0 + 1, "recipient": PHONE},
        ]

    result = _mutated(mutate)
    assert result["checks"]["no_unknown_status_wamid_for_paso1"] is True
    assert result["verdict"] == "VERDE"


def test_out_of_scope_unknown_wamid_is_documented_as_ignored():
    def mutate(ev):
        ev["statuses"].append(
            {"wamid": "wamid.OTRO", "status": "delivered", "timestamp": T0 + 1, "recipient": PHONE}
        )

    result = _mutated(mutate)
    assert result["checks"]["no_unknown_status_wamid_for_paso1"] is True
    assert result["verdict"] == "VERDE"


def test_paso1_unknown_status_is_rejected():
    def mutate(ev):
        ev["statuses"].append(
            {"wamid": IMAGE_WAMID, "status": "estado_desconocido", "timestamp": T0 + 2, "recipient": PHONE}
        )

    result = _mutated(mutate)
    assert result["checks"]["no_unknown_status_wamid_for_paso1"] is False
    assert result["verdict"] == "ROJO"


def test_scope_check_is_not_vacuous_without_paso1_statuses():
    def mutate(ev):
        ev["statuses"] = [
            s for s in ev["statuses"]
            if s.get("wamid") not in (IMAGE_WAMID, TEXT_WAMID)
        ]

    result = _mutated(mutate)
    assert result["checks"]["no_unknown_status_wamid_for_paso1"] is False


def test_image_failed_still_rejected():
    def mutate(ev):
        ev["statuses"].append(
            {"wamid": IMAGE_WAMID, "status": "failed", "timestamp": T0 + 2, "recipient": PHONE}
        )

    result = _mutated(mutate)
    assert result["verdict"] == "ROJO"
    assert "no_failed_status" in result["errors"]


def test_followup_failed_still_rejected():
    def mutate(ev):
        ev["statuses"].append(
            {"wamid": TEXT_WAMID, "status": "failed", "timestamp": T0 + 5, "recipient": PHONE}
        )

    result = _mutated(mutate)
    assert result["verdict"] == "ROJO"
    assert "no_failed_status" in result["errors"]


def test_payload_order_gate_failure_still_rejected_after_scope_change():
    def mutate(ev):
        ev["payload_order_logs"].append("[PAYLOAD-ORDER] gate_failed wamid=X action=send_followup")

    assert "no_gate_failed" in _mutated(mutate)["errors"]


def test_render_markdown_contains_verdict():
    report = {
        "run_id": "run-test",
        "scenario": "paso1_closing_fix",
        "phone_ref": "+57***0001",
        "verdict": "VERDE",
        "iterations": [{"iteration": 1, "result": {"verdict": "VERDE", "errors": []}}],
    }
    markdown = f5.render_markdown(report)
    assert "VERDE" in markdown
    assert "paso1_closing_fix" in markdown
