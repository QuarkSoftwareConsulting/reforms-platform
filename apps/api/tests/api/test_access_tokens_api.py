"""Tokens de acceso de punta a punta: el panel los emite y el servidor MCP los acepta.

Contra Postgres real: el hash, la revocacion y el rol leido de la BD en cada peticion.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

import httpx2
import pytest
from httpx import AsyncClient
from mcp import Client
from mcp.client.streamable_http import streamable_http_client
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine, async_sessionmaker

from app.config import Settings
from app.domain.models import AI_ASSISTANTS_FLAG, Category
from app.infrastructure.adapters.clock import Uuid4Generator
from app.infrastructure.api.dependencies import Infrastructure
from app.main import create_app
from tests.api.test_lead_lifecycle import create_profile
from tests.fakes import FakeClock, FakePaymentGateway, FakeStorage, FakeTokenVerifier

pytestmark = pytest.mark.integration

# Con puerto: la proteccion contra DNS rebinding del SDK solo admite `localhost:*`.
MCP_URL = "http://localhost:8010/mcp"


class McpHarness:
    """La app con el MCP, sobre la misma BD y fakes que el fixture `api`.

    Una app por conexion: el gestor de sesiones del SDK solo arranca una vez por instancia.
    """

    def __init__(self, settings: Settings, infrastructure: Infrastructure) -> None:
        self._settings = settings
        self._infrastructure = infrastructure

    def _new_app(self) -> Any:
        app = create_app(self._settings)
        app.state.infrastructure = self._infrastructure
        return app

    @asynccontextmanager
    async def client(self, secret: str) -> AsyncIterator[Client]:
        app = self._new_app()
        http_client = httpx2.AsyncClient(
            transport=httpx2.ASGITransport(app=app),
            headers={"Authorization": f"Bearer {secret}"},
        )
        async with (
            app.state.mcp_sessions.run(),
            http_client,
            Client(streamable_http_client(MCP_URL, http_client=http_client)) as client,
        ):
            yield client

    async def status(self, secret: str) -> int:
        app = self._new_app()
        async with (
            app.state.mcp_sessions.run(),
            httpx2.AsyncClient(transport=httpx2.ASGITransport(app=app)) as raw,
        ):
            response = await raw.post(
                MCP_URL,
                headers={
                    "Authorization": f"Bearer {secret}",
                    "Accept": "application/json, text/event-stream",
                },
                json={"jsonrpc": "2.0", "id": 1, "method": "ping"},
            )
            return response.status_code


@pytest.fixture
def mcp(
    api: AsyncClient,  # prepara la BD (TRUNCATE y semilla) antes que nada
    api_engine: AsyncEngine,
    api_settings: Settings,
    fake_gateway: FakePaymentGateway,
    fake_clock: FakeClock,
    fake_tokens: FakeTokenVerifier,
) -> McpHarness:
    infrastructure = Infrastructure(
        settings=api_settings,
        engine=api_engine,
        session_factory=async_sessionmaker(api_engine, expire_on_commit=False, autoflush=False),
        payments=fake_gateway,
        storage=FakeStorage(),
        token_verifier=fake_tokens,
        clock=fake_clock,
        ids=Uuid4Generator(),
    )
    return McpHarness(api_settings, infrastructure)


async def set_assistants_flag(engine: AsyncEngine, *, enabled: bool) -> None:
    # Los tests corren con ENVIRONMENT=test, que lee las flags de `dev`.
    async with engine.begin() as conn:
        await conn.execute(
            text(
                "INSERT INTO feature_flags (name, version, environment, enabled) "
                "VALUES (:name, '0.1.0', 'dev', :enabled) "
                "ON CONFLICT (name, environment) DO UPDATE SET enabled = EXCLUDED.enabled"
            ),
            {"name": AI_ASSISTANTS_FLAG, "enabled": enabled},
        )


@pytest.fixture(autouse=True)
async def assistants_on(api: AsyncClient, api_engine: AsyncEngine) -> None:
    """Encendida por defecto en estos tests; el que prueba la flag la apaga."""
    await set_assistants_flag(api_engine, enabled=True)


async def create_token(api: AsyncClient, auth: dict[str, str]) -> dict[str, Any]:
    response = await api.post(
        "/admin/access-tokens", json={"name": "Claude", "expires_in_days": 30}, headers=auth
    )
    assert response.status_code == 201, response.text
    return dict(response.json())


async def test_admin_lists_and_revokes_only_their_own_tokens(
    api: AsyncClient, admin_auth: dict[str, str], pro_auth: dict[str, str]
) -> None:
    created = await create_token(api, admin_auth)
    assert created["secret"].startswith(created["token"]["prefix"])

    listed = await api.get("/admin/access-tokens", headers=admin_auth)
    assert listed.status_code == 200
    assert [item["id"] for item in listed.json()["items"]] == [created["token"]["id"]]
    assert created["secret"] not in listed.text

    # Un profesional no tiene panel de admin: ni crea ni lista tokens.
    assert (await api.get("/admin/access-tokens", headers=pro_auth)).status_code == 403

    revoked = await api.delete(f"/admin/access-tokens/{created['token']['id']}", headers=admin_auth)
    assert revoked.status_code == 204
    again = await api.delete(f"/admin/access-tokens/{created['token']['id']}", headers=admin_auth)
    assert again.status_code == 204
    item = (await api.get("/admin/access-tokens", headers=admin_auth)).json()["items"][0]
    assert item["revoked_at"] is not None


async def test_invalid_payload_and_unknown_token_use_their_codes(
    api: AsyncClient, admin_auth: dict[str, str]
) -> None:
    too_long = await api.post(
        "/admin/access-tokens", json={"name": "x", "expires_in_days": 366}, headers=admin_auth
    )
    assert too_long.status_code == 422

    missing = await api.delete(
        "/admin/access-tokens/00000000-0000-0000-0000-000000000000", headers=admin_auth
    )
    assert missing.status_code == 404
    assert missing.json()["code"] == "ACCESS_TOKEN_NOT_FOUND"


async def test_the_token_opens_the_mcp_server_until_it_is_revoked(
    api: AsyncClient, admin_auth: dict[str, str], mcp: McpHarness
) -> None:
    created = await create_token(api, admin_auth)

    async with mcp.client(created["secret"]) as client:
        counts = await client.call_tool("count_users")
    assert counts.structured_content == {"total": 1, "professionals": 0, "admins": 1}

    tokens = (await api.get("/admin/access-tokens", headers=admin_auth)).json()["items"]
    assert tokens[0]["last_used_at"] is not None

    await api.delete(f"/admin/access-tokens/{created['token']['id']}", headers=admin_auth)
    assert await mcp.status(created["secret"]) == 401
    assert await mcp.status("rh_pat_inventado") == 401


async def test_approving_from_the_chat_is_signed_by_the_tokens_admin(
    api: AsyncClient,
    api_engine: AsyncEngine,
    admin_auth: dict[str, str],
    pro_auth: dict[str, str],
    carpentry_category: Category,
    mcp: McpHarness,
) -> None:
    admin_id = (await api.get("/me", headers=admin_auth)).json()["user_id"]
    profile = await create_profile(api, carpentry_category, pro_auth, approved=False)
    async with api_engine.begin() as conn:
        await conn.execute(
            text(
                "UPDATE professionals SET verification_status = 'pending', submitted_at = now() "
                "WHERE id = :id"
            ),
            {"id": profile["id"]},
        )
    created = await create_token(api, admin_auth)

    async with mcp.client(created["secret"]) as client:
        result = await client.call_tool("approve_professional", {"professional_id": profile["id"]})

    assert not result.is_error, result.content
    async with api_engine.connect() as conn:
        actor = (
            await conn.execute(
                text(
                    "SELECT actor_user_id FROM professional_verification_events "
                    "WHERE professional_id = :id AND to_status = 'approved'"
                ),
                {"id": profile["id"]},
            )
        ).scalar_one()
    assert str(actor) == admin_id


async def test_with_the_flag_off_nothing_is_issued_and_the_mcp_route_is_gone(
    api: AsyncClient, api_engine: AsyncEngine, admin_auth: dict[str, str], mcp: McpHarness
) -> None:
    created = await create_token(api, admin_auth)
    await set_assistants_flag(api_engine, enabled=False)

    refused = await api.post(
        "/admin/access-tokens", json={"name": "x", "expires_in_days": 30}, headers=admin_auth
    )
    assert refused.status_code == 404
    assert refused.json()["code"] == "FEATURE_DISABLED"
    assert await mcp.status(created["secret"]) == 404

    # Lo emitido antes se puede seguir retirando con la flag apagada.
    revoked = await api.delete(f"/admin/access-tokens/{created['token']['id']}", headers=admin_auth)
    assert revoked.status_code == 204
