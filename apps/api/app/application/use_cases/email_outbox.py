"""Cola de correos (outbox): encolar un aviso y entregarlo despues desde un job.

Quien notifica (resumen diario, aviso al cliente...) llama a `EmailOutbox.enqueue`
dentro de su propia transaccion: el correo queda guardado solo si el hecho que lo
provoca se confirma, y un fallo del proveedor no puede deshacer ese hecho.
`DeliverPendingEmails` lo entrega mas tarde, desde `app/jobs/send_notifications`.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass

from app.application.ports import (
    ClockPort,
    EmailMessage,
    EmailPort,
    IdGeneratorPort,
    OutboundEmailRepositoryPort,
    UnitOfWork,
)
from app.domain.exceptions import EmailDeliveryUnavailableError, EmailRejectedError
from app.domain.models import OutboundEmail, OutboundEmailStatus

logger = logging.getLogger(__name__)


@dataclass(slots=True)
class EmailOutbox:
    """Encola correos. No abre transaccion: escribe en la de quien lo llama."""

    emails: OutboundEmailRepositoryPort
    clock: ClockPort
    ids: IdGeneratorPort

    async def enqueue(self, *, kind: str, business_key: str, message: EmailMessage) -> bool:
        """Devuelve False si ese aviso ya estaba en la cola (no se duplica)."""
        email = OutboundEmail.new(
            id=self.ids.new_id(),
            kind=kind,
            business_key=business_key,
            recipient=message.to,
            subject=message.subject,
            text_body=message.text,
            html_body=message.html,
            now=self.clock.now(),
        )
        created = await self.emails.enqueue(email)
        if not created:
            logger.info("correo_ya_encolado: kind=%s", kind)
        return created


@dataclass(frozen=True, slots=True)
class DeliveryReport:
    sent: int = 0
    retrying: int = 0
    failed: int = 0

    @property
    def processed(self) -> int:
        return self.sent + self.retrying + self.failed


@dataclass(slots=True)
class DeliverPendingEmails:
    """Entrega los correos pendientes cuyo intento ya toca.

    Cada correo va en su propia transaccion: se bloquea (`SKIP LOCKED`), se envia y se
    marca antes de soltar el bloqueo. Dos ejecuciones simultaneas del job nunca cogen
    el mismo correo, y si el proceso muere a mitad solo queda en duda el correo que se
    estaba enviando (como mucho saldria dos veces ese, no el lote entero).
    """

    emails: OutboundEmailRepositoryPort
    sender: EmailPort | None
    clock: ClockPort
    uow: UnitOfWork

    async def execute(self, *, batch_size: int = 50) -> DeliveryReport:
        if self.sender is None:
            # Con EMAIL_BACKEND=disabled la cola espera: lo encolado sale al activarlo.
            logger.warning("correo_desactivado: la cola de envios no se procesa")
            return DeliveryReport()

        sent = retrying = failed = 0
        for _ in range(batch_size):
            async with self.uow:
                email = await self.emails.claim_next_due(now=self.clock.now())
                if email is None:
                    break
                await self._deliver(self.sender, email)
                await self.emails.update(email)
            if email.status is OutboundEmailStatus.SENT:
                sent += 1
            elif email.status is OutboundEmailStatus.FAILED:
                failed += 1
            else:
                retrying += 1
        return DeliveryReport(sent=sent, retrying=retrying, failed=failed)

    async def _deliver(self, sender: EmailPort, email: OutboundEmail) -> None:
        message = EmailMessage(
            to=email.recipient,
            subject=email.subject,
            text=email.text_body,
            html=email.html_body,
        )
        try:
            await sender.send(message)
        except EmailRejectedError:
            # Reintentar un mensaje que el proveedor rechaza por sus datos no lo arregla.
            email.mark_rejected(self.clock.now(), reason="EMAIL_REJECTED")
        except EmailDeliveryUnavailableError:
            email.record_failure(self.clock.now(), reason="EMAIL_DELIVERY_UNAVAILABLE")
        except Exception as exc:
            # Un error inesperado del adaptador tambien cuenta como intento: si
            # escapara, el rollback dejaria el correo igual y el job lo reintentaria
            # sin fin. Solo el tipo: el mensaje puede llevar la direccion.
            email.record_failure(self.clock.now(), reason=type(exc).__name__)
        else:
            email.mark_sent(self.clock.now())
            logger.info(
                "correo_enviado: id=%s kind=%s intento=%d", email.id, email.kind, email.attempts
            )
            return
        if email.status is OutboundEmailStatus.FAILED:
            logger.error(
                "correo_fallido: id=%s kind=%s intentos=%d error=%s",
                email.id,
                email.kind,
                email.attempts,
                email.last_error,
            )
        else:
            logger.warning(
                "correo_reintento: id=%s kind=%s intento=%d error=%s proximo=%s",
                email.id,
                email.kind,
                email.attempts,
                email.last_error,
                email.next_attempt_at.isoformat() if email.next_attempt_at else None,
            )
