"""
[BOT-BUILD-MEDIA-PREUPLOAD-001] Pre-subida de imágenes a la WhatsApp Media API.

Contrato: con MEDIA_PREUPLOAD_ENABLED se envía `image.id` (media_id) y se cachea
por hash de contenido; cualquier fallo degrada a `image.link` sin romper el
envío. Pines:
  1. enabled -> payload image.id + caption (endpoint, pnid, Bearer, multipart)
  2. disabled -> payload legado image.link
  3. error HTTP de upload -> fallback a link
  4. timeout de descarga -> fallback a link
  5. imagen > 5 MB -> fallback a link
  6. MIME no soportado -> fallback a link
  7. cache hit por hash de contenido -> un solo upload
  8. TTL expirado -> re-upload
  9. la pre-subida jamás actúa sobre URLs no canónicas (egress_guard manda)
"""

from __future__ import annotations

from collections import OrderedDict

import httpx
import pytest
from unittest.mock import AsyncMock, MagicMock, patch

import app.services.whatsapp_service as wa_svc
from app.services.whatsapp_service import WhatsAppService

PHONE = "+573001112233"
PNID = "1021779847693778"
IMAGE_URL = (
    "https://firebasestorage.googleapis.com/v0/b/tiendalasmotos-documents/o/x.png?alt=media"
)
PNG_BYTES = b"\x89PNG\r\n\x1a\n" + b"0" * 64
MEDIA_ID = "1037543291543636"


class _Resp:
    def __init__(self, status_code=200, payload=None, content=b"", headers=None, text=""):
        self.status_code = status_code
        self._payload = payload or {}
        self.content = content
        self.headers = headers or {}
        self.text = text or str(self._payload)

    def json(self):
        return self._payload

    def raise_for_status(self):
        if self.status_code >= 400:
            request = httpx.Request("POST", "https://graph.facebook.com")
            response = httpx.Response(self.status_code, request=request, text=self.text)
            raise httpx.HTTPStatusError(
                f"HTTP {self.status_code}", request=request, response=response
            )


class _FakeClient:
    """Cliente httpx falso: secuencia de respuestas para get y post."""

    def __init__(self, get_resp=None, post_resps=None):
        self.get_resp = get_resp
        self.post_resps = list(post_resps or [])
        self.get_calls: list = []
        self.post_calls: list = []

    async def __aenter__(self):
        return self

    async def __aexit__(self, *args):
        return False

    async def get(self, url, **kwargs):
        self.get_calls.append((url, kwargs))
        if isinstance(self.get_resp, Exception):
            raise self.get_resp
        return self.get_resp

    async def post(self, url, **kwargs):
        self.post_calls.append((url, kwargs))
        if self.post_resps:
            resp = self.post_resps.pop(0)
        else:
            resp = _Resp(payload={"messages": [{"id": "wamid.OK"}]})
        if isinstance(resp, Exception):
            raise resp
        return resp


def _patch_client(fake: _FakeClient):
    return patch.object(wa_svc.httpx, "AsyncClient", return_value=fake)


@pytest.fixture
def service(monkeypatch) -> WhatsAppService:
    svc = WhatsAppService.__new__(WhatsAppService)
    svc.token = "TEST_TOKEN"
    svc.phone_number_id = PNID
    svc.headers = {
        "Authorization": "Bearer TEST_TOKEN",
        "Content-Type": "application/json",
    }
    svc._media_cache_entries = OrderedDict()
    monkeypatch.setattr(wa_svc.settings, "media_preupload_enabled", True)
    monkeypatch.setattr(wa_svc.settings, "media_preupload_budget_s", 6.0)
    monkeypatch.setattr(wa_svc.settings, "media_cache_max_entries", 512)
    monkeypatch.setattr(wa_svc.settings, "media_cache_ttl_days", 25)
    return svc


def _ok_download() -> _Resp:
    return _Resp(content=PNG_BYTES, headers={"content-type": "image/png"})


def _messages_ok() -> _Resp:
    return _Resp(payload={"messages": [{"id": "wamid.IMAGE"}]})


@pytest.mark.asyncio
async def test_1_enabled_sends_media_id_with_caption(service):
    fake = _FakeClient(
        get_resp=_ok_download(),
        post_resps=[_Resp(payload={"id": MEDIA_ID}), _messages_ok()],
    )
    with _patch_client(fake):
        await service.send_image_message(
            PHONE, IMAGE_URL, caption="Hola", phone_number_id=PNID
        )

    upload_url, upload_kw = fake.post_calls[0]
    assert upload_url == (
        f"https://graph.facebook.com/{wa_svc.settings.whatsapp_api_version}/{PNID}/media"
    )
    assert upload_kw["headers"] == {"Authorization": "Bearer TEST_TOKEN"}
    assert upload_kw["data"] == {"messaging_product": "whatsapp"}
    assert upload_kw["files"]["file"][1] == PNG_BYTES
    assert upload_kw["files"]["file"][2] == "image/png"

    _, msg_kw = fake.post_calls[1]
    assert msg_kw["json"]["image"] == {"id": MEDIA_ID, "caption": "Hola"}


@pytest.mark.asyncio
async def test_2_disabled_sends_link(service, monkeypatch):
    monkeypatch.setattr(wa_svc.settings, "media_preupload_enabled", False)
    fake = _FakeClient(get_resp=_ok_download(), post_resps=[_messages_ok()])
    with _patch_client(fake):
        await service.send_image_message(PHONE, IMAGE_URL, phone_number_id=PNID)

    assert fake.get_calls == []
    assert len(fake.post_calls) == 1
    _, msg_kw = fake.post_calls[0]
    assert msg_kw["json"]["image"] == {"link": IMAGE_URL}


@pytest.mark.asyncio
async def test_3_upload_http_error_falls_back_to_link(service):
    fake = _FakeClient(
        get_resp=_ok_download(),
        post_resps=[httpx.ConnectError("boom"), _messages_ok()],
    )
    with _patch_client(fake):
        await service.send_image_message(PHONE, IMAGE_URL, phone_number_id=PNID)

    _, msg_kw = fake.post_calls[-1]
    assert msg_kw["json"]["image"] == {"link": IMAGE_URL}


@pytest.mark.asyncio
async def test_4_download_timeout_falls_back_to_link(service):
    fake = _FakeClient(
        get_resp=httpx.ReadTimeout("timeout"), post_resps=[_messages_ok()]
    )
    with _patch_client(fake):
        await service.send_image_message(PHONE, IMAGE_URL, phone_number_id=PNID)

    _, msg_kw = fake.post_calls[-1]
    assert msg_kw["json"]["image"] == {"link": IMAGE_URL}


@pytest.mark.asyncio
async def test_5_oversized_image_falls_back_to_link(service):
    oversized = _Resp(
        content=b"x" * (wa_svc.MAX_MEDIA_UPLOAD_BYTES + 1),
        headers={"content-type": "image/png"},
    )
    fake = _FakeClient(get_resp=oversized, post_resps=[_messages_ok()])
    with _patch_client(fake):
        await service.send_image_message(PHONE, IMAGE_URL, phone_number_id=PNID)

    assert len(fake.post_calls) == 1
    _, msg_kw = fake.post_calls[0]
    assert msg_kw["json"]["image"] == {"link": IMAGE_URL}


@pytest.mark.asyncio
async def test_6_unsupported_mime_falls_back_to_link(service):
    pdf = _Resp(content=b"%PDF-1.7", headers={"content-type": "application/pdf"})
    fake = _FakeClient(get_resp=pdf, post_resps=[_messages_ok()])
    with _patch_client(fake):
        await service.send_image_message(PHONE, IMAGE_URL, phone_number_id=PNID)

    assert len(fake.post_calls) == 1
    _, msg_kw = fake.post_calls[0]
    assert msg_kw["json"]["image"] == {"link": IMAGE_URL}


@pytest.mark.asyncio
async def test_7_content_hash_cache_hit_skips_second_upload(service):
    fake = _FakeClient(
        get_resp=_ok_download(),
        post_resps=[
            _Resp(payload={"id": MEDIA_ID}),
            _messages_ok(),
            _messages_ok(),
        ],
    )
    with _patch_client(fake):
        await service.send_image_message(PHONE, IMAGE_URL, phone_number_id=PNID)
        await service.send_image_message(PHONE, IMAGE_URL, phone_number_id=PNID)

    upload_calls = [url for url, _ in fake.post_calls if url.endswith("/media")]
    assert len(upload_calls) == 1
    assert fake.post_calls[1][1]["json"]["image"] == {"id": MEDIA_ID}
    assert fake.post_calls[2][1]["json"]["image"] == {"id": MEDIA_ID}


@pytest.mark.asyncio
async def test_8_cache_ttl_expired_reuploads(service, monkeypatch):
    clock = {"t": 1000.0}
    monkeypatch.setattr(wa_svc, "_monotonic", lambda: clock["t"])
    fake = _FakeClient(
        get_resp=_ok_download(),
        post_resps=[
            _Resp(payload={"id": MEDIA_ID}),
            _messages_ok(),
            _Resp(payload={"id": "1037543291549999"}),
            _messages_ok(),
        ],
    )
    with _patch_client(fake):
        await service.send_image_message(PHONE, IMAGE_URL, phone_number_id=PNID)
        clock["t"] += 26 * 86400
        await service.send_image_message(PHONE, IMAGE_URL, phone_number_id=PNID)

    upload_calls = [url for url, _ in fake.post_calls if url.endswith("/media")]
    assert len(upload_calls) == 2


@pytest.mark.asyncio
async def test_9_preupload_never_bypasses_egress_guard():
    from app.routers import whatsapp as wa

    sender = MagicMock()
    sender.send_image_message = AsyncMock(return_value={"messages": [{"id": "wamid.X"}]})
    text_sender = AsyncMock(return_value=True)
    with patch.object(wa, "_send_whatsapp_message", text_sender):
        await wa._send_whatsapp_image(
            PHONE,
            "https://evil.example.com/moto.png",
            caption="Hola",
            phone_number_id=PNID,
            meta_sender=sender,
        )

    sender.send_image_message.assert_not_called()
    text_sender.assert_awaited_once()
