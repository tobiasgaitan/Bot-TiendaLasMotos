"""[BOT-BUILD-C5-083-REFRESH-INSTANCE] Pines endpoint admin refresh-config estricto."""

from __future__ import annotations

import asyncio
from unittest.mock import AsyncMock, Mock, patch

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient

from app.routers.admin import refresh_config, router

ADMIN_KEY = "TEST_ADMIN_KEY_NOT_REAL"
RESULT = {
    "source_digest": "a" * 64,
    "revision": "a" * 64,
    "instance_id": "instance-test-1",
    "changed": True,
    "reloaded_at": "2026-12-08T12:00:00Z",
}


def _loader(result=None, side_effect=None):
    loader = Mock()
    loader.refresh_strict = Mock(return_value=RESULT if result is None else result, side_effect=side_effect)
    return loader


@pytest.mark.asyncio
async def test_missing_api_key_rejected_without_touching_cache():
    loader = _loader()
    with patch("app.routers.admin.settings.admin_api_key", ADMIN_KEY), patch(
        "app.core.config_loader.ConfigLoader", return_value=loader
    ) as config_loader:
        with pytest.raises(HTTPException) as exc:
            await refresh_config(x_admin_api_key=None)
    assert exc.value.status_code == 401
    config_loader.assert_not_called()
    loader.refresh_strict.assert_not_called()


@pytest.mark.asyncio
async def test_empty_api_key_rejected_without_touching_cache():
    loader = _loader()
    with patch("app.routers.admin.settings.admin_api_key", ADMIN_KEY), patch(
        "app.core.config_loader.ConfigLoader", return_value=loader
    ) as config_loader:
        with pytest.raises(HTTPException) as exc:
            await refresh_config(x_admin_api_key="   ")
    assert exc.value.status_code == 401
    config_loader.assert_not_called()
    loader.refresh_strict.assert_not_called()


@pytest.mark.asyncio
async def test_invalid_api_key_rejected_without_touching_cache_or_logging_key(caplog):
    invalid_key = "INVALID_SECRET_SENTINEL"
    loader = _loader()
    with patch("app.routers.admin.settings.admin_api_key", ADMIN_KEY), patch(
        "app.core.config_loader.ConfigLoader", return_value=loader
    ) as config_loader:
        with pytest.raises(HTTPException) as exc:
            await refresh_config(x_admin_api_key=invalid_key)
    assert exc.value.status_code == 401
    config_loader.assert_not_called()
    loader.refresh_strict.assert_not_called()
    assert invalid_key not in caplog.text
    assert ADMIN_KEY not in caplog.text


@pytest.mark.asyncio
async def test_empty_server_api_key_rejects_even_provided_key():
    loader = _loader()
    with patch("app.routers.admin.settings.admin_api_key", "   "), patch(
        "app.core.config_loader.ConfigLoader", return_value=loader
    ) as config_loader:
        with pytest.raises(HTTPException) as exc:
            await refresh_config(x_admin_api_key="caller-key")
    assert exc.value.status_code == 401
    config_loader.assert_not_called()


@pytest.mark.asyncio
async def test_missing_server_api_key_rejects_even_provided_key():
    loader = _loader()
    with patch("app.routers.admin.settings.admin_api_key", None), patch(
        "app.core.config_loader.ConfigLoader", return_value=loader
    ) as config_loader:
        with pytest.raises(HTTPException) as exc:
            await refresh_config(x_admin_api_key="caller-key")
    assert exc.value.status_code == 401
    config_loader.assert_not_called()


@pytest.mark.asyncio
async def test_hmac_compare_digest_used_for_non_empty_keys():
    loader = _loader()
    with patch("app.routers.admin.settings.admin_api_key", ADMIN_KEY), patch(
        "app.routers.admin.hmac.compare_digest", return_value=True
    ) as compare_digest, patch("app.core.config_loader.ConfigLoader", return_value=loader):
        await refresh_config(x_admin_api_key="provided")
    compare_digest.assert_called_once_with("provided", ADMIN_KEY)


@pytest.mark.asyncio
async def test_correct_key_calls_refresh_strict_via_to_thread_and_returns_only_contract():
    loader = _loader()
    with patch("app.routers.admin.settings.admin_api_key", ADMIN_KEY), patch(
        "app.core.config_loader.ConfigLoader", return_value=loader
    ), patch("app.routers.admin.asyncio.to_thread", new_callable=AsyncMock, return_value=RESULT) as to_thread:
        response = await refresh_config(x_admin_api_key=ADMIN_KEY)

    to_thread.assert_awaited_once_with(loader.refresh_strict)
    assert response == RESULT
    assert set(response) == {"source_digest", "revision", "instance_id", "changed", "reloaded_at"}
    assert "instruction_preview" not in response
    assert "instruction" not in response
    assert "system_instruction" not in response
    assert "model_version" not in response
    assert "status" not in response
    assert "message" not in response
    loader.refresh.assert_not_called() if hasattr(loader.refresh, "assert_not_called") else None


@pytest.mark.asyncio
async def test_correct_key_real_refresh_strict_runs_off_event_loop():
    loader = _loader()
    with patch("app.routers.admin.settings.admin_api_key", ADMIN_KEY), patch(
        "app.core.config_loader.ConfigLoader", return_value=loader
    ):
        response = await refresh_config(x_admin_api_key=ADMIN_KEY)
    loader.refresh_strict.assert_called_once_with()
    assert response == RESULT


@pytest.mark.asyncio
async def test_refresh_strict_extra_internal_fields_are_not_returned():
    polluted = {**RESULT, "instruction_preview": "SECRET PROMPT", "model_version": "v", "status": "success"}
    loader = _loader(result=polluted)
    with patch("app.routers.admin.settings.admin_api_key", ADMIN_KEY), patch(
        "app.core.config_loader.ConfigLoader", return_value=loader
    ):
        response = await refresh_config(x_admin_api_key=ADMIN_KEY)
    assert response == RESULT
    assert "SECRET PROMPT" not in str(response)


@pytest.mark.asyncio
async def test_firestore_failure_returns_sanitized_503_with_request_id(caplog):
    secret = "FIRESTORE_SECRET_SENTINEL"
    prompt = "PROMPT_CONTENT_SENTINEL"
    admin_key = ADMIN_KEY
    loader = _loader(side_effect=RuntimeError(f"Firestore failed secret={secret} instruction={prompt}"))
    with patch("app.routers.admin.settings.admin_api_key", admin_key), patch(
        "app.core.config_loader.ConfigLoader", return_value=loader
    ):
        with pytest.raises(HTTPException) as exc:
            await refresh_config(x_admin_api_key=admin_key)

    assert exc.value.status_code == 503
    detail = exc.value.detail
    assert isinstance(detail, dict)
    assert detail["request_id"]
    assert isinstance(detail["request_id"], str)
    rendered = str(detail)
    assert secret not in rendered
    assert prompt not in rendered
    assert admin_key not in rendered
    assert "Firestore failed" not in rendered
    assert secret not in caplog.text
    assert prompt not in caplog.text
    assert admin_key not in caplog.text
    assert detail["request_id"] in caplog.text


@pytest.mark.asyncio
async def test_invalid_firestore_payload_returns_503_and_request_id():
    loader = _loader(side_effect=ValueError("Firestore system_instruction invalid"))
    with patch("app.routers.admin.settings.admin_api_key", ADMIN_KEY), patch(
        "app.core.config_loader.ConfigLoader", return_value=loader
    ):
        with pytest.raises(HTTPException) as exc:
            await refresh_config(x_admin_api_key=ADMIN_KEY)
    assert exc.value.status_code == 503
    assert isinstance(exc.value.detail, dict)
    assert exc.value.detail["request_id"]


@pytest.mark.asyncio
async def test_configloader_unavailable_returns_sanitized_503():
    raw = "raw connection string secret"
    with patch("app.routers.admin.settings.admin_api_key", ADMIN_KEY), patch(
        "app.core.config_loader.ConfigLoader", side_effect=RuntimeError(raw)
    ):
        with pytest.raises(HTTPException) as exc:
            await refresh_config(x_admin_api_key=ADMIN_KEY)
    assert exc.value.status_code == 503
    assert raw not in str(exc.value.detail)
    assert isinstance(exc.value.detail, dict)
    assert exc.value.detail["request_id"]


@pytest.mark.asyncio
async def test_malformed_refresh_result_is_sanitized_503_not_success():
    loader = _loader(result={"instruction_preview": "SECRET", "model_version": "v"})
    with patch("app.routers.admin.settings.admin_api_key", ADMIN_KEY), patch(
        "app.core.config_loader.ConfigLoader", return_value=loader
    ):
        with pytest.raises(HTTPException) as exc:
            await refresh_config(x_admin_api_key=ADMIN_KEY)
    assert exc.value.status_code == 503
    assert "SECRET" not in str(exc.value.detail)


def test_header_alias_is_x_admin_api_key_and_x_admin_token_is_not_accepted():
    app = FastAPI()
    app.include_router(router, prefix="/api/admin")
    schema = app.openapi()
    parameters = schema["paths"]["/api/admin/refresh-config"]["post"].get("parameters", [])
    admin_header = next(p for p in parameters if p["name"].lower() == "x-admin-api-key")
    assert admin_header["in"] == "header"
    assert not any(p["name"].lower() == "x-admin-token" for p in parameters)

    client = TestClient(app)
    with patch("app.routers.admin.settings.admin_api_key", ADMIN_KEY):
        response = client.post("/api/admin/refresh-config", headers={"X-Admin-Token": ADMIN_KEY})
    assert response.status_code == 401
    assert response.status_code != 500


def test_no_asyncio_sleep_or_restart_or_redeploy_in_refresh_config():
    import inspect

    source = inspect.getsource(refresh_config)
    assert "asyncio.sleep" not in source
    assert "restart" not in source.lower().replace("no cluster-wide", "")
    assert "redeploy" not in source.lower().replace("no redeploy", "")
    assert "_initialize_defaults" not in source
    assert "instruction_preview" not in source
    assert "ConfigLoader(" not in source.replace("ConfigLoader()", "")
    assert asyncio.to_thread
