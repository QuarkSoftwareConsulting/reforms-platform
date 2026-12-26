"""Avisos al cliente: resumen de las primeras 24 h y aviso por cada compra posterior."""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import datetime
from uuid import UUID

from app.application.ports import (
    ClockPort,
    EmailMessage,
    EmailTemplatePort,
    LeadRepositoryPort,
    ProfessionalRepositoryPort,
    PurchaseRepositoryPort,
    UnitOfWork,
)
from app.application.use_cases.email_outbox import EmailOutbox
from app.domain.models import Lead, Purchase, PurchaseStatus
from app.domain.models.lead import CLIENT_NOTICE_DELAY

logger = logging.getLogger(__name__)

TEMPLATE = "lead_completed"
# Conserva la clave del resumen para los leads que ya tienen un aviso.
OUTBOX_KIND = "lead_completed"
INDIVIDUAL_OUTBOX_KIND = "lead_purchase"
# El lead no guarda el idioma del cliente.
DEFAULT_LOCALE = "es"


@dataclass(slots=True)
class NotifyClientOfPurchase:
    """Encola avisos dentro de la transaccion del pago o del job."""

    purchases: PurchaseRepositoryPort
    professionals: ProfessionalRepositoryPort
    outbox: EmailOutbox
    templates: EmailTemplatePort

    async def execute(self, lead: Lead, paid: Purchase) -> bool:
        """Encola el aviso de una compra confirmada a partir del corte de las 24 h."""
        cutoff = lead.client_notice_cutoff
        if (
            cutoff is None
            or paid.status is not PurchaseStatus.PAID
            or paid.paid_at is None
            or paid.paid_at < cutoff
        ):
            return False
        return await self._enqueue(lead, [paid], individual=True)

    async def summarize_first_day(self, lead: Lead) -> bool:
        cutoff = lead.client_notice_cutoff
        if cutoff is None or lead.contact.email is None:
            return False
        sold = await self.purchases.list_paid_for_lead_before(lead.id, paid_before=cutoff)
        return await self._enqueue(lead, sold, individual=False)

    async def _enqueue(self, lead: Lead, sold: list[Purchase], *, individual: bool) -> bool:
        recipient = lead.contact.email
        if recipient is None:
            return False

        items: list[dict[str, str]] = []
        for purchase in sold:
            professional = await self.professionals.get(purchase.professional_id)
            if professional is None:
                logger.error("aviso_cliente_sin_profesional: purchase=%s", purchase.id)
                continue
            items.append(
                {
                    "name": professional.legal_name or professional.business_name,
                    # Codigo estable: la plantilla de cada idioma pone la etiqueta.
                    "type": (
                        professional.professional_type.value
                        if professional.professional_type
                        else ""
                    ),
                    "phone": professional.phone.value,
                }
            )
        if not items:
            return False

        rendered = self.templates.render(
            TEMPLATE,
            DEFAULT_LOCALE,
            {
                "client_first_name": lead.contact.first_name,
                "lead_title": lead.title,
                "individual": individual,
                "professionals": items,
            },
        )
        return await self.outbox.enqueue(
            kind=INDIVIDUAL_OUTBOX_KIND if individual else OUTBOX_KIND,
            business_key=str(sold[0].id if individual else lead.id),
            message=EmailMessage(
                to=recipient, subject=rendered.subject, text=rendered.text, html=rendered.html
            ),
        )


@dataclass(frozen=True, slots=True)
class ClientNoticeReport:
    """Contadores del job: es lo unico que el job y el endpoint cron devuelven.

    `queued`: avisos nuevos en la cola. `skipped`: leads que al bloquearlos ya no
    cumplian (el aviso se encolo a la vez, o desaparecio la compra pagada). `failed`:
    leads con un error inesperado; el resto se procesa igual y la siguiente hora se
    reintentan.
    """

    queued: int = 0
    skipped: int = 0
    failed: int = 0


@dataclass(slots=True)
class SendClientLeadNotices:
    """Job horario (#83): avisa a los clientes cuyas solicitudes cumplen 24 h.

    Corre cada hora, asi que el aviso sale como mucho una hora tarde. Es seguro
    repetirlo o lanzarlo dos veces a la vez: la clave unica de la cola es el cerrojo.
    """

    leads: LeadRepositoryPort
    notifier: NotifyClientOfPurchase
    clock: ClockPort
    uow: UnitOfWork
    batch_size: int = 200

    async def execute(self) -> ClientNoticeReport:
        published_until = self.clock.now() - CLIENT_NOTICE_DELAY
        after: tuple[datetime, UUID] | None = None
        queued = skipped = failed = 0
        while candidates := await self.leads.list_awaiting_client_notice(
            published_until=published_until,
            notice_kind=OUTBOX_KIND,
            limit=self.batch_size,
            after=after,
        ):
            for _, lead_id in candidates:
                try:
                    async with self.uow:
                        lead = await self.leads.get_for_update(lead_id)
                        enqueued = lead is not None and await self.notifier.summarize_first_day(
                            lead
                        )
                except Exception as exc:
                    logger.error(
                        "aviso_cliente_fallido: lead=%s error=%s", lead_id, type(exc).__name__
                    )
                    failed += 1
                    continue
                if enqueued:
                    queued += 1
                else:
                    skipped += 1
            # Un fallo se reintenta en la siguiente ejecucion sin bloquear el resto del lote.
            after = candidates[-1]
        logger.info(
            "aviso_cliente_24h: encolados=%d omitidos=%d fallidos=%d", queued, skipped, failed
        )
        return ClientNoticeReport(queued=queued, skipped=skipped, failed=failed)
