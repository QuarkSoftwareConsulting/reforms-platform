"""Token estatico para el prototipo del servidor MCP.

Un secreto compartido no identifica a ninguna persona: quien lo tenga ve los datos de
administracion. Por eso `Settings` solo lo admite en development y test. Para staging o
produccion hace falta OAuth con el usuario real (y su rol en la BD), no este token.
"""

from __future__ import annotations

import hmac

import structlog
from starlette.datastructures import Headers
from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Receive, Scope, Send

logger = structlog.get_logger(__name__)


class StaticBearerToken:
    """Envoltorio ASGI que exige `Authorization: Bearer <token>`."""

    def __init__(self, app: ASGIApp, token: str) -> None:
        self._app = app
        self._token = token.encode("utf-8")

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self._app(scope, receive, send)
            return
        scheme, _, credentials = Headers(scope=scope).get("authorization", "").partition(" ")
        # Comparacion en tiempo constante y sobre bytes, como el X-Cron-Token.
        if scheme.lower() != "bearer" or not hmac.compare_digest(
            credentials.strip().encode("utf-8"), self._token
        ):
            # Sin el valor recibido: un token mal pegado es casi el real.
            logger.warning("mcp_token_rechazado", reason="missing" if not scheme else "mismatch")
            response = JSONResponse(
                {"error": "invalid_token", "error_description": "Authentication required"},
                status_code=401,
                headers={"WWW-Authenticate": 'Bearer error="invalid_token"'},
            )
            await response(scope, receive, send)
            return
        await self._app(scope, receive, send)
