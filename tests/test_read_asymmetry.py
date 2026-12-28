"""
test_read_asymmetry.py — Pruebas de Asimetría de Lectura (v7.7.0)

WHY este archivo fue reescrito:
  El refactor b4471b3 eliminó _get_prospect_data_sync y normalizó las llaves
  canónicas de Firestore de 'habeasData'/'serviciosPublicos' a 'habeas_data_accepted'/'servicios_publicos'.
  Los tests anteriores exigían la arquitectura pre-v7.7.0 y fallaban con:
    - AttributeError: '_get_prospect_data_sync'
    - KeyError: 'habeasData'

  Esta versión testea el contrato ACTUAL del MemoryService:
    - Firestore usa llaves en snake_case: habeas_data_accepted, servicios_publicos
    - get_prospect_data() (async) devuelve esas llaves directamente
    - create_prospect_if_missing() inicializa con 'habeas_data_accepted': False
"""
import pytest
from unittest.mock import MagicMock, AsyncMock
from app.services.memory_service import MemoryService
from tests.conftest import AsyncStreamMock


@pytest.fixture
def memory_service():
    mock_db = MagicMock()
    return MemoryService(db=mock_db)


@pytest.mark.asyncio
async def test_template_sanitization_initialization(memory_service):
    """
    Test Rule: TEMPLATE_SANITIZATION (v7.7.0)
    Verifica que create_prospect_if_missing usa SOLO llaves canónicas (habeas_data_accepted,
    servicios_publicos) y NO llaves legacy (habeasData, serviciosPublicos,
    habeas_data_accepted).

    WHY async: create_prospect_if_missing es un coroutine nativo desde v6.9.6.
    Llamarlo sin await no ejecuta el cuerpo y set() nunca se invoca.
    """
    # Mock: prospect does not exist
    mock_doc_snap = MagicMock()
    mock_doc_snap.exists = False

    mock_doc_ref = AsyncMock()
    mock_doc_ref.get.return_value = mock_doc_snap
    mock_doc_ref.set = AsyncMock()
    mock_doc_ref.create = AsyncMock()

    def collection_side_effect(name):
        col_mock = MagicMock()
        if name == "prospectos":
            # Support both document-level and historial subcollection access
            doc_mock = MagicMock()
            doc_mock.get = mock_doc_ref.get
            doc_mock.set = mock_doc_ref.set
            doc_mock.create = mock_doc_ref.create
            # historial subcollection for clear_memory zombie purge
            historial_mock = MagicMock()
            historial_mock.stream.return_value = AsyncStreamMock([])
            doc_mock.collection.return_value = historial_mock
            col_mock.document.return_value = doc_mock
        return col_mock

    memory_service._db.collection.side_effect = collection_side_effect

    # Mock batch for clear_memory
    batch_mock = MagicMock()
    batch_mock.commit = AsyncMock()
    memory_service._db.batch.return_value = batch_mock

    phone = "573001234567"
    await memory_service.create_prospect_if_missing(phone)

    mock_doc_ref.create.assert_called_once()
    sent_data = mock_doc_ref.create.call_args[0][0]

    # Canonical keys (v7.7.0)
    assert "habeas_data_accepted" in sent_data, "Must use canonical key 'habeas_data_accepted'"
    assert "servicios_publicos" in sent_data, "Must use canonical key 'servicios_publicos'"
    assert sent_data["habeas_data_accepted"] is False
    assert sent_data["servicios_publicos"] is None

    # Legacy keys must NOT exist in new prospects
    assert "habeasData" not in sent_data, "Legacy key 'habeasData' must not be written"
    assert "serviciosPublicos" not in sent_data, "Legacy key 'serviciosPublicos' must not be written"
    assert "habeas_data" not in sent_data, "Deprecated alias 'habeas_data' must not be written"


@pytest.mark.asyncio
async def test_reverse_mapping_retrieval(memory_service):
    """
    Test Rule: CANONICAL_READ (v7.7.0)
    Verifica que get_prospect_data() lee correctamente las llaves canónicas de
    Firestore y las retorna usando el mismo esquema snake_case.

    WHY renombrado desde REVERSE_MAPPING: La arquitectura v7.7.0 eliminó el
    mapeo bidireccional (habeasData <-> habeas_data_accepted). Ahora hay una
    sola llave canónica: 'habeas_data_accepted'.
    """
    mock_doc = MagicMock()
    mock_doc.exists = True
    # Firestore document with v7.7.0 canonical keys
    mock_doc.to_dict.return_value = {
        "habeas_data_accepted": True,
        "servicios_publicos": "Brilla",
        "nombre": "Test User",
        "habeas_data_accepted_sent": True,
    }

    mock_doc_ref = AsyncMock()
    mock_doc_ref.get.return_value = mock_doc

    # Mock _find_prospect_ref to bypass Firestore query
    memory_service._find_prospect_ref = AsyncMock(return_value=mock_doc_ref)

    result = await memory_service.get_prospect_data("573001234567")

    # Canonical read contract
    assert result["habeas_data_accepted"] is True, "habeas_data_accepted debe leerse directamente de Firestore"
    assert result["servicios_publicos"] == "Brilla"
    assert result["nombre"] == "Test User"
    assert result["exists"] is True

    # Legacy alias must NOT be produced by get_prospect_data
    assert "habeasData" not in result, "get_prospect_data no debe generar alias legacy"


@pytest.mark.asyncio
async def test_collision_neutralization_priority(memory_service):
    """
    Test Rule: LATCH_PREVAILS_ON_COLLISION (v7.7.0)
    Si Firestore tiene habeas_data_accepted=True, el merge debe mantener True incluso si
    la IA extrae habeas_data_accepted=False en la misma sesión.

    WHY: El latch en _merge_extracted_data (línea 279-285) garantiza que un campo
    que ya es True no pueda revertir a False — protección contra race conditions
    y extracción errónea de IA.
    """
    current_data = {
        "habeas_data_accepted": True,        # Canonical — already accepted
        "habeas_data_accepted_source": "explicit_user_affirmative",
        "servicios_publicos": "Crediorbe"
    }
    incoming_data = {
        "habeas_data_accepted": False,       # AI attempts rollback — latch must block
        "servicios_publicos": None  # Empty — must not overwrite existing
    }

    merged = memory_service._merge_extracted_data(current_data, incoming_data)

    # Latch: canonical True must survive the False attempt
    assert merged["habeas_data_accepted"] is True, "El latch canónico debe prevalecer sobre la extracción errónea"
    # Existing servicios_publicos must not be overwritten by None
    assert "servicios_publicos" not in merged, "None no debe sobreescribir el valor existente válido"
