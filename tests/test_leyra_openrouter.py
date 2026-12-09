import httpx
import pytest
from fastapi import HTTPException

from src.leyra_gateway import (
    Settings,
    _openrouter_auto_router_plugin,
    _with_openrouter_auto_router,
)


def settings(base_url="https://openrouter.ai/api/v1"):
    return Settings(
        upstream_base_url=base_url,
        upstream_api_key="server-openrouter-key",
        gateway_token="leyra-client-token",
        timeout_seconds=30,
    )


def test_auto_router_uses_correct_plugin_and_server_allowlist(monkeypatch):
    monkeypatch.delenv("LEYRA_OPENROUTER_ALLOWED_MODELS", raising=False)
    monkeypatch.setenv("LEYRA_OPENROUTER_COST_TIER", "medium")
    payload = _with_openrouter_auto_router(
        {"model": "openrouter/auto", "input": "Explain entanglement"},
        settings(),
    )
    assert payload["plugins"] == [{
        "id": "auto-router",
        "allowed_models": ["anthropic/*", "openai/gpt-5.1"],
        "cost_tier": "medium",
    }]


def test_auto_beta_uses_its_own_plugin_id():
    plugin = _openrouter_auto_router_plugin(settings(), "openrouter/auto-beta")
    assert plugin["id"] == "auto-beta-router"


def test_client_cannot_override_server_router_policy(monkeypatch):
    monkeypatch.setenv("LEYRA_OPENROUTER_ALLOWED_MODELS", "anthropic/*")
    payload = _with_openrouter_auto_router(
        {
            "model": "openrouter/auto",
            "input": "Hello",
            "plugins": [
                {"id": "auto-router", "allowed_models": ["*"], "cost_tier": "high"},
                {"id": "response-healing"},
            ],
        },
        settings(),
    )
    assert payload["plugins"] == [
        {"id": "response-healing"},
        {"id": "auto-router", "allowed_models": ["anthropic/*"], "cost_tier": "medium"},
    ]


def test_auto_router_requires_openrouter_endpoint():
    with pytest.raises(HTTPException) as error:
        _openrouter_auto_router_plugin(settings("https://api.example.com/v1"), "openrouter/auto")
    assert error.value.status_code == 400


def test_auto_router_rejects_invalid_cost_tier(monkeypatch):
    monkeypatch.setenv("LEYRA_OPENROUTER_COST_TIER", "unlimited")
    with pytest.raises(HTTPException) as error:
        _openrouter_auto_router_plugin(settings(), "openrouter/auto")
    assert error.value.status_code == 503


@pytest.mark.asyncio
async def test_responses_endpoint_forwards_auto_router_request(monkeypatch):
    from src.leyra_gateway import app

    monkeypatch.setenv("LEYRA_UPSTREAM_BASE_URL", "https://openrouter.ai/api/v1")
    monkeypatch.setenv("LEYRA_UPSTREAM_API_KEY", "server-openrouter-key")
    monkeypatch.setenv("LEYRA_GATEWAY_TOKEN", "leyra-client-token")
    monkeypatch.setenv("LEYRA_OPENROUTER_ALLOWED_MODELS", "anthropic/*,openai/gpt-5.1")
    real_async_client = httpx.AsyncClient
    captured = {}

    class FakeProviderClient:
        def __init__(self, *args, **kwargs):
            pass

        async def post(self, url, headers, json):
            captured["url"] = url
            captured["headers"] = headers
            captured["payload"] = json
            return httpx.Response(
                200,
                json={
                    "id": "resp_test",
                    "model": "anthropic/claude-test",
                    "output": [{"type": "message", "content": [{"type": "output_text", "text": "OK"}]}],
                },
            )

        async def aclose(self):
            return None

    monkeypatch.setattr(httpx, "AsyncClient", FakeProviderClient)
    transport = httpx.ASGITransport(app=app)
    async with real_async_client(transport=transport, base_url="http://test") as client:
        response = await client.post(
            "/leyra/v1/responses",
            headers={"Authorization": "Bearer leyra-client-token"},
            json={"model": "openrouter/auto", "input": "Hello"},
        )

    assert response.status_code == 200
    assert captured["url"] == "https://openrouter.ai/api/v1/responses"
    assert captured["headers"]["Authorization"] == "Bearer server-openrouter-key"
    assert captured["headers"]["X-OpenRouter-Metadata"] == "enabled"
    assert captured["payload"]["plugins"][0]["id"] == "auto-router"
    assert captured["payload"]["plugins"][0]["allowed_models"] == ["anthropic/*", "openai/gpt-5.1"]
    assert response.json()["model"] == "anthropic/claude-test"

def test_stdlib_gateway_uses_same_auto_router_policy(monkeypatch):
    from src.leyra_stdlib_server import apply_openrouter_router

    monkeypatch.setenv("LEYRA_OPENROUTER_ALLOWED_MODELS", "anthropic/*,openai/gpt-5.1")
    result = apply_openrouter_router(
        {"model": "openrouter/auto", "input": "Hello"},
        "https://openrouter.ai/api/v1",
    )
    assert result["plugins"][0]["id"] == "auto-router"
    assert result["plugins"][0]["allowed_models"] == ["anthropic/*", "openai/gpt-5.1"]


def test_stdlib_gateway_uses_auto_beta_plugin_id():
    from src.leyra_stdlib_server import apply_openrouter_router

    result = apply_openrouter_router(
        {"model": "openrouter/auto-beta", "input": "Hello"},
        "https://openrouter.ai/api/v1",
    )
    assert result["plugins"][0]["id"] == "auto-beta-router"


def test_free_router_is_forwarded_without_auto_router_plugin():
    payload = {"model": "openrouter/free", "input": "Hello"}
    assert _with_openrouter_auto_router(payload, settings()) == payload


def test_stdlib_free_router_is_forwarded_without_auto_router_plugin():
    from src.leyra_stdlib_server import apply_openrouter_router

    payload = {"model": "openrouter/free", "input": "Hello"}
    assert apply_openrouter_router(payload, "https://openrouter.ai/api/v1") == payload



@pytest.mark.asyncio
async def test_models_catalog_forwards_supported_filters(monkeypatch):
    from src.leyra_gateway import app

    monkeypatch.setenv("LEYRA_UPSTREAM_BASE_URL", "https://openrouter.ai/api/v1")
    monkeypatch.setenv("LEYRA_GATEWAY_TOKEN", "leyra-client-token")
    real_async_client = httpx.AsyncClient
    captured = {}

    class FakeProviderClient:
        def __init__(self, *args, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return None

        async def get(self, url, headers):
            captured["url"] = url
            return httpx.Response(200, json={"data": [{"id": "vendor/model"}]})

    monkeypatch.setattr(httpx, "AsyncClient", FakeProviderClient)
    transport = httpx.ASGITransport(app=app)
    async with real_async_client(transport=transport, base_url="http://test") as client:
        response = await client.get(
            "/leyra/v1/models?output_modalities=image&sort=newest&supported_parameters=tools",
            headers={"Authorization": "Bearer leyra-client-token"},
        )

    assert response.status_code == 200
    assert captured["url"] == (
        "https://openrouter.ai/api/v1/models?"
        "output_modalities=image&sort=newest&supported_parameters=tools"
    )


@pytest.mark.asyncio
async def test_single_model_lookup_is_proxied(monkeypatch):
    from src.leyra_gateway import app

    monkeypatch.setenv("LEYRA_UPSTREAM_BASE_URL", "https://openrouter.ai/api/v1")
    monkeypatch.setenv("LEYRA_GATEWAY_TOKEN", "leyra-client-token")
    real_async_client = httpx.AsyncClient
    captured = {}

    class FakeProviderClient:
        def __init__(self, *args, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return None

        async def get(self, url, headers):
            captured["url"] = url
            return httpx.Response(200, json={"data": {"id": "anthropic/claude-sonnet-4-5"}})

    monkeypatch.setattr(httpx, "AsyncClient", FakeProviderClient)
    transport = httpx.ASGITransport(app=app)
    async with real_async_client(transport=transport, base_url="http://test") as client:
        response = await client.get(
            "/leyra/v1/model/anthropic/claude-sonnet-4-5",
            headers={"Authorization": "Bearer leyra-client-token"},
        )

    assert response.status_code == 200
    assert captured["url"] == (
        "https://openrouter.ai/api/v1/model/anthropic/claude-sonnet-4-5"
    )


def test_model_catalog_query_rejects_unknown_parameters():
    from src.leyra_gateway import _validated_model_query

    with pytest.raises(HTTPException) as error:
        _validated_model_query("unexpected=value")
    assert error.value.status_code == 400
