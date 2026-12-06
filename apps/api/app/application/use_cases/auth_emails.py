"""Correos de cuenta con nuestra plantilla: restablecer contrasena y verificar email.

Firebase genera el codigo de un solo uso; el correo lo enviamos nosotros y el enlace
apunta a una pagina de la web (`ACTION_PATH`), que lo canjea con el SDK del navegador.

Dos reglas que no se deben deshacer:
- Restablecer es publico, asi que responde igual exista o no la cuenta: si no, sirve para
  averiguar quien tiene cuenta. Por eso un fallo de envio tampoco se propaga.
- El codigo es una credencial: ni al log ni a la base de datos, y el limite de envios se
  cuenta antes de pedirlo (un intento cuenta aunque el envio falle).
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import timedelta
from urllib.parse import quote, urlencode

from app.application.parsing import parse_email
from app.application.ports import (
    AuthActionLink,
    AuthActionLinkPort,
    ClockPort,
    EmailMessage,
    EmailPort,
    EmailTemplatePort,
    RateLimiterPort,
    UnitOfWork,
)
from app.domain.exceptions import EmailDeliveryUnavailableError, TooManyAuthEmailsError

logger = logging.getLogger(__name__)

# Ruta de la web que canjea el codigo (apps/web: routes.accountAction).
ACTION_PATH = "/cuenta/accion"
SUPPORTED_LOCALES = ("es", "en")
DEFAULT_LOCALE = "es"
RESET_WINDOW = timedelta(hours=1)
VERIFY_PER_USER_HOURLY = 3


def normalize_locale(raw: str) -> str:
    language = raw.split("-")[0].lower()
    return language if language in SUPPORTED_LOCALES else DEFAULT_LOCALE


def action_url(web_url: str, locale: str, link: AuthActionLink) -> str:
    query = urlencode({"mode": link.mode, "oobCode": link.code}, quote_via=quote)
    return f"{web_url.rstrip('/')}/{locale}{ACTION_PATH}?{query}"


@dataclass(frozen=True, slots=True)
class AuthEmailLimits:
    """Lo necesario para contar los envios; junto, para no cablearlo a medias."""

    limiter: RateLimiterPort
    clock: ClockPort
    uow: UnitOfWork

    async def check(self, key: str, *, limit: int) -> None:
        # Transaccion propia: el contador se confirma aunque el envio falle despues.
        async with self.uow:
            allowed = await self.limiter.allow(
                key, limit=limit, window=RESET_WINDOW, now=self.clock.now()
            )
        if not allowed:
            raise TooManyAuthEmailsError()


@dataclass(slots=True)
class RequestPasswordReset:
    links: AuthActionLinkPort
    sender: EmailPort | None
    templates: EmailTemplatePort
    limits: AuthEmailLimits
    web_url: str
    per_origin_hourly: int

    async def execute(self, email: str, *, locale: str, origin: str) -> None:
        address = parse_email(email)
        await self.limits.check(f"auth-email:reset:{origin}", limit=self.per_origin_hourly)
        if self.sender is None:
            logger.warning("restablecer_contrasena_sin_correo_configurado")
            return
        try:
            link = await self.links.password_reset_link(address.value)
            if link is None:
                return
            language = normalize_locale(locale)
            rendered = self.templates.render(
                "password_reset",
                language,
                {"link": action_url(self.web_url, language, link)},
            )
            await self.sender.send(
                EmailMessage(
                    to=address, subject=rendered.subject, text=rendered.text, html=rendered.html
                )
            )
        except EmailDeliveryUnavailableError:
            # Nunca se propaga: respondera igual que si la cuenta no existiera.
            logger.error("restablecer_contrasena_envio_fallido: para=%s", address.masked)


@dataclass(slots=True)
class SendEmailVerification:
    links: AuthActionLinkPort
    sender: EmailPort | None
    templates: EmailTemplatePort
    limits: AuthEmailLimits
    web_url: str

    async def execute(
        self,
        *,
        email: str,
        email_verified: bool,
        name: str | None,
        provider_uid: str,
        locale: str,
    ) -> None:
        """Quien llama esta autenticado: el correo va a SU direccion, no a una del cuerpo."""
        if email_verified:
            return
        address = parse_email(email)
        await self.limits.check(f"auth-email:verify:{provider_uid}", limit=VERIFY_PER_USER_HOURLY)
        if self.sender is None:
            logger.warning("verificar_email_sin_correo_configurado")
            return
        link = await self.links.email_verification_link(address.value)
        language = normalize_locale(locale)
        rendered = self.templates.render(
            "email_verification",
            language,
            {"link": action_url(self.web_url, language, link), "name": name},
        )
        await self.sender.send(
            EmailMessage(
                to=address, subject=rendered.subject, text=rendered.text, html=rendered.html
            )
        )
