"""Autenticacion del servidor MCP con tokens personales de acceso.

Cada peticion trae `Authorization: Bearer rh_pat_...`, un token que un admin emitio
desde el panel. Se resuelve a su usuario (rol comprobado en la BD en cada peticion) y
ese usuario queda disponible para las herramientas mediante `current_admin()`: lo que
haga el chat queda a su nombre.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from contextvars import ContextVar

import structlog
from starlette.datastructures import Headers
from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Receive, Scope, Send

from app.domain.models import User

logger = structlog.get_logger(__name__)

Authenticate = Callable[[str], Awaitable[User | None]]
IsEnabled = Callable[[], Awaitable[bool]]

# Las herramientas corren en tareas creadas dentro de esta peticion: heredan el contexto.
_current_admin: ContextVar[User | None] = ContextVar("mcp_current_admin", default=None)


def current_admin() -> User | None:
    return _current_admin.get()


class AccessTokenAuth:
    """Envoltorio ASGI: la flag encendida y un token personal de acceso valido."""

    def __init__(self, app: ASGIApp, authenticate: Authenticate, is_enabled: IsEnabled) -> None:
        self._app = app
        self._authenticate = authenticate
        self._is_enabled = is_enabled

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self._app(scope, receive, send)
            return
        if not await self._is_enabled():
            # Con la flag apagada la ruta no existe, ni siquiera para quien tiene token.
            await JSONResponse({"detail": "Not Found"}, status_code=404)(scope, receive, send)
            return
        scheme, _, credentials = Headers(scope=scope).get("authorization", "").partition(" ")
        user = None
        if scheme.lower() == "bearer" and credentials.strip():
            user = await self._authenticate(credentials.strip())
        if user is None:
            # Sin el valor recibido: un token mal pegado es casi el real.
            logger.warning("mcp_token_rechazado", reason="missing" if not scheme else "invalid")
            response = JSONResponse(
                {"error": "invalid_token", "error_description": "Authentication required"},
                status_code=401,
                headers={"WWW-Authenticate": 'Bearer error="invalid_token"'},
            )
            await response(scope, receive, send)
            return
        reset = _current_admin.set(user)
        try:
            await self._app(scope, receive, send)
        finally:
            _current_admin.reset(reset)
