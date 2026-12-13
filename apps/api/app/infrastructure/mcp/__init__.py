"""Adaptador MCP: expone el panel de administracion a clientes de chat (Claude, ChatGPT...)."""

from __future__ import annotations

from fastapi import FastAPI
from mcp.server.streamable_http_manager import StreamableHTTPSessionManager
from starlette.routing import Route

from app.domain.models import AI_ASSISTANTS_FLAG, User
from app.infrastructure.api.dependencies import Infrastructure, RequestContainer
from app.infrastructure.mcp.auth import AccessTokenAuth, Authenticate, IsEnabled, current_admin
from app.infrastructure.mcp.server import build_mcp_server, container_queries

MCP_PATH = "/mcp"

__all__ = ["MCP_PATH", "mount_mcp"]


def mount_mcp(
    app: FastAPI,
    *,
    authenticate: Authenticate | None = None,
    is_enabled: IsEnabled | None = None,
) -> StreamableHTTPSessionManager:
    """Registra `POST /mcp` en la app y devuelve el gestor que el lifespan debe arrancar.

    La ruta se anade a la app en vez de montar la sub-app de Starlette: un `Mount` en
    `/mcp` responde 307 a `/mcp/` y no todos los clientes siguen esa redireccion.
    Siempre montada: la enciende la flag `admin.ai-assistants`, que se lee en cada peticion.
    `authenticate` e `is_enabled` solo se pasan en tests sin BD.
    """
    server = build_mcp_server(container_queries(app), current_admin=current_admin)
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

    async def authenticate_in_db(secret: str) -> User | None:
        # Sesion propia y corta: se cierra antes de ejecutar la herramienta.
        infra: Infrastructure = app.state.infrastructure
        async with infra.session_factory() as session:
            container = RequestContainer.build(infra, session)
            return await container.authenticate_access_token.execute(secret)

    async def is_enabled_in_db() -> bool:
        infra: Infrastructure = app.state.infrastructure
        async with infra.session_factory() as session:
            container = RequestContainer.build(infra, session)
            return await container.is_feature_enabled.execute(AI_ASSISTANTS_FLAG)

    gate = AccessTokenAuth(
        endpoint, authenticate or authenticate_in_db, is_enabled or is_enabled_in_db
    )
    app.router.routes.append(Route(MCP_PATH, endpoint=gate))
    return server.session_manager
