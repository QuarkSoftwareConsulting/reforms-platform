"""Correo al cliente con los profesionales que compraron su solicitud (issues #82 y #83).

Dos disparadores, un solo correo por lead:

- #82: al pagarse la ultima plaza. Lo llaman los dos caminos que marcan una compra como
  pagada (`HandlePaymentEvent` y `StartLeadPurchase` con saldo), justo despues de
  `Lead.register_paid_purchase`, dentro de su transaccion y con la fila del lead
  bloqueada: el correo queda en la cola solo si el pago se confirma, y un fallo del
  proveedor no deshace el pago.
- #83: a las 24 h de publicarse, con los que haya. `SendClientLeadNotices` corre cada
  hora y encola el de los leads que ya cumplen 24 h, tienen alguna compra pagada y aun
  no tienen el aviso en la cola.

Reglas acordadas el 05-12 que no se deben deshacer:
- D7: un solo correo por lead. Los dos disparadores usan la misma clave unica
  (`lead_completed`, id del lead) en la cola: un webhook repetido, el job repetido o una
  compra posterior al aviso de las 24 h no encolan otro.
- D8: una compra reembolsada ocupa plaza (AGENTS.md 4.6), pero ese profesional no sale.
- D9: de cada profesional, razon social (nombre y apellidos si es persona fisica), tipo y
  movil. Nada mas: son los datos que el cliente necesita para reconocer quien le llama.
- Un lead anterior a #77 puede no tener email: no se encola nada y no es un error.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import timedelta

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

logger = logging.getLogger(__name__)

TEMPLATE = "lead_completed"
# Tipo en la cola de correos: junto con el id del lead es la identidad del aviso. Lo
# comparten los dos disparadores para que nunca salgan dos correos al mismo cliente.
OUTBOX_KIND = "lead_completed"
# El lead no guarda el idioma del cliente: el correo sale en espanol, como el resumen
# diario. La plantilla en ingles existe para cuando se guarde.
DEFAULT_LOCALE = "es"
# A partir de cuando se avisa con los profesionales que haya (#83).
NOTICE_DELAY = timedelta(hours=24)
# Hasta donde mira atras el job: cubre una caida del planificador de varios dias sin
# escribir, al desplegar, a clientes de solicitudes de hace meses.
CATCH_UP_WINDOW = timedelta(days=7)


@dataclass(slots=True)
class NotifyClientLeadCompleted:
    """Encola el aviso al cliente. No abre transaccion: escribe en la de quien lo llama."""

    purchases: PurchaseRepositoryPort
    professionals: ProfessionalRepositoryPort
    outbox: EmailOutbox
    templates: EmailTemplatePort

    async def execute(self, lead: Lead, paid: Purchase) -> bool:
        """Tras pagarse `paid`: avisa solo si era la ultima plaza. `True` si se encolo."""
        if lead.remaining_slots > 0:
            return False
        return await self.notify_current_buyers(lead, paid=paid)

    async def notify_current_buyers(self, lead: Lead, *, paid: Purchase | None = None) -> bool:
        """Encola el aviso con las compras pagadas que haya. `True` si se encolo.

        No encola nada si el lead no tiene email, si no hay ninguna compra pagada o si el
        aviso de este lead ya estaba en la cola.
        """
        recipient = lead.contact.email
        if recipient is None:
            logger.info("aviso_cliente_sin_email: lead=%s", lead.id)
            return False

        by_id = {p.id: p for p in await self.purchases.list_for_lead(lead.id)}
        if paid is not None:
            # La compra recien pagada se toma de quien llama: en esta misma transaccion
            # la lectura podria devolver aun su estado anterior.
            by_id[paid.id] = paid
        sold = sorted(
            (p for p in by_id.values() if p.status is PurchaseStatus.PAID),
            key=lambda p: (p.paid_at or p.created_at, str(p.id)),
        )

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
                "complete": lead.remaining_slots == 0,
                "professionals": items,
            },
        )
        return await self.outbox.enqueue(
            kind=OUTBOX_KIND,
            business_key=str(lead.id),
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
    notifier: NotifyClientLeadCompleted
    clock: ClockPort
    uow: UnitOfWork
    batch_size: int = 200

    async def execute(self) -> ClientNoticeReport:
        now = self.clock.now()
        lead_ids = await self.leads.list_awaiting_client_notice(
            published_from=now - CATCH_UP_WINDOW,
            published_until=now - NOTICE_DELAY,
            notice_kind=OUTBOX_KIND,
            limit=self.batch_size,
        )
        queued = skipped = failed = 0
        for lead_id in lead_ids:
            try:
                # Una transaccion por lead, con su fila bloqueada como en el pago: si el
                # webhook de la ultima plaza llega a la vez, uno espera al otro y solo
                # uno de los dos encola el aviso.
                async with self.uow:
                    lead = await self.leads.get_for_update(lead_id)
                    enqueued = lead is not None and await self.notifier.notify_current_buyers(lead)
            except Exception as exc:
                # Solo el tipo: el mensaje podria citar datos del cliente.
                logger.error("aviso_cliente_fallido: lead=%s error=%s", lead_id, type(exc).__name__)
                failed += 1
                continue
            if enqueued:
                queued += 1
            else:
                skipped += 1
        logger.info(
            "aviso_cliente_24h: encolados=%d omitidos=%d fallidos=%d", queued, skipped, failed
        )
        return ClientNoticeReport(queued=queued, skipped=skipped, failed=failed)
