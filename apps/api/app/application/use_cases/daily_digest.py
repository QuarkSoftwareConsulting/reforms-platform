"""Resumen diario de solicitudes nuevas para los profesionales (Etapa 1, fase 5).

Dos casos de uso que comparten una regla: quien se da de baja (desde "Mi perfil" o desde el
enlace del correo) no vuelve a salir en `SendDailyDigest`, porque la unica fuente de
destinatarios es `list_daily_digest_recipients`, que filtra por la preferencia.

Reglas que no se deben deshacer:
- El resumen solo muestra lo que el explorador ya muestra antes de pagar (titulo, oficio,
  ciudad, precio): nunca nombre, telefono ni email del cliente (AGENTS.md 4.4).
- Un fallo de correo con un profesional no frena a los demas ni avanza su ultimo envio:
  manana lo recibira con lo que se le quedo atras.
- El envio se hace fuera de cualquier transaccion: un proveedor lento no retiene
  conexiones de la base de datos.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import datetime, timedelta
from urllib.parse import quote
from uuid import UUID

from app.application.ports import (
    CategoryRepositoryPort,
    ClockPort,
    EmailMessage,
    EmailPort,
    EmailTemplatePort,
    LeadRepositoryPort,
    LeadSearchFilters,
    LeadSearchRow,
    ProfessionalRepositoryPort,
    UnitOfWork,
    UnsubscribeTokenPort,
    UserRepositoryPort,
)
from app.application.use_cases.list_leads import restricted_category_ids
from app.domain.exceptions import EmailDeliveryUnavailableError, InvalidUnsubscribeTokenError
from app.domain.models import Category, Professional
from app.domain.value_objects import Email, Money

logger = logging.getLogger(__name__)

TEMPLATE = "daily_digest"
DEFAULT_LOCALE = "es"
# Cuantas solicitudes se detallan en el correo; el resto se resume en "y N mas".
MAX_LEADS_IN_DIGEST = 10
# Sin envio previo, el primer resumen cubre el ultimo dia.
FIRST_WINDOW = timedelta(hours=24)
# Tras dias sin enviar (caida del proveedor, job parado) se recupera como mucho esto.
MAX_CATCH_UP = timedelta(hours=48)
# Rutas: la baja de un clic es un POST de la API; la pagina de confirmacion, de la web
# (apps/web: routes.unsubscribeDigest).
API_UNSUBSCRIBE_PATH = "/api/v1/notifications/daily-digest/unsubscribe"
WEB_UNSUBSCRIBE_PATH = "/baja-resumen"
WEB_LEADS_PATH = "/proyectos"
WEB_PROFILE_PATH = "/perfil"
# El codigo fuente es ASCII puro (AGENTS.md 6): el simbolo se construye, no se escribe.
EURO_SIGN = chr(0x20AC)


def unsubscribe_page_url(web_url: str, locale: str, token: str) -> str:
    return f"{web_url.rstrip('/')}/{locale}{WEB_UNSUBSCRIBE_PATH}?token={quote(token, safe='')}"


def unsubscribe_api_url(api_url: str, token: str) -> str:
    return f"{api_url.rstrip('/')}{API_UNSUBSCRIBE_PATH}?token={quote(token, safe='')}"


def format_price(price: Money) -> str:
    """Importe con coma decimal y simbolo: en el correo no hay `Intl`, se formatea a mano."""
    amount = f"{price.amount_cents / 100:.2f}".replace(".", ",")
    symbol = EURO_SIGN if price.currency == "EUR" else price.currency
    return f"{amount} {symbol}"


def digest_window_start(professional: Professional, now: datetime) -> datetime:
    """Desde cuando se cuentan las solicitudes nuevas (excluido).

    El resumen siguiente empieza donde acabo el ultimo enviado, asi que ni se pierde ni se
    repite nada aunque el job corra a destiempo o dos veces el mismo dia.
    """
    last = professional.daily_digest_last_sent_at
    if last is None:
        return now - FIRST_WINDOW
    return max(last, now - MAX_CATCH_UP)


@dataclass(slots=True)
class UnsubscribeFromDailyDigest:
    """Baja del resumen desde el enlace del correo: sin sesion, con token firmado.

    Idempotente: abrir el enlace dos veces (o desde dos correos) deja el mismo resultado.
    Un token invalido, o de un profesional que ya no existe, responde igual y no toca nada.
    """

    tokens: UnsubscribeTokenPort
    professionals: ProfessionalRepositoryPort
    uow: UnitOfWork

    async def execute(self, token: str) -> None:
        professional_id = self.tokens.verify(token)
        async with self.uow:
            # Bloqueado: `update` reescribe el perfil entero (estado del alta incluido).
            professional = await self.professionals.get_for_update(professional_id)
            if professional is None:
                raise InvalidUnsubscribeTokenError()
            if not professional.daily_digest_enabled:
                return
            professional.daily_digest_enabled = False
            await self.professionals.update(professional)


@dataclass(frozen=True, slots=True)
class DigestReport:
    """Contadores del envio: es lo unico que el job y el endpoint cron devuelven."""

    sent: int = 0
    skipped: int = 0
    failed: int = 0


@dataclass(slots=True)
class SendDailyDigest:
    professionals: ProfessionalRepositoryPort
    users: UserRepositoryPort
    leads: LeadRepositoryPort
    categories: CategoryRepositoryPort
    clock: ClockPort
    uow: UnitOfWork
    sender: EmailPort | None
    templates: EmailTemplatePort
    tokens: UnsubscribeTokenPort
    web_url: str
    api_url: str

    async def execute(self) -> DigestReport:
        if self.sender is None:
            logger.warning("resumen_diario_sin_correo_configurado")
            return DigestReport()
        now = self.clock.now()
        sent = skipped = failed = 0
        for professional in await self.professionals.list_daily_digest_recipients():
            try:
                delivered = await self._send_to(professional, now)
            except EmailDeliveryUnavailableError:
                # Sin el id en claro del email; con el id basta para investigar.
                logger.warning("resumen_diario_no_entregado: professional=%s", professional.id)
                failed += 1
                continue
            if delivered:
                sent += 1
            else:
                skipped += 1
        logger.info("resumen_diario: enviados=%d omitidos=%d fallidos=%d", sent, skipped, failed)
        return DigestReport(sent=sent, skipped=skipped, failed=failed)

    async def _send_to(self, professional: Professional, now: datetime) -> bool:
        """`True` si se envio; `False` si no habia nada que contar."""
        assert self.sender is not None
        user = await self.users.get(professional.user_id)
        if user is None:
            return False
        categories = {c.id: c for c in await self.categories.get_many(professional.category_ids)}
        active = {cid: c for cid, c in categories.items() if c.active}
        if not active:
            return False

        filters = LeadSearchFilters(
            category_ids=set(active),
            center=professional.base_coordinates,
            radius_km=professional.service_radius_km,
            service_ids=frozenset(professional.service_ids),
            restricted_category_ids=restricted_category_ids(professional, active.values()),
            created_after=digest_window_start(professional, now),
            created_until=now,
            open_only=True,
            limit=MAX_LEADS_IN_DIGEST,
        )
        total = await self.leads.count(filters)
        if total == 0:
            return False
        rows = await self.leads.search(filters, requester_professional_id=professional.id)

        message = self._compose(professional, user.email, rows, active, total)
        await self.sender.send(message)

        # Despues de enviar y en transaccion propia: si el envio falla, no se avanza.
        async with self.uow:
            current = await self.professionals.get_for_update(professional.id)
            if current is not None:
                current.daily_digest_last_sent_at = now
                await self.professionals.update(current)
        return True

    def _compose(
        self,
        professional: Professional,
        to: Email,
        rows: list[LeadSearchRow],
        categories: dict[UUID, Category],
        total: int,
    ) -> EmailMessage:
        token = self.tokens.issue(professional.id)
        base = f"{self.web_url.rstrip('/')}/{DEFAULT_LOCALE}"
        items: list[dict[str, str]] = []
        for row in rows:
            view = row.lead.public_view()
            category = categories.get(view.category_id)
            if category is None:
                continue
            items.append(
                {
                    "title": view.title,
                    "category": category.name(DEFAULT_LOCALE),
                    "place": f"{view.city} {view.postal_code}" if view.postal_code else view.city,
                    "price": format_price(
                        row.lead.sale_price(suggested=category.suggested_lead_price)
                    ),
                    "url": f"{base}{WEB_LEADS_PATH}/{view.id}",
                }
            )
        rendered = self.templates.render(
            TEMPLATE,
            DEFAULT_LOCALE,
            {
                "leads": items,
                "total": total,
                "extra": max(total - len(items), 0),
                "list_url": f"{base}{WEB_LEADS_PATH}",
                "profile_url": f"{base}{WEB_PROFILE_PATH}",
                "unsubscribe_url": unsubscribe_page_url(self.web_url, DEFAULT_LOCALE, token),
            },
        )
        return EmailMessage(
            to=to,
            subject=rendered.subject,
            text=rendered.text,
            html=rendered.html,
            headers={
                # Baja en un clic (RFC 8058): el cliente de correo hace un POST a esta URL.
                "List-Unsubscribe": f"<{unsubscribe_api_url(self.api_url, token)}>",
                "List-Unsubscribe-Post": "List-Unsubscribe=One-Click",
            },
        )
