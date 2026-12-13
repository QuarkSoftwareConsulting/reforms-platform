"""Resumen diario de solicitudes nuevas para los profesionales (Etapa 1, fase 5).

Dos casos de uso que comparten una regla: quien se da de baja (desde "Mi perfil" o desde el
enlace del correo) no vuelve a salir en `SendDailyDigest`, porque la unica fuente de
destinatarios es `list_daily_digest_recipients`, que filtra por la preferencia.

Reglas que no se deben deshacer:
- El resumen solo muestra lo que el explorador ya muestra antes de pagar (titulo, oficio,
  ciudad, precio): nunca nombre, telefono ni email del cliente (AGENTS.md 4.4).
- Destinatarios (issue #81, D2): solo quien puede comprar. Aviso activado, alta aprobada,
  saldo > 0 y sin deuda; la recarga al dia no se exige (supuesto D2, por confirmar).
- Ventana fija (issue #81, D4): entran las solicitudes publicadas entre las 12:00 de
  ayer (incluida) y las 12:00 de hoy (excluida), hora de Madrid. Solo depende del dia
  del envio, no de la hora real de ejecucion ni de envios anteriores.
- Como maximo un resumen por profesional y dia: se encola en la cola de correos con la
  clave `profesional:dia`, que es unica. Repetir el envio, o lanzarlo dos veces a la
  vez, no duplica nada. La entrega (y sus reintentos) es cosa de `DeliverPendingEmails`,
  asi que aqui no se espera a ningun proveedor.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from urllib.parse import quote
from uuid import UUID
from zoneinfo import ZoneInfo

from app.application.ports import (
    CategoryRepositoryPort,
    ClockPort,
    EmailMessage,
    EmailTemplatePort,
    LeadRepositoryPort,
    LeadSearchFilters,
    LeadSearchRow,
    ProfessionalAccountRepositoryPort,
    ProfessionalRepositoryPort,
    UnitOfWork,
    UnsubscribeTokenPort,
    UserRepositoryPort,
)
from app.application.use_cases.email_outbox import EmailOutbox
from app.application.use_cases.list_leads import restricted_category_ids
from app.domain.exceptions import InvalidUnsubscribeTokenError
from app.domain.models import Category, Professional
from app.domain.value_objects import Email, Money

logger = logging.getLogger(__name__)

TEMPLATE = "daily_digest"
# Tipo en la cola de correos: junto con `profesional:dia` es la identidad del aviso.
OUTBOX_KIND = "daily_digest"
# El perfil no guarda el idioma del profesional: el resumen sale siempre en espanol. Las
# plantillas en ingles existen para cuando se guarde (y las exige el test de paridad).
DEFAULT_LOCALE = "es"
# Cuantas solicitudes se detallan en el correo; el resto se resume en "y N mas".
MAX_LEADS_IN_DIGEST = 10
# El envio es a las 12:00 de Madrid, tambien con el cambio de hora (issue #81, D4).
DIGEST_TIMEZONE = ZoneInfo("Europe/Madrid")
DIGEST_HOUR = time(12, 0)
# Rutas: la baja de un clic es un POST de la API; las paginas son de la web y deben coincidir
# con apps/web/src/i18n/routing.ts (unsubscribeDigest, projects y profile).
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


def digest_window(now: datetime) -> tuple[datetime, datetime, date]:
    """Ventana del ultimo envio ya vencido: `[inicio, fin)` y el dia del envio.

    El envio del dia D cubre de las 12:00 de D-1 (incluida) a las 12:00 de D (excluida),
    hora de Madrid. Si el job arranca tarde, sigue siendo el envio de D; si arranca antes
    de las 12:00, es el de D-1 (que ya estara encolado, y no se repite). Se construye con
    la fecha local y no restando 24 h, para que el cambio de hora no mueva los bordes.
    """
    local = now.astimezone(DIGEST_TIMEZONE)
    day = local.date()
    if local.time() < DIGEST_HOUR:
        day -= timedelta(days=1)
    end = datetime.combine(day, DIGEST_HOUR, tzinfo=DIGEST_TIMEZONE)
    start = datetime.combine(day - timedelta(days=1), DIGEST_HOUR, tzinfo=DIGEST_TIMEZONE)
    return start, end, day


def digest_business_key(professional_id: UUID, day: date) -> str:
    """Clave del aviso en la cola: un resumen por profesional y dia, sin datos personales."""
    return f"{professional_id}:{day.isoformat()}"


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
    """Contadores del envio: es lo unico que el job y el endpoint cron devuelven.

    `queued`: resumenes nuevos en la cola. `skipped`: profesionales sin nada que contar o
    cuyo resumen de ese dia ya estaba encolado. `failed`: profesionales con un error
    inesperado; el resto se procesa igual y repetir el envio los reintenta.
    """

    queued: int = 0
    skipped: int = 0
    failed: int = 0


@dataclass(slots=True)
class SendDailyDigest:
    professionals: ProfessionalRepositoryPort
    accounts: ProfessionalAccountRepositoryPort
    users: UserRepositoryPort
    leads: LeadRepositoryPort
    categories: CategoryRepositoryPort
    clock: ClockPort
    uow: UnitOfWork
    outbox: EmailOutbox
    templates: EmailTemplatePort
    tokens: UnsubscribeTokenPort
    web_url: str
    api_url: str

    async def execute(self) -> DigestReport:
        now = self.clock.now()
        start, end, day = digest_window(now)
        if day != now.astimezone(DIGEST_TIMEZONE).date():
            # Antes de las 12:00 de Madrid toca el envio de ayer, que ya estara encolado: el
            # de hoy no sale. Suele ser un cron programado en UTC o con el reloj adelantado.
            logger.warning(
                "resumen_diario_fuera_de_hora: dia=%s; el envio de hoy es a las 12:00 de Madrid",
                day.isoformat(),
            )
        queued = skipped = failed = 0
        for professional in await self.professionals.list_daily_digest_recipients():
            try:
                # Una transaccion por profesional: si algo falla, se deshace solo lo suyo
                # y la sesion queda limpia para el siguiente.
                async with self.uow:
                    enqueued = await self._enqueue_for(professional, start=start, end=end, day=day)
            except Exception as exc:
                # Solo el tipo: el mensaje podria citar datos del profesional.
                logger.error(
                    "resumen_diario_fallido: professional=%s error=%s",
                    professional.id,
                    type(exc).__name__,
                )
                failed += 1
                continue
            if enqueued:
                queued += 1
            else:
                skipped += 1
        logger.info(
            "resumen_diario: dia=%s encolados=%d omitidos=%d fallidos=%d",
            day.isoformat(),
            queued,
            skipped,
            failed,
        )
        return DigestReport(queued=queued, skipped=skipped, failed=failed)

    async def _enqueue_for(
        self, professional: Professional, *, start: datetime, end: datetime, day: date
    ) -> bool:
        """`True` si se encolo; `False` si no puede comprar, no habia nada que contar o ya
        estaba encolado."""
        if not await self._can_buy(professional):
            return False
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
            created_from=start,
            created_before=end,
            open_only=True,
            # Lo que ya compro no es "nuevo" para el ni cuenta en el asunto (D4).
            exclude_purchased_by=professional.id,
            limit=MAX_LEADS_IN_DIGEST,
        )
        total = await self.leads.count(filters)
        if total == 0:
            return False
        rows = await self.leads.search(filters, requester_professional_id=professional.id)

        message = self._compose(professional, user.email, rows, active, total)
        # Justo antes de encolar se vuelve a leer: quien se dio de baja (o fue rechazado)
        # mientras se recorria la lista ya no recibe este resumen.
        current = await self.professionals.get(professional.id)
        if current is None or not current.daily_digest_enabled or not current.is_approved:
            return False
        # La clave unica de la cola es el cerrojo: si otra ejecucion ya lo encolo (antes o
        # a la vez), esta no anade nada.
        return await self.outbox.enqueue(
            kind=OUTBOX_KIND,
            business_key=digest_business_key(professional.id, day),
            message=message,
        )

    async def _can_buy(self, professional: Professional) -> bool:
        # Se comprueba al llegar a cada uno, no al empezar: quien se queda sin saldo
        # mientras se recorre la lista ya no recibe la invitacion a comprar.
        if not professional.is_approved:
            return False
        account = await self.accounts.get(professional.id)
        return account is not None and account.has_spendable_balance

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
        items: list[dict[str, object]] = []
        for row in rows:
            # Solo la vista publica: lo mismo que el explorador ensena antes de pagar.
            view = row.lead.public_view()
            category = categories.get(view.category_id)
            if category is None:
                continue
            services = category.services_named(view.service_ids)
            items.append(
                {
                    "title": view.title,
                    "category": category.name(DEFAULT_LOCALE),
                    "services": ", ".join(s.name(DEFAULT_LOCALE) for s in services),
                    "place": f"{view.city} {view.postal_code}" if view.postal_code else view.city,
                    # Codigos estables: la plantilla de cada idioma pone la etiqueta.
                    "property_type": view.property_type.value if view.property_type else "",
                    "schedule": view.schedule.value if view.schedule else "",
                    "remaining_slots": view.remaining_slots,
                    "max_purchases": view.max_purchases,
                    # El precio de venta ya incluye el IVA; la plantilla lo indica.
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
