"""Caso de uso: procesar un evento de la pasarela de pago (webhook).

Dos garantias imprescindibles:

* **Idempotencia**: Stripe reenvia eventos. El registro `stripe_events` actua como
  cerrojo: si el `event_id` ya existe, salimos sin repetir efectos.
* **Atomicidad**: marcar la compra como pagada e incrementar el contador del lead
  ocurre en la misma transaccion, con la fila del lead bloqueada.

Stripe no garantiza el orden de los eventos ni que lleguen a tiempo, asi que ningun
evento de una compra puede responder error por el estado en que la encuentra: el
error se repetiria en cada reintento (issue #63). Un cierre sobre una compra ya
cerrada o pagada no hace nada, y un cobro que llega cuando la compra ya no puede
desbloquear el contacto se reembolsa entero.

Los eventos de la recarga mensual pasan por el mismo registro de idempotencia y
despues se delegan en `ApplySubscriptionEvent`; las devoluciones de un cobro por el
banco, en `ApplyChargeback`.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import datetime

from app.application.ports import (
    ClockPort,
    LeadRepositoryPort,
    PaymentEvent,
    PaymentEventType,
    PaymentPort,
    ProcessedEventRepositoryPort,
    PurchaseRepositoryPort,
    UnitOfWork,
)
from app.application.use_cases.apply_chargeback import ApplyChargeback
from app.application.use_cases.apply_subscription_event import ApplySubscriptionEvent
from app.application.use_cases.credit_ledger import CreditLedgerService
from app.application.use_cases.lead_completed_notice import NotifyClientLeadCompleted
from app.domain.exceptions import LeadNotFoundError, PaymentGatewayError, PurchaseNotFoundError
from app.domain.models import Lead, ProfessionalAccount, Purchase, PurchaseStatus

logger = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class PaymentEventOutcome:
    event_id: str
    event_type: str
    handled: bool
    duplicate: bool = False
    purchase: Purchase | None = None
    account: ProfessionalAccount | None = None


@dataclass(slots=True)
class HandlePaymentEvent:
    purchases: PurchaseRepositoryPort
    leads: LeadRepositoryPort
    processed_events: ProcessedEventRepositoryPort
    payments: PaymentPort
    clock: ClockPort
    uow: UnitOfWork
    credit: CreditLedgerService
    subscriptions: ApplySubscriptionEvent
    chargebacks: ApplyChargeback
    lead_completed: NotifyClientLeadCompleted

    async def execute(self, *, payload: bytes, signature: str) -> PaymentEventOutcome:
        event = self.payments.parse_webhook_event(payload, signature)

        if event.type is PaymentEventType.IGNORED:
            return PaymentEventOutcome(event_id=event.id, event_type=event.raw_type, handled=False)

        # La disputa no dice de quien es el cargo: se pregunta a la pasarela ANTES de
        # abrir la transaccion, para no tener bloqueos esperando a la red. Si falla,
        # el webhook responde error y la pasarela reintenta.
        owner = (
            await self.payments.describe_charge(event.charge_id)
            if event.type.concerns_dispute and event.charge_id
            else None
        )

        async with self.uow:
            is_new = await self.processed_events.mark_processed(
                event.id, event.raw_type, event.payload
            )
            if not is_new:
                return PaymentEventOutcome(
                    event_id=event.id,
                    event_type=event.raw_type,
                    handled=False,
                    duplicate=True,
                )

            if event.type.concerns_subscription:
                account = await self.subscriptions.execute(event)
                return PaymentEventOutcome(
                    event_id=event.id,
                    event_type=event.raw_type,
                    handled=True,
                    account=account,
                )

            if event.type.concerns_dispute:
                disputed = (
                    await self.chargebacks.execute(event, owner) if owner is not None else None
                )
                return PaymentEventOutcome(
                    event_id=event.id,
                    event_type=event.raw_type,
                    handled=disputed is not None,
                    account=disputed,
                )

            purchase = await self._resolve_purchase(event)
            if purchase is None:
                raise PurchaseNotFoundError(
                    f"El evento {event.id} no referencia ninguna compra conocida"
                )

            if event.type is PaymentEventType.CHECKOUT_COMPLETED:
                await self._confirm(purchase, event)
            elif event.type is PaymentEventType.CHECKOUT_EXPIRED:
                await self._release(purchase, expired=True)
            elif event.type is PaymentEventType.PAYMENT_FAILED:
                await self._release(purchase, expired=False)
            elif event.type is PaymentEventType.REFUNDED:
                await self._mark_refunded(purchase)

            return PaymentEventOutcome(
                event_id=event.id,
                event_type=event.raw_type,
                handled=True,
                purchase=purchase,
            )

    async def _resolve_purchase(self, event: PaymentEvent) -> Purchase | None:
        if event.purchase_id is not None:
            purchase = await self.purchases.get(event.purchase_id)
            if purchase is not None:
                return purchase
        if event.checkout_session_id is not None:
            return await self.purchases.get_by_checkout_session(event.checkout_session_id)
        return None

    async def _release(self, purchase: Purchase, *, expired: bool) -> None:
        """Libera la plaza y devuelve el saldo aplicado, solo si seguia reservada.

        Un evento de caducidad o fallo que llega sobre una compra ya cerrada no hace
        nada: la plaza (y el saldo) ya se liberaron, o la compra se pago y el evento
        llego desordenado. Lanzar aqui haria que la pasarela lo reintentara sin fin.
        """
        if purchase.status is not PurchaseStatus.RESERVED:
            logger.info(
                "cierre_de_compra_ya_cerrada: purchase=%s status=%s",
                purchase.id,
                purchase.status.value,
            )
            return
        if expired:
            purchase.mark_expired()
        else:
            purchase.mark_failed()
        await self.purchases.update(purchase)
        await self.credit.return_reserved_credit(purchase, now=self.clock.now())

    async def _mark_refunded(self, purchase: Purchase) -> None:
        if purchase.status not in {PurchaseStatus.PAID, PurchaseStatus.REFUNDED}:
            # El reembolso de un cobro que no desbloqueo nada: el de un pago tardio que
            # devolvimos nosotros (`_refund_late_payment`). La compra sigue cerrada y
            # sin ocupar plaza: no hay contacto cedido que constatar (4.6).
            logger.info(
                "reembolso_de_compra_sin_pagar: purchase=%s status=%s",
                purchase.id,
                purchase.status.value,
            )
            return
        purchase.mark_refunded()
        await self.purchases.update(purchase)

    async def _confirm(self, purchase: Purchase, event: PaymentEvent) -> None:
        if purchase.unlocks_contact:
            # Ya estaba pagada (reintento con otro event_id): no volvemos a contar.
            return
        if purchase.status is PurchaseStatus.REFUNDED:
            # Se pago y se devolvio: un reenvio del cobro no la reabre ni la reembolsa.
            return

        lead = await self.leads.get_for_update(purchase.lead_id)
        if lead is None:
            raise LeadNotFoundError()

        now = self.clock.now()
        if not self._holds_its_slot(purchase, lead, now):
            await self._refund_late_payment(purchase, event, now)
            return

        purchase.mark_paid(now=now, payment_intent_id=event.payment_intent_id)
        lead.register_paid_purchase()

        await self.purchases.update(purchase)
        await self.leads.update(lead)
        # En la misma transaccion que el pago: un reenvio del evento no llega aqui
        # (`unlocks_contact`) y la clave unica de la cola impide un segundo aviso.
        await self.lead_completed.execute(lead, purchase)

    @staticmethod
    def _holds_its_slot(purchase: Purchase, lead: Lead, now: datetime) -> bool:
        """Si el cobro puede desbloquear el contacto sin pasar del cap (4.1).

        Solo una reserva vigente guarda plaza. Una compra cerrada (`FAILED`,
        `EXPIRED`) o una reserva caducada que el job aun no cerro pudieron ceder su
        plaza a otro profesional: se reembolsan siempre, sin recontar plazas, para que
        la decision no cambie entre un intento del webhook y su reintento (un reembolso
        hecho seguido de un fallo al guardar no debe acabar desbloqueando el contacto).
        La reserva dura unos minutos mas que la sesion de la pasarela
        (`StartLeadPurchase`), asi que un pago a tiempo siempre encuentra la suya.
        """
        return purchase.occupies_slot_at(now) and lead.purchases_count < lead.max_purchases

    async def _refund_late_payment(
        self, purchase: Purchase, event: PaymentEvent, now: datetime
    ) -> None:
        """Devuelve entero un cobro que ya no puede desbloquear el contacto.

        Se pide a la pasarela antes de guardar nada, con el lead bloqueado (como al
        rechazar un alta): si falla, la transaccion se deshace y el webhook se
        reintenta; la clave de idempotencia evita un segundo reembolso.
        """
        payment_intent_id = event.payment_intent_id
        if payment_intent_id is None:
            # Un checkout pagado siempre trae su PaymentIntent. Sin el no hay forma de
            # devolver el cobro: mejor que la pasarela reintente y quede a la vista.
            logger.error("pago_tardio_sin_payment_intent: purchase=%s", purchase.id)
            raise PaymentGatewayError("El cobro tardio no trae PaymentIntent que reembolsar")

        await self.payments.refund_payment(
            payment_intent_id=payment_intent_id,
            idempotency_key=f"late-payment-refund-{purchase.id}",
        )
        if purchase.status is PurchaseStatus.RESERVED:
            # Reserva caducada que el job aun no cerro: se cierra aqui, con su saldo.
            purchase.mark_expired()
            await self.credit.return_reserved_credit(purchase, now=now)
        purchase.record_refunded_late_payment(payment_intent_id)
        await self.purchases.update(purchase)
        logger.warning(
            "pago_tardio_reembolsado: purchase=%s payment_intent=%s",
            purchase.id,
            payment_intent_id,
        )
