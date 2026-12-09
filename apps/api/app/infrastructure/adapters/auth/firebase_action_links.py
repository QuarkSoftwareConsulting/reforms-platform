"""Codigos de los correos de cuenta con firebase-admin.

`generate_*_link` devuelve la URL de la pagina por defecto de Firebase; de ella solo
interesa el codigo (`oobCode`): la pagina a la que llega el usuario es la nuestra.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable
from urllib.parse import parse_qs, urlparse

import firebase_admin
from firebase_admin import auth as firebase_auth
from firebase_admin import exceptions as firebase_exceptions

from app.application.ports import AuthActionLink, AuthActionLinkPort
from app.domain.exceptions import EmailDeliveryUnavailableError

logger = logging.getLogger(__name__)

# Segun la llamada, "no hay cuenta" llega como una u otra (el emulador y Google lo confirman).
# No se captura la base `NotFoundError`: tambien cubre un proyecto mal configurado, y eso
# no puede pasar por "esa cuenta no existe".
_NO_ACCOUNT = (firebase_auth.UserNotFoundError, firebase_auth.EmailNotFoundError)


def _is_no_account_without_link(exc: firebase_auth.UnexpectedResponseError) -> bool:
    """Con "proteccion contra enumeracion de emails" Firebase no dice que no hay cuenta.

    Responde 200 sin `oobLink` y el SDK lo convierte en `UnexpectedResponseError`.
    Con la proteccion activa (el proyecto de desarrollo la tiene) una cuenta que existe
    si trae enlace, asi que un 200 sin enlace significa "no hay cuenta". Solo ese caso:
    un 4xx/5xx sigue siendo un fallo del proveedor.
    """
    response = getattr(exc, "http_response", None)
    return response is not None and getattr(response, "status_code", None) == 200


def parse_action_link(link: str) -> AuthActionLink:
    """Saca modo y codigo de la URL de Firebase. Separado para probarlo sin credenciales."""
    query = parse_qs(urlparse(link).query)
    mode = (query.get("mode") or [""])[0]
    code = (query.get("oobCode") or [""])[0]
    if not mode or not code:
        raise ValueError("La URL de Firebase no trae modo y codigo")
    return AuthActionLink(mode=mode, code=code)


class FirebaseAuthActionLinks(AuthActionLinkPort):
    def __init__(self, app: firebase_admin.App) -> None:
        self._app = app

    async def password_reset_link(self, email: str) -> AuthActionLink | None:
        try:
            return await self._generate(firebase_auth.generate_password_reset_link, email)
        except _NO_ACCOUNT:
            return None

    async def email_verification_link(self, email: str) -> AuthActionLink:
        try:
            return await self._generate(firebase_auth.generate_email_verification_link, email)
        except _NO_ACCOUNT as exc:
            raise EmailDeliveryUnavailableError() from exc

    async def _generate(self, generate: Callable[..., str], email: str) -> AuthActionLink:
        try:
            # Hace red y es sincrono: a un hilo para no bloquear el event loop.
            link = await asyncio.to_thread(generate, email, app=self._app)
            return parse_action_link(link)
        except _NO_ACCOUNT:
            raise
        except firebase_auth.UnexpectedResponseError as exc:
            if _is_no_account_without_link(exc):
                raise firebase_auth.UserNotFoundError("sin enlace", None, None) from exc
            logger.error("firebase_enlace_de_cuenta_fallido: %s", type(exc).__name__)
            raise EmailDeliveryUnavailableError() from exc
        except (firebase_exceptions.FirebaseError, ValueError) as exc:
            # Sin el email: es un dato personal (AGENTS.md 4.4).
            logger.error("firebase_enlace_de_cuenta_fallido: %s", type(exc).__name__)
            raise EmailDeliveryUnavailableError() from exc
