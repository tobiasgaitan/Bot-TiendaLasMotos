"""
Pins de Paridad Ponytail en vía Admin — [M3-DEUDA-VIVA-001 / DV-2]

Invariante BOT-PONYTAIL-200: la activación de `human_help_requested` debe
despriorizar el ponytail (campo `ponytail_status` = "DEPRIORITIZED") en paridad
byte/valor con la vía router.

[BOT-STATE-LATCH-ATOMIC-001] Identidad única: la vía admin resuelve docId con
el resolvedor central bare-first (fallback +57... legado) y crea doc BARE con
precondición create() cuando no existe ninguno. Ya no existe query legacy por
campo `celular` ni creación de doc `+57...`.
"""
from pathlib import Path
from unittest.mock import MagicMock, patch

from app.routers import admin
from app.routers.admin import _set_human_help_status_direct

PHONE_RAW = "573192564288"
BARE_ID = "573192564288"
PLUS_ID = "+573192564288"


def _build_firestore_mock(*, bare_exists: bool, plus_exists: bool = False):
    """Firestore sync mockeado con resolvedor dual bare/+57."""
    mock_db = MagicMock()
    prospectos = mock_db.collection.return_value

    bare_ref = MagicMock(name="bare_ref")
    bare_ref.get.return_value.exists = bare_exists
    bare_ref.create = MagicMock(name="bare_ref.create")
    bare_ref.update = MagicMock(name="bare_ref.update")

    plus_ref = MagicMock(name="plus_ref")
    plus_ref.get.return_value.exists = plus_exists
    plus_ref.create = MagicMock(name="plus_ref.create")
    plus_ref.update = MagicMock(name="plus_ref.update")

    refs = {BARE_ID: bare_ref, PLUS_ID: plus_ref}
    prospectos.document.side_effect = lambda doc_id: refs[doc_id]
    return mock_db, bare_ref, plus_ref


def _run_helper(mock_db, status: bool) -> None:
    with patch.object(admin, "firestore") as mock_firestore:
        mock_firestore.Client.return_value = mock_db
        mock_firestore.SERVER_TIMESTAMP = "SERVER_TS"
        _set_human_help_status_direct(PHONE_RAW, status)


def _single_payload(write_mock) -> dict:
    write_mock.assert_called_once()
    return write_mock.call_args[0][0]


# ── DV-2-PIN-1: actualización de doc existente (bare) ─────────────────────────

def test_dv2_direct_doc_activation_deprioritizes_ponytail():
    """DV-2-PIN-1: activación (status=True) sobre doc bare existente inyecta
    ponytail_status=DEPRIORITIZED en el mismo payload (paridad CH-4)."""
    mock_db, bare_ref, plus_ref = _build_firestore_mock(bare_exists=True)
    _run_helper(mock_db, status=True)

    payload = _single_payload(bare_ref.update)
    assert payload["human_help_requested"] is True
    assert payload["ponytail_status"] == "DEPRIORITIZED", (
        f"Falta despriorizado ponytail (BOT-PONYTAIL-200) en rama directa: {payload}"
    )
    assert bare_ref.create.call_count == 0
    assert plus_ref.update.call_count == 0
    assert plus_ref.create.call_count == 0


# ── DV-2-PIN-2: fallback +57... legado (sin bare) ─────────────────────────────

def test_dv2_plus_only_fallback_updates_plus_doc_and_never_creates_bare():
    """Si solo existe el doc +57... legado, se actualiza ese doc (fallback) y
    no se crea un duplicado bare."""
    mock_db, bare_ref, plus_ref = _build_firestore_mock(
        bare_exists=False, plus_exists=True
    )
    _run_helper(mock_db, status=True)

    payload = _single_payload(plus_ref.update)
    assert payload["human_help_requested"] is True
    assert payload["ponytail_status"] == "DEPRIORITIZED"
    assert bare_ref.create.call_count == 0
    assert bare_ref.update.call_count == 0


# ── DV-2-PIN-3: creación de documento bare con precondición create() ──────────

def test_dv2_create_new_doc_activation_deprioritizes_ponytail():
    """DV-2-PIN-3: sin docs, el prospecto nace en docId bare con
    ponytail_status=DEPRIORITIZED desde el primer commit (create())."""
    mock_db, bare_ref, plus_ref = _build_firestore_mock(
        bare_exists=False, plus_exists=False
    )
    _run_helper(mock_db, status=True)

    payload = _single_payload(bare_ref.create)
    assert payload["human_help_requested"] is True
    assert payload["ponytail_status"] == "DEPRIORITIZED", (
        f"Falta despriorizado ponytail (BOT-PONYTAIL-200) en rama creación: {payload}"
    )
    assert payload["celular"] == BARE_ID
    assert plus_ref.create.call_count == 0


# ── DV-2-PIN-3b: dual -> prevalece bare ───────────────────────────────────────

def test_dv2_dual_docid_bare_prevails():
    mock_db, bare_ref, plus_ref = _build_firestore_mock(
        bare_exists=True, plus_exists=True
    )
    _run_helper(mock_db, status=True)

    payload = _single_payload(bare_ref.update)
    assert payload["ponytail_status"] == "DEPRIORITIZED"
    assert plus_ref.update.call_count == 0


# ── DV-2-PIN-4: no-regresión de reanudación ───────────────────────────────────

def test_dv2_resume_never_touches_ponytail():
    """DV-2-PIN-4: reanudación (status=False) NO escribe ponytail_status en
    ninguna rama (la vía router no tiene flujo de reanudación que replicar)."""
    scenarios = [
        (True, False),   # bare existente
        (False, True),   # fallback plus-only
        (False, False),  # creación bare
        (True, True),    # dual -> bare
    ]
    for bare_exists, plus_exists in scenarios:
        mock_db, bare_ref, plus_ref = _build_firestore_mock(
            bare_exists=bare_exists, plus_exists=plus_exists
        )
        _run_helper(mock_db, status=False)

        if bare_exists:
            payload = _single_payload(bare_ref.update)
        elif plus_exists:
            payload = _single_payload(plus_ref.update)
        else:
            payload = _single_payload(bare_ref.create)

        assert payload["human_help_requested"] is False
        assert "ponytail_status" not in payload, (
            f"Reanudación contaminó ponytail_status "
            f"(bare_exists={bare_exists}, plus_exists={plus_exists}): {payload}"
        )


# ── DV-2-PIN-5: guard estático Sincronía de Oficio ────────────────────────────

def test_dv2_admin_module_has_no_create_task():
    """DV-2-PIN-5 (guard estático): admin.py no introduce asyncio.create_task
    ni fire-and-forget (Sincronía de Oficio; el puente sigue siendo
    asyncio.to_thread bloqueante desde el endpoint)."""
    source = Path(admin.__file__).read_text(encoding="utf-8")
    assert "asyncio.create_task" not in source
    assert "create_task(" not in source
