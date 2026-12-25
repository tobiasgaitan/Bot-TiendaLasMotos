"""
[BOT-SEC-DOCS-PRIV-IMPL-001] Privacidad de documentos de identidad en Storage.

Pins unitarios de StorageService.upload_document:

  SDP-1  No invoca make_public() y no devuelve ninguna URL pública.
  SDP-2  La clave de objeto es documentos/{uuid} (UUIDv4), sin PII
         (teléfono, nombre ni tipo de documento).
  SDP-3  Devuelve los metadatos completos (bucket, generation, content_type,
         size, sha256) para registrarlos en Firestore.
  SDP-4  `generation` no entera ⇒ None (nunca un valor basura).
  SDP-5  Un error de subida se propaga (fail-closed: sin referencia de consuelo).
  SDP-6  La subida no pide ACL predefinida (solo storage.objects.create).
"""

import hashlib
import re
from unittest.mock import MagicMock

import pytest

from app.services.storage_service import StorageService

# UUIDv4 canónico en minúsculas.
_UUID_V4_RE = re.compile(
    r"^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$"
)

_FILE_BYTES = b"\xff\xd8\xff\xe0image-bytes-cedula"
_CONTENT_TYPE = "image/jpeg"
_BUCKET_NAME = "tests-docs-bucket"


def _service(bucket) -> StorageService:
    svc = StorageService.__new__(StorageService)
    svc._client = MagicMock(name="storage-client")
    svc._bucket = bucket
    return svc


def _bucket_with_blob(blob) -> MagicMock:
    bucket = MagicMock(name="bucket")
    bucket.name = _BUCKET_NAME
    bucket.blob = MagicMock(return_value=blob, name="bucket.blob")
    return bucket


def _blob(generation=123456789) -> MagicMock:
    blob = MagicMock(name="blob")
    blob.generation = generation
    blob.upload_from_string = MagicMock(name="upload_from_string")
    blob.make_public = MagicMock(name="make_public")
    blob.public_url = "https://storage.googleapis.com/PUBLIC-SHOULD-NEVER-LEAK"
    return blob


def test_sdp1_no_make_public_and_no_public_url():
    """SDP-1: el camino público está erradicado del upload."""
    blob = _blob()
    result = _service(_bucket_with_blob(blob)).upload_document(
        _FILE_BYTES, _CONTENT_TYPE
    )

    blob.make_public.assert_not_called()
    assert "https://storage.googleapis.com/PUBLIC-SHOULD-NEVER-LEAK" not in str(result)
    for value in result.values():
        if isinstance(value, str):
            assert not value.startswith(("http://", "https://", "gs://")), value


def test_sdp2_object_key_is_opaque_uuid_without_pii():
    """SDP-2: documentos/{uuid}, sin teléfono, nombre ni tipo."""
    bucket = _bucket_with_blob(_blob())
    result = _service(bucket).upload_document(_FILE_BYTES, _CONTENT_TYPE)

    object_key = bucket.blob.call_args.args[0]
    prefix, _, suffix = object_key.partition("/")
    assert prefix == "documentos"
    assert _UUID_V4_RE.match(suffix), object_key
    assert object_key == f"documentos/{result['doc_id']}"
    # Sin PII: ni teléfono, ni tipo de documento, ni nombre.
    for forbidden in ("573192564288", "3192564288", "cedula", "recibo", "gas", "prospectos"):
        assert forbidden not in object_key.lower()


def test_sdp3_returns_complete_private_metadata():
    """SDP-3: metadatos completos para Firestore; nada de URL."""
    blob = _blob(generation=42)
    result = _service(_bucket_with_blob(blob)).upload_document(
        _FILE_BYTES, _CONTENT_TYPE
    )

    assert set(result) == {
        "doc_id",
        "bucket",
        "object_key",
        "generation",
        "content_type",
        "size",
        "sha256",
    }
    assert result["bucket"] == _BUCKET_NAME
    assert result["generation"] == 42
    assert result["content_type"] == _CONTENT_TYPE
    assert result["size"] == len(_FILE_BYTES)
    assert result["sha256"] == hashlib.sha256(_FILE_BYTES).hexdigest()


@pytest.mark.parametrize("generation", [None, "123456789", 1.5, True])
def test_sdp4_non_integer_generation_is_none(generation):
    """SDP-4: solo int no-bool se propaga como generation."""
    blob = _blob(generation=generation)
    result = _service(_bucket_with_blob(blob)).upload_document(
        _FILE_BYTES, _CONTENT_TYPE
    )

    assert result["generation"] is None


def test_sdp5_upload_error_propagates_without_reference():
    """SDP-5: error de subida ⇒ excepción, sin dict de consuelo."""
    blob = _blob()
    blob.upload_from_string.side_effect = RuntimeError("storage down")

    with pytest.raises(RuntimeError, match="storage down"):
        _service(_bucket_with_blob(blob)).upload_document(_FILE_BYTES, _CONTENT_TYPE)

    blob.make_public.assert_not_called()


def test_sdp6_upload_requests_no_predefined_acl():
    """SDP-6: la subida no pide ACL alguna (solo objects.create)."""
    blob = _blob()
    _service(_bucket_with_blob(blob)).upload_document(_FILE_BYTES, _CONTENT_TYPE)

    blob.upload_from_string.assert_called_once_with(_FILE_BYTES, content_type=_CONTENT_TYPE)
