#!/usr/bin/env python3
"""
[BOT-BUILD-PASO1-LIVE-VERIFICATION-004] Verificador F5 del cierre de PASO 1.

Módulo PURO (sin I/O): parsea entradas de Cloud Logging, acuses de Meta e
historial de Firestore, y evalúa los invariantes del ticket
BOT-BUILD-PASO1-CLOSING-FIX-001:

  - cierre canónico de PASO 1 ("¿Te interesa esta moto?") sin la pregunta de
    identidad ("¿Con quién tengo el gusto?"),
  - imagen PASO 1 antes que texto PASO 3/4 por timestamp de Meta,
  - followup PASO 3/4 recibido dentro del deadline,
  - gate PR2 resuelto por acuse (sin timeout/error/failed/skip).

La orquestación en vivo vive en run_wave.py; la correlación Langfuse en
analyze_wave.py.
"""
from __future__ import annotations

import ast
import json
import re
import unicodedata
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, Iterable, List, Optional

CANONICAL_CLOSING = "¿Te interesa esta moto?"
IDENTITY_CLOSING_TOKENS = (
    "con quién tengo el gusto",
    "con quien tengo el gusto",
)
FOLLOWUP_DEADLINE_S = 15.0
ACK_ACCEPTED = ("sent", "delivered", "read")
PAYLOAD_ORDER_FORBIDDEN = (
    "gate_timeout",
    "gate_error",
    "gate_failed",
    "followup_dispatch_failed",
    "followup_skipped",
)


# ---------------------------------------------------------------------------
# Helpers de normalización
# ---------------------------------------------------------------------------
def strip_accents(text: Any) -> str:
    normalized = unicodedata.normalize("NFKD", str(text))
    return "".join(c for c in normalized if unicodedata.category(c) != "Mn")


def normalize_text(text: Any) -> str:
    return strip_accents(text).strip().lower()


def log_text(entry: Dict[str, Any]) -> str:
    payload = entry.get("jsonPayload") or {}
    return (entry.get("textPayload") or "") + (payload.get("message") or "")


def sort_entries(entries: Iterable[Dict[str, Any]]) -> List[Dict[str, Any]]:
    def _key(entry: Dict[str, Any]) -> str:
        return str(entry.get("timestamp") or "")

    return sorted(entries, key=_key)


def parse_iso(ts: str) -> datetime:
    return datetime.fromisoformat(str(ts).replace("Z", "+00:00"))


def epoch_of(ts: Optional[str]) -> Optional[int]:
    if not ts:
        return None
    return int(parse_iso(ts).timestamp())


# ---------------------------------------------------------------------------
# Parsers de Cloud Logging
# ---------------------------------------------------------------------------
_META_PAYLOAD_RE = re.compile(
    r"\[META-PAYLOAD\]\s+phone_number_id=\S+\s+payload=(\{.*\})\s*$"
)
_IMAGE_SENT_RE = re.compile(r"Imagen enviada a \d+ wamid=(\S+)")
_TEXT_SENT_RE = re.compile(r"Mensaje enviado a \S+ \| ID: (\S+)")
_COMPOSE_RE = re.compile(
    r"\[PASO1-COMPOSE\].*?payloads=(\d+)\s+has_image=(\w+)\s+has_price=(\w+)"
)
_CREDIT_EXCEPTION_RE = re.compile(r"\[PASO1-CREDIT-EXCEPTION\]")
_TURN_ID_RE = re.compile(r"\[EGRESS-FORENSIC\].*?turn_id=(\S+)")
_RAW_WEBHOOK_RE = re.compile(r"RADAR WEBHOOK RAW PAYLOAD:\s*(\{.*\})\s*$")


def extract_meta_payloads(entries: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Payloads de egreso en orden, con wamid correlacionado por secuencia.

    Devuelve dicts {kind: image|text, caption|text, wamid, timestamp}.
    """
    records: List[Dict[str, Any]] = []
    for entry in sort_entries(entries):
        text = log_text(entry)
        match = _META_PAYLOAD_RE.search(text)
        if match:
            try:
                payload = ast.literal_eval(match.group(1))
            except (ValueError, SyntaxError):
                payload = {}
            image = payload.get("image") if isinstance(payload, dict) else None
            if isinstance(image, dict):
                records.append(
                    {
                        "kind": "image",
                        "caption": str(image.get("caption") or ""),
                        "wamid": None,
                        "timestamp": entry.get("timestamp"),
                    }
                )
            elif isinstance(payload.get("text"), dict):
                records.append(
                    {
                        "kind": "text",
                        "text": str(payload["text"].get("body") or ""),
                        "wamid": None,
                        "timestamp": entry.get("timestamp"),
                    }
                )
            continue
        sent = _IMAGE_SENT_RE.search(text)
        if sent:
            target = next(
                (
                    record
                    for record in reversed(records)
                    if record["kind"] == "image" and not record["wamid"]
                ),
                None,
            )
            if target is None:
                target = {
                    "kind": "image",
                    "caption": "",
                    "wamid": None,
                    "timestamp": entry.get("timestamp"),
                }
                records.append(target)
            target["wamid"] = sent.group(1)
            continue
        sent = _TEXT_SENT_RE.search(text)
        if sent:
            target = next(
                (
                    record
                    for record in reversed(records)
                    if record["kind"] == "text" and not record["wamid"]
                ),
                None,
            )
            if target is None:
                target = {
                    "kind": "text",
                    "text": "",
                    "wamid": None,
                    "timestamp": entry.get("timestamp"),
                }
                records.append(target)
            target["wamid"] = sent.group(1)
    return records


def extract_status_events(entries: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Acuses de Meta (sent/delivered/read/failed) deduplicados y en orden."""
    events: List[Dict[str, Any]] = []
    seen = set()
    for entry in sort_entries(entries):
        match = _RAW_WEBHOOK_RE.search(log_text(entry))
        if not match:
            continue
        try:
            payload = json.loads(match.group(1))
        except (ValueError, TypeError):
            continue
        for entry_obj in payload.get("entry", []) or []:
            for change in entry_obj.get("changes", []) or []:
                value = change.get("value") or {}
                for status in value.get("statuses", []) or []:
                    key = (
                        status.get("id"),
                        status.get("status"),
                        status.get("timestamp"),
                    )
                    if key in seen:
                        continue
                    seen.add(key)
                    try:
                        ts = int(status.get("timestamp"))
                    except (TypeError, ValueError):
                        ts = None
                    events.append(
                        {
                            "wamid": status.get("id"),
                            "status": status.get("status"),
                            "timestamp": ts,
                            "recipient": status.get("recipient_id"),
                        }
                    )
    return events


def extract_paso1_compose(entries: List[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    for entry in sort_entries(entries):
        match = _COMPOSE_RE.search(log_text(entry))
        if match:
            return {
                "payloads": int(match.group(1)),
                "has_image": match.group(2).lower() == "true",
                "has_price": match.group(3).lower() == "true",
            }
    return None


def extract_credit_exception_logged(entries: List[Dict[str, Any]]) -> bool:
    return any(_CREDIT_EXCEPTION_RE.search(log_text(e)) for e in entries)


def extract_payload_order(entries: List[Dict[str, Any]]) -> List[str]:
    return [
        log_text(e)
        for e in sort_entries(entries)
        if "[PAYLOAD-ORDER]" in log_text(e)
    ]


def extract_turn_ids(entries: List[Dict[str, Any]]) -> List[str]:
    return [
        match.group(1)
        for match in (_TURN_ID_RE.search(log_text(e)) for e in sort_entries(entries))
        if match
    ]


# ---------------------------------------------------------------------------
# [BOT-BUILD-F5-PROBE-DEBUG-006] Query y correlación
# ---------------------------------------------------------------------------
_WAMID_RE = re.compile(r"wamid\.[A-Za-z0-9+/=_-]+")


def build_log_needles(
    phone: str,
    *,
    msg_ids: Iterable[str] = (),
    wamids: Iterable[str] = (),
) -> List[str]:
    """
    Agujas ordenadas por precisión para la query de Cloud Logging.

    `[PAYLOAD-ORDER]` NO incluye phone/msg_id: sólo puede recuperarse por
    wamid. Los envíos y el raw webhook sí incluyen phone/msg_id.
    """
    needles: List[str] = []
    for value in list(msg_ids) + list(wamids):
        value = str(value or "").strip()
        if value and value not in needles:
            needles.append(value)
    if phone and phone not in needles:
        needles.append(phone)
    return needles


def dedupe_log_entries(entries: Iterable[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Deduplica entradas solapadas de varias queries (por insertId/log)."""
    seen = set()
    unique: List[Dict[str, Any]] = []
    for entry in entries:
        key = (
            entry.get("insertId"),
            entry.get("timestamp"),
            log_text(entry)[:200],
        )
        if key in seen:
            continue
        seen.add(key)
        unique.append(entry)
    return sort_entries(unique)


def extract_wamids(entries: Iterable[Dict[str, Any]]) -> List[str]:
    """Todos los wamids vistos (imagen, followup, acuses), en orden de aparición."""
    found: List[str] = []
    for entry in sort_entries(entries):
        for match in _WAMID_RE.finditer(log_text(entry)):
            value = match.group(0)
            if value not in found:
                found.append(value)
    return found


def correlate_langfuse_observations(
    observations: Iterable[Dict[str, Any]],
    *,
    session_id: str,
    windows: Iterable[tuple],
    tolerance_s: float = 60.0,
) -> Dict[int, List[str]]:
    """
    Correlación Langfuse v2 pura para la sonda F5.

    `windows`: (iteration, trigger_started_at ISO, deadline_s). Filtra por
    sessionId y ventana temporal; devuelve {iteration: [traceId, ...]}.
    """
    observations = list(observations)
    result: Dict[int, List[str]] = {}
    for iteration, start_iso, deadline_s in windows:
        start = parse_iso(start_iso)
        end = start + timedelta(seconds=float(deadline_s) + tolerance_s)
        trace_ids = sorted(
            {
                str(obs.get("traceId"))
                for obs in observations
                if obs.get("traceId")
                and obs.get("sessionId") == session_id
                and obs.get("startTime")
                and start <= parse_iso(obs["startTime"]) <= end
            }
        )
        result[int(iteration)] = trace_ids
    return result


# ---------------------------------------------------------------------------
# Evidencia y verificación
# ---------------------------------------------------------------------------
def _first_ts(events: List[Dict[str, Any]], wamid: Optional[str], status: str) -> Optional[int]:
    if not wamid:
        return None
    values = [
        e["timestamp"]
        for e in events
        if e.get("wamid") == wamid and e.get("status") == status and e.get("timestamp")
    ]
    return min(values) if values else None


def _status_seen(events: List[Dict[str, Any]], wamid: Optional[str], status: str) -> bool:
    return any(e.get("wamid") == wamid and e.get("status") == status for e in events)


def build_evidence(
    entries: List[Dict[str, Any]],
    history: List[Dict[str, Any]],
    *,
    trigger_started_at: str,
    phone: str,
    run_id: str,
    iteration: int,
    deadline_s: float = FOLLOWUP_DEADLINE_S,
    trigger_msg_id: str = "",
) -> Dict[str, Any]:
    """Construye la evidencia verbatim de una iteración F5."""
    ordered = sort_entries(entries)
    payloads = extract_meta_payloads(ordered)
    statuses = extract_status_events(ordered)
    images = [p for p in payloads if p["kind"] == "image"]
    texts = [p for p in payloads if p["kind"] == "text"]
    image = images[0] if images else {}
    # El followup es el primer texto posterior a la imagen (el acuse del /reset
    # queda fuera de la ventana, que arranca en el trigger).
    followup = next(
        (
            t
            for t in texts
            if image.get("timestamp") is None
            or t.get("timestamp") is None
            or str(t.get("timestamp")) >= str(image.get("timestamp"))
        ),
        texts[0] if texts else {},
    )

    trigger_dt = parse_iso(trigger_started_at) if trigger_started_at else None

    def _after_trigger(message: Dict[str, Any]) -> bool:
        """Descarta historial previo si /reset no purgó (timestamp si está disponible)."""
        ts = message.get("timestamp")
        if ts is None or trigger_dt is None:
            return True
        try:
            return ts >= trigger_dt
        except TypeError:
            return True

    history_model = [
        m
        for m in history
        if str(m.get("role", "")).lower() in ("model", "assistant")
        and _after_trigger(m)
    ]
    history_paso1 = next(
        (m for m in history_model if "ficha tecnica" in normalize_text(m.get("content"))),
        None,
    )
    history_followup = next(
        (
            m
            for m in history_model
            if "autorizas el tratamiento" in normalize_text(m.get("content"))
        ),
        None,
    )

    image_wamid = image.get("wamid")
    followup_wamid = followup.get("wamid")
    trigger_epoch = epoch_of(trigger_started_at)

    return {
        "run_id": run_id,
        "scenario": "paso1_closing_fix",
        "iteration": iteration,
        "phone_ref": f"+57***{phone[-4:]}",
        "trigger_started_at": trigger_started_at,
        "trigger_epoch": trigger_epoch,
        "deadline_s": deadline_s,
        "credit_exception_logged": extract_credit_exception_logged(ordered),
        "paso1_compose": extract_paso1_compose(ordered),
        "turn_ids": extract_turn_ids(ordered),
        "image": {
            "wamid": image_wamid,
            "caption_verbatim": image.get("caption")
            or (history_paso1 or {}).get("content", ""),
        },
        "followup": {
            "wamid": followup_wamid,
            "text_verbatim": (history_followup or {}).get("content", ""),
        },
        # [BOT-BUILD-F5-PROBE-DEBUG-006] Conteo de egresos por tipo: la
        # duplicación de PASO 1 se juzga con hechos, no con impresiones.
        "egress": {
            "trigger_msg_id": trigger_msg_id,
            "image_count": len(images),
            "image_wamids": [p.get("wamid") for p in images if p.get("wamid")],
            "text_count": len(texts),
            "text_wamids": [p.get("wamid") for p in texts if p.get("wamid")],
        },
        "history_paso1_verbatim": (history_paso1 or {}).get("content", ""),
        "statuses": statuses,
        "timestamps": {
            "image_sent": _first_ts(statuses, image_wamid, "sent"),
            "text_sent": _first_ts(statuses, followup_wamid, "sent"),
            "image_delivered": _first_ts(statuses, image_wamid, "delivered"),
            "text_delivered": _first_ts(statuses, followup_wamid, "delivered"),
        },
        "payload_order_logs": extract_payload_order(ordered),
    }


def verify(evidence: Dict[str, Any]) -> Dict[str, Any]:
    """Evalúa los pines runtime exigidos por PLANNER sobre la evidencia."""
    caption = str(evidence.get("image", {}).get("caption_verbatim") or "")
    caption_norm = normalize_text(caption)
    followup_text = str(evidence.get("followup", {}).get("text_verbatim") or "")
    followup_norm = normalize_text(followup_text)
    compose = evidence.get("paso1_compose") or {}
    ts = evidence.get("timestamps") or {}
    statuses = evidence.get("statuses") or []
    order_logs = " \n ".join(evidence.get("payload_order_logs") or [])
    image_wamid = evidence.get("image", {}).get("wamid")
    followup_wamid = evidence.get("followup", {}).get("wamid")
    deadline = float(evidence.get("deadline_s") or FOLLOWUP_DEADLINE_S)

    image_sent = ts.get("image_sent")
    text_sent = ts.get("text_sent")
    image_delivered = ts.get("image_delivered")
    text_delivered = ts.get("text_delivered")
    trigger_epoch = evidence.get("trigger_epoch")
    egress = evidence.get("egress") or {}
    caption_questions = re.findall(r"¿[^¿?\n]*\?", caption)
    final_question = caption_questions[-1] if caption_questions else ""
    # [BOT-BUILD-F5-PROBE-RESET-WAMID-012] Eventos atribuidos a los payloads
    # PASO 1. El universo excluye deliberadamente `/reset` y otros envíos.
    paso1_status_events = [
        e for e in statuses if e.get("wamid") in (image_wamid, followup_wamid)
    ]

    checks = {
        "credit_exception_logged": bool(evidence.get("credit_exception_logged")),
        "compose_payloads_2": compose.get("payloads") == 2,
        "compose_has_image": compose.get("has_image") is True,
        "compose_has_price": compose.get("has_price") is True,
        "caption_canonical_closing": CANONICAL_CLOSING in caption,
        # [BOT-BUILD-F5-PROBE-DEBUG-006] El contrato es sobre el cierre FINAL,
        # no sobre una aparición intermedia de la pregunta canónica.
        "caption_final_question_canonical": normalize_text(final_question)
        == normalize_text(CANONICAL_CLOSING),
        "caption_no_identity_closing": not any(
            token in caption_norm for token in IDENTITY_CLOSING_TOKENS
        ),
        "caption_has_ficha_and_price": (
            "ficha tecnica" in caption_norm and bool(re.search(r"\$\s*\d", caption))
        ),
        "image_wamid_captured": bool(image_wamid),
        "followup_wamid_captured": bool(followup_wamid),
        "wamids_distinct": bool(
            image_wamid and followup_wamid and image_wamid != followup_wamid
        ),
        "image_ack_sent": image_sent is not None,
        "followup_ack_sent": text_sent is not None,
        "image_sent_before_text": bool(
            image_sent is not None and text_sent is not None and image_sent < text_sent
        ),
        "followup_sent_within_deadline": bool(
            image_sent is not None
            and text_sent is not None
            and (text_sent - image_sent) <= deadline
        ),
        "followup_delivered_within_deadline": bool(
            trigger_epoch is not None
            and text_delivered is not None
            and (text_delivered - trigger_epoch) <= deadline
        ),
        "image_delivered_before_text": bool(
            image_delivered is not None
            and text_delivered is not None
            and image_delivered < text_delivered
        ),
        "no_failed_status": not any(
            e.get("status") == "failed"
            and e.get("wamid") in (image_wamid, followup_wamid)
            for e in statuses
        ),
        # Un solo PASO1 por turno: si no, la duplicación es un hecho medible.
        "paso1_image_count_one": int(egress.get("image_count") or 0) <= 1,
        "paso1_wamids_unique": len(set(egress.get("image_wamids") or [])) <= 1,
        # Sin logs [PAYLOAD-ORDER] recuperados, los checks "no_gate_*" serían
        # vacuamente verdes: se exige evidencia de captura.
        "payload_order_logs_captured": bool((evidence.get("payload_order_logs") or [])),
        "payload_order_gate_resolved": "gate_resolved" in order_logs,
        "no_gate_timeout": "gate_timeout" not in order_logs,
        "no_gate_error": "gate_error" not in order_logs,
        "no_gate_failed": "gate_failed" not in order_logs,
        "no_followup_dispatch_failed": "followup_dispatch_failed" not in order_logs,
        "no_followup_skipped": "followup_skipped" not in order_logs,
        "followup_text_captured": bool(followup_text.strip()),
        "followup_has_paso3": bool(
            re.search(r"\$\s*\d", followup_text)
            and ("cuota" in followup_norm or "meses" in followup_norm)
        ),
        "followup_has_paso4": "autorizas el tratamiento" in followup_norm,
        "turn_id_captured": bool(evidence.get("turn_ids")),
        # [BOT-BUILD-F5-PROBE-RESET-WAMID-012] Alcance explícito: este check
        # valida SOLO el contrato PASO 1 (image_wamid + followup_wamid). Los
        # acuses de `/reset` u otros mensajes out-of-scope de la ventana NO se
        # juzgan aquí: `/reset` se envía antes del trigger y sus webhooks
        # `sent`/`delivered` pueden llegar después de `trigger_started`.
        # No es un check vacuamente verde: exige que todo status atribuido a
        # los payloads PASO 1 tenga un estado Meta reconocido; una imagen o
        # followup con estado desconocido lo roja. `failed` de image/followup
        # sigue rechazado por `no_failed_status`.
        "no_unknown_status_wamid_for_paso1": bool(paso1_status_events)
        and all(
            e.get("status") in (*ACK_ACCEPTED, "failed")
            for e in paso1_status_events
        ),
    }

    # delivered del followup es requisito de "recibido"; image delivered solo
    # se exige para el orden delivered cuando Meta lo expone.
    required = [
        key
        for key in checks
        if key
        not in (
            "image_delivered_before_text",
        )
    ]
    errors = [key for key in required if not checks[key]]
    return {
        "checks": checks,
        "errors": errors,
        "verdict": "VERDE" if not errors else "ROJO",
    }


def render_markdown(report: Dict[str, Any]) -> str:
    lines = [
        f"# F5 PASO1 closing fix — {report.get('run_id')}",
        "",
        f"- Escenario: `{report.get('scenario')}`",
        f"- Teléfono: `{report.get('phone_ref')}`",
        f"- Iteraciones: {len(report.get('iterations') or [])}",
        f"- Veredicto: **{report.get('verdict')}**",
        "",
        "| # | Veredicto | Errores |",
        "|---|---|---|",
    ]
    for item in report.get("iterations") or []:
        result = item.get("result") or {}
        errors = ", ".join(result.get("errors") or []) or "—"
        lines.append(
            f"| {item.get('iteration')} | {result.get('verdict')} | {errors} |"
        )
    lines.append("")
    for item in report.get("iterations") or []:
        lines.append(f"## Iteración {item.get('iteration')}")
        lines.append("")
        lines.append(f"- Evidencia: `{report.get('run_id')}/iteration_{item.get('iteration'):02d}.json`")
        image = item.get("image") or {}
        followup = item.get("followup") or {}
        lines.append(f"- Caption PASO 1: {image.get('caption_verbatim')!r}")
        lines.append(f"- Followup PASO 3/4: {followup.get('text_verbatim')!r}")
        lines.append(f"- Timestamps: `{item.get('timestamps')}`")
        lines.append("")
    return "\n".join(lines)
