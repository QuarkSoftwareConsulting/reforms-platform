"""`POST /mcp`: la puerta del token de acceso, la ruta y el gestor de sesiones.

No toca la BD: el token se resuelve con un autenticador falso. El camino real (token
emitido por el panel, contra Postgres) esta en `tests/api/test_access_tokens_api.py`.
"""

from __future__ import annotations

import httpx
import httpx2
import pytest
from fastapi import FastAPI
from mcp import Client
from mcp.client.streamable_http import streamable_http_client

from app.domain.models import User, UserRole
from app.infrastructure.mcp import mount_mcp
from tests.factories import make_user

TOKEN = "rh_pat_" + "t" * 43
# Con puerto: la proteccion contra DNS rebinding del SDK solo admite `localhost:*`.
BASE_URL = "http://localhost:8010"


async def fake_authenticate(secret: str) -> User | None:
    return make_user(role=UserRole.ADMIN) if secret == TOKEN else None


async def flag(value: bool) -> bool:
    return value


def mcp_app(*, enabled: bool = True) -> FastAPI:
    # Sin el lifespan completo (crearia el engine y Firebase): cada test arranca solo el
    # gestor del MCP, dentro de su propia tarea (anyio no deja cerrarlo desde otra).
    app = FastAPI()
    app.state.mcp_sessions = mount_mcp(
        app, authenticate=fake_authenticate, is_enabled=lambda: flag(enabled)
    )
    return app


async def post_initialize(app: FastAPI, headers: dict[str, str | bytes]) -> httpx.Response:
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url=BASE_URL) as c:
        return await c.post(
            "/mcp",
            headers={"Accept": "application/json, text/event-stream", **headers},
            json={
                "jsonrpc": "2.0",
                "id": 1,
                "method": "initialize",
                "params": {
                    "protocolVersion": "2025-06-18",
                    "capabilities": {},
                    "clientInfo": {"name": "test", "version": "0"},
                },
            },
        )


@pytest.mark.parametrize(
    "headers",
    [
        pytest.param({}, id="sin-cabecera"),
        pytest.param({"Authorization": f"Bearer {TOKEN[:-1]}x"}, id="token-incorrecto"),
        pytest.param({"Authorization": f"Basic {TOKEN}"}, id="otro-esquema"),
        pytest.param({"Authorization": "Bearer ñandú".encode()}, id="no-ascii"),
        pytest.param({"Authorization": "Bearer "}, id="vacio"),
    ],
)
async def test_rejects_requests_without_the_token(headers: dict[str, str | bytes]) -> None:
    app = mcp_app()
    async with app.state.mcp_sessions.run():
        response = await post_initialize(app, headers)

    assert response.status_code == 401
    assert response.headers["WWW-Authenticate"].startswith("Bearer")


async def test_a_real_mcp_client_lists_the_tools_with_the_token() -> None:
    app = mcp_app()
    http_client = httpx2.AsyncClient(
        transport=httpx2.ASGITransport(app=app),
        headers={"Authorization": f"Bearer {TOKEN}"},
    )
    async with (
        app.state.mcp_sessions.run(),
        http_client,
        Client(streamable_http_client(f"{BASE_URL}/mcp", http_client=http_client)) as client,
    ):
        tools = (await client.list_tools()).tools

    assert "count_pending_professionals" in {tool.name for tool in tools}


async def test_with_the_flag_off_the_route_does_not_exist_even_with_a_token() -> None:
    app = mcp_app(enabled=False)
    async with app.state.mcp_sessions.run():
        response = await post_initialize(app, {"Authorization": f"Bearer {TOKEN}"})

    assert response.status_code == 404
