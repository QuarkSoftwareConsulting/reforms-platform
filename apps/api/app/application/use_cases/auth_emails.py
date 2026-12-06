"""Correos de cuenta con nuestra plantilla: restablecer contrasena y verificar email.

Firebase genera el codigo de un solo uso; el correo lo enviamos nosotros y el enlace
apunta a una pagina de la web (`ACTION_PATH`), que lo canjea con el SDK del navegador.

Dos reglas que no se deben deshacer:
- Restablecer es publico, asi que responde igual exista o no la cuenta, y tambien en el
  mismo tiempo: si no, sirve para averiguar quien tiene cuenta. Por eso la peticion solo
  valida y cuenta limites (`RequestPasswordReset`) y todo lo que depende de la cuenta
  (pedir el codigo, renderizar, enviar) va aparte (`DeliverPasswordReset`), en segundo
  plano. Un fallo de esa parte nunca llega al usuario.
- El codigo es una credencial: ni al log ni a la base de datos, y el limite de envios se
  cuenta antes de pedirlo (un intento cuenta aunque el envio falle).
"""

from __future__ import annotations

import hashlib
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
from app.domain.exceptions import TooManyAuthEmailsError
from app.domain.value_objects import Email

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

    async def allow(self, key: str, *, limit: int) -> bool:
        # Transaccion propia: el contador se confirma aunque el envio falle despues.
        async with self.uow:
            return await self.limiter.allow(
                key, limit=limit, window=RESET_WINDOW, now=self.clock.now()
            )

    async def check(self, key: str, *, limit: int) -> None:
        if not await self.allow(key, limit=limit):
            raise TooManyAuthEmailsError()


def recipient_key(address: Email) -> str:
    """Clave del contador por destinatario.

    Va con hash para que la direccion no quede escrita en `rate_limit_counters` (dato
    personal, AGENTS.md 4.4). No es secreto: solo evita guardar el email en claro.
    """
    return f"auth-email:reset-to:{hashlib.sha256(address.value.encode()).hexdigest()}"


@dataclass(frozen=True, slots=True)
class PasswordResetRequest:
    """Peticion ya aceptada: lo que el segundo paso necesita para entregar el correo."""

    email: Email
    locale: str


@dataclass(slots=True)
class RequestPasswordReset:
    """Primer paso, dentro de la peticion: valida, limita y NO toca a Firebase ni a SendGrid.

    Tarda lo mismo exista o no la cuenta, y devuelve `None` (sin error) cuando no hay nada
    que entregar para que la respuesta sea la misma en todos los casos.
    """

    limiter: AuthEmailLimits
    sender: EmailPort | None
    per_origin_hourly: int
    per_recipient_hourly: int

    async def execute(self, email: str, *, locale: str, origin: str) -> PasswordResetRequest | None:
        address = parse_email(email)
        await self.limiter.check(f"auth-email:reset:{origin}", limit=self.per_origin_hourly)
        # Contra quien rota IPs para inundar un buzon concreto. Al pasarse NO se responde
        # 429: se calla, igual que si la cuenta no existiera.
        if not await self.limiter.allow(recipient_key(address), limit=self.per_recipient_hourly):
            logger.warning("restablecer_contrasena_destinatario_limitado")
            return None
        if self.sender is None:
            logger.warning("restablecer_contrasena_sin_correo_configurado")
            return None
        return PasswordResetRequest(email=address, locale=normalize_locale(locale))


@dataclass(slots=True)
class DeliverPasswordReset:
    """Segundo paso, en segundo plano: pide el codigo, renderiza y envia.

    No usa la base de datos: la sesion de la peticion ya esta cerrada cuando corre. Nunca
    lanza: no hay a quien contestar, y un error aqui solo debe quedar en el log.
    """

    links: AuthActionLinkPort
    sender: EmailPort | None
    templates: EmailTemplatePort
    web_url: str

    async def execute(self, request: PasswordResetRequest) -> None:
        if self.sender is None:
            return
        try:
            link = await self.links.password_reset_link(request.email.value)
            if link is None:
                return
            rendered = self.templates.render(
                "password_reset",
                request.locale,
                {"link": action_url(self.web_url, request.locale, link)},
            )
            await self.sender.send(
                EmailMessage(
                    to=request.email,
                    subject=rendered.subject,
                    text=rendered.text,
                    html=rendered.html,
                )
            )
        except Exception as exc:
            # Sin `exc_info`: un traceback podria arrastrar el enlace o el email. Un fallo
            # de plantilla o de proveedor se ve en el log, no en la respuesta.
            logger.error(
                "restablecer_contrasena_envio_fallido: para=%s error=%s",
                request.email.masked,
                type(exc).__name__,
            )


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
