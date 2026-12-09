"""Entidad Purchase: la compra de un contacto por parte de un profesional."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from uuid import UUID

from app.domain.exceptions import CurrencyMismatchError, PurchaseNotPayableError
from app.domain.models.enums import PurchaseStatus
from app.domain.value_objects import Money


@dataclass(slots=True)
class Purchase:
    """Compra de un lead.

    Nace en `RESERVED` para bloquear una de las plazas del lead mientras el
    profesional completa el pago en Stripe. Si el checkout caduca la reserva se
    libera; si el webhook confirma el pago pasa a `PAID` y desbloquea el contacto.

    `price` es siempre el importe total del contacto. Si parte (o todo) se cubrio
    con saldo de la recarga, `credit_applied` lo registra y la pasarela solo cobra
    `amount_due`. Una compra cubierta entera con saldo pasa a `PAID` sin checkout.
    """

    id: UUID
    lead_id: UUID
    professional_id: UUID
    price: Money
    status: PurchaseStatus
    created_at: datetime
    reserved_until: datetime | None = None
    stripe_checkout_session_id: str | None = None
    stripe_payment_intent_id: str | None = None
    paid_at: datetime | None = None
    credit_applied: Money | None = None

    def __post_init__(self) -> None:
        # `mark_paid` siempre fecha el pago y reembolsar no lo borra. Sin fecha, la venta
        # sumaria en los ingresos del Resumen sin caer en ningun dia de la grafica (#45).
        # La BD lo impone tambien (`ck_lead_purchases_paid_has_paid_at`).
        if self.status.requires_paid_at and self.paid_at is None:
            raise PurchaseNotPayableError(
                f"Una compra en estado {self.status.value} debe tener fecha de pago"
            )
        if self.credit_applied is None:
            return
        if self.credit_applied.currency != self.price.currency:
            raise CurrencyMismatchError("El saldo aplicado debe estar en la divisa del precio")
        if self.credit_applied.amount_cents > self.price.amount_cents:
            raise PurchaseNotPayableError("El saldo aplicado no puede superar el precio")

    # ----------------------------- Consultas -----------------------------

    @property
    def credit_cents(self) -> int:
        return self.credit_applied.amount_cents if self.credit_applied is not None else 0

    @property
    def amount_due(self) -> Money:
        """Lo que queda por cobrar en la pasarela tras aplicar el saldo."""
        return Money(self.price.amount_cents - self.credit_cents, self.price.currency)

    @property
    def is_covered_by_credit(self) -> bool:
        return self.amount_due.amount_cents == 0

    def is_reservation_expired(self, now: datetime) -> bool:
        if self.status is not PurchaseStatus.RESERVED:
            return False
        return self.reserved_until is not None and self.reserved_until <= now

    @property
    def unlocks_contact(self) -> bool:
        return self.status.unlocks_contact

    def occupies_slot_at(self, now: datetime) -> bool:
        """Una reserva caducada ya no ocupa plaza aunque siga en estado RESERVED."""
        if self.is_reservation_expired(now):
            return False
        return self.status.occupies_slot

    def shows_in_history_at(self, now: datetime) -> bool:
        """Si la compra aparece en "Mis contactos".

        Las mismas compras que ocupan plaza: la pagada, el pago en curso (reserva
        vigente) y la reembolsada, que se muestra sin contacto como constancia de
        que el dato se cedio (4.6). Las reservas caducadas y los pagos fallidos no
        dan ningun contacto y repetian el lead junto a la compra pagada.

        `uq_lead_purchases_active` solo admite una de estas por lead y
        profesional, asi que el historial no repite leads.
        """
        return self.occupies_slot_at(now)

    # ----------------------------- Transiciones --------------------------

    def attach_checkout_session(self, session_id: str) -> None:
        if self.status is not PurchaseStatus.RESERVED:
            raise PurchaseNotPayableError(
                "Solo una reserva puede asociarse a una sesion de checkout"
            )
        self.stripe_checkout_session_id = session_id

    def mark_paid(self, *, now: datetime, payment_intent_id: str | None = None) -> None:
        """Confirma el pago. Idempotente: repetir sobre una compra pagada no hace nada.

        El webhook de Stripe puede entregar el mismo evento varias veces, asi que
        esta transicion debe tolerar reintentos sin duplicar efectos.
        """
        if self.status is PurchaseStatus.PAID:
            return
        if self.status is not PurchaseStatus.RESERVED:
            raise PurchaseNotPayableError(
                f"No se puede pagar una compra en estado {self.status.value}"
            )
        self.status = PurchaseStatus.PAID
        self.paid_at = now
        self.reserved_until = None
        if payment_intent_id:
            self.stripe_payment_intent_id = payment_intent_id

    def mark_expired(self) -> None:
        """Libera la plaza de una reserva que nunca se pago."""
        if self.status is not PurchaseStatus.RESERVED:
            return
        self.status = PurchaseStatus.EXPIRED
        self.reserved_until = None

    def mark_failed(self) -> None:
        if self.status is PurchaseStatus.PAID:
            raise PurchaseNotPayableError("Una compra pagada no puede marcarse como fallida")
        self.status = PurchaseStatus.FAILED
        self.reserved_until = None

    def record_refunded_late_payment(self, payment_intent_id: str) -> None:
        """Deja constancia de un cobro que llego tarde y se reembolso entero.

        La compra sigue cerrada (`EXPIRED`/`FAILED`) y no ocupa plaza: el contacto
        no se cedio, asi que no es el reembolso de 4.6. Guardar el PaymentIntent es
        lo que permite encontrar ese cobro si el profesional reclama.
        """
        if self.status not in {PurchaseStatus.EXPIRED, PurchaseStatus.FAILED}:
            raise PurchaseNotPayableError(
                f"Solo una compra cerrada sin pagar admite este reembolso ({self.status.value})"
            )
        self.stripe_payment_intent_id = payment_intent_id

    def mark_refunded(self) -> None:
        """Idempotente: la pasarela emite un evento por cada reembolso del mismo cobro."""
        if self.status is PurchaseStatus.REFUNDED:
            return
        if self.status is not PurchaseStatus.PAID:
            raise PurchaseNotPayableError("Solo se puede reembolsar una compra pagada")
        self.status = PurchaseStatus.REFUNDED
