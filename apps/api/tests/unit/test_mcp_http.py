"""`POST /mcp` en la app real: token estatico, ruta y gestor de sesiones.

No toca la BD: las herramientas se prueban con fakes en `test_mcp_server.py`; aqui
solo importa que la puerta este cerrada sin token y abierta con el bueno.
"""

from __future__ import annotations

import httpx
import httpx2
import pytest
from fastapi import FastAPI
from mcp import Client
from mcp.client.streamable_http import streamable_http_client

from app.config import Settings
from app.main import create_app

TOKEN = "t" * 40
# Con puerto: la proteccion contra DNS rebinding del SDK solo admite `localhost:*`.
BASE_URL = "http://localhost:8010"


def mcp_app() -> FastAPI:
    # Sin el lifespan completo (crearia el engine y Firebase): cada test arranca solo el
    # gestor del MCP, dentro de su propia tarea (anyio no deja cerrarlo desde otra).
    return create_app(Settings(environment="test", mcp_static_token=TOKEN))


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
        # compare_digest con str no ASCII lanzaria TypeError: seria un 500, no un 401.
        pytest.param({"Authorization": "Bearer ñandú".encode()}, id="no-ascii"),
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


async def test_without_a_token_configured_the_route_does_not_exist() -> None:
    app = create_app(Settings(environment="test"))

    assert app.state.mcp_sessions is None
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url=BASE_URL) as c:
        response = await c.post("/mcp", json={})
    assert response.status_code == 404
