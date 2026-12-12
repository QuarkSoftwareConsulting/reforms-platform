"""Adaptador MCP: expone consultas de administracion a clientes de chat (Claude, ChatGPT...)."""

from __future__ import annotations

from fastapi import FastAPI
from mcp.server.streamable_http_manager import StreamableHTTPSessionManager
from starlette.routing import Route

from app.infrastructure.mcp.auth import StaticBearerToken
from app.infrastructure.mcp.server import build_mcp_server, container_queries

MCP_PATH = "/mcp"

__all__ = ["MCP_PATH", "mount_mcp"]


def mount_mcp(app: FastAPI, *, token: str) -> StreamableHTTPSessionManager:
    """Registra `POST /mcp` en la app y devuelve el gestor que el lifespan debe arrancar.

    La ruta se anade a la app en vez de montar la sub-app de Starlette: un `Mount` en
    `/mcp` responde 307 a `/mcp/` y no todos los clientes siguen esa redireccion.
    """
    server = build_mcp_server(container_queries(app))
    sub_app = server.streamable_http_app(
        streamable_http_path=MCP_PATH,
        # Sin estado y con respuestas JSON: cada llamada es una peticion independiente,
        # asi que funciona igual con varias instancias detras de un balanceador.
        stateless_http=True,
        json_response=True,
    )
    endpoint = next(
        route.endpoint
        for route in sub_app.routes
        if isinstance(route, Route) and route.path == MCP_PATH
    )
    app.router.routes.append(Route(MCP_PATH, endpoint=StaticBearerToken(endpoint, token)))
    return server.session_manager
