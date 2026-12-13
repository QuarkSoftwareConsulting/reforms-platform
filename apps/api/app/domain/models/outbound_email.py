"""Correo en cola (outbox): lo que hay que enviar y como va su entrega.

Un correo se guarda en Postgres antes de mandarlo, dentro de la misma transaccion que
el hecho que lo provoca, y un job lo entrega despues. Asi un fallo del proveedor no
deshace una publicacion ni un pago, y la clave `(kind, business_key)` impide que el
mismo aviso se encole (y salga) dos veces.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
from enum import StrEnum
from uuid import UUID

from app.domain.value_objects import Email

MAX_DELIVERY_ATTEMPTS = 5
"""Intentos de entrega antes de dar el correo por fallido."""

RETRY_BASE_DELAY = timedelta(minutes=5)
"""Espera tras el primer fallo; se dobla en cada intento (5, 10, 20, 40 min)."""

MAX_KIND_LENGTH = 60
MAX_BUSINESS_KEY_LENGTH = 255
MAX_ERROR_LENGTH = 120


class OutboundEmailStatus(StrEnum):
    PENDING = "pending"
    SENT = "sent"
    FAILED = "failed"


@dataclass(slots=True)
class OutboundEmail:
    id: UUID
    kind: str
    """Tipo de aviso (`daily_digest`, ...): junto con `business_key`, la identidad."""

    business_key: str
    """Que hecho concreto lo provoca (el lead, el dia...). Nunca un dato personal."""

    recipient: Email
    subject: str
    text_body: str
    html_body: str | None
    created_at: datetime
    status: OutboundEmailStatus = OutboundEmailStatus.PENDING
    attempts: int = 0
    next_attempt_at: datetime | None = None
    """Cuando puede intentarse; `None` en un correo ya cerrado (enviado o fallido)."""

    sent_at: datetime | None = None
    last_error: str | None = None
    """Tipo del ultimo error, sin el mensaje: el mensaje del proveedor puede citar datos."""

    @classmethod
    def new(
        cls,
        *,
        id: UUID,
        kind: str,
        business_key: str,
        recipient: Email,
        subject: str,
        text_body: str,
        html_body: str | None,
        now: datetime,
    ) -> OutboundEmail:
        if not kind.strip() or len(kind) > MAX_KIND_LENGTH:
            raise ValueError("El tipo de correo es obligatorio y corto")
        if not business_key.strip() or len(business_key) > MAX_BUSINESS_KEY_LENGTH:
            raise ValueError("La clave de negocio del correo es obligatoria y corta")
        if not text_body.strip():
            raise ValueError("El correo necesita cuerpo en texto plano")
        return cls(
            id=id,
            kind=kind,
            business_key=business_key,
            recipient=recipient,
            subject=subject,
            text_body=text_body,
            html_body=html_body,
            created_at=now,
            next_attempt_at=now,
        )

    def is_due(self, now: datetime) -> bool:
        return (
            self.status is OutboundEmailStatus.PENDING
            and self.next_attempt_at is not None
            and self.next_attempt_at <= now
        )

    def mark_sent(self, now: datetime) -> None:
        self._assert_pending()
        self.attempts += 1
        self.status = OutboundEmailStatus.SENT
        self.sent_at = now
        self.next_attempt_at = None

    def record_failure(self, now: datetime, *, reason: str) -> None:
        """Cuenta un intento fallido y programa el siguiente, o lo da por fallido."""
        self._assert_pending()
        self.attempts += 1
        self.last_error = reason[:MAX_ERROR_LENGTH]
        if self.attempts >= MAX_DELIVERY_ATTEMPTS:
            self.status = OutboundEmailStatus.FAILED
            self.next_attempt_at = None
            return
        self.next_attempt_at = now + RETRY_BASE_DELAY * 2 ** (self.attempts - 1)

    def mark_rejected(self, now: datetime, *, reason: str) -> None:
        """Rechazo definitivo del proveedor (direccion invalida...): fallido sin reintento."""
        self._assert_pending()
        self.attempts += 1
        self.last_error = reason[:MAX_ERROR_LENGTH]
        self.status = OutboundEmailStatus.FAILED
        self.next_attempt_at = None

    def _assert_pending(self) -> None:
        # Solo un bug llega aqui: el job reclama unicamente correos pendientes.
        if self.status is not OutboundEmailStatus.PENDING:
            raise ValueError(f"El correo {self.id} ya esta cerrado ({self.status})")
