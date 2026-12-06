"""Cobros que llegan cuando la compra ya no puede desbloquear el contacto (issue #63).

Stripe no garantiza el orden de los eventos ni que lleguen a tiempo. El webhook nunca
debe responder error por el estado de la compra, porque el error se repetiria en cada
reintento: un cobro que ya no cabe se reembolsa entero y un cierre tardio no hace nada.
"""

from uuid import UUID

import pytest

from app.application.ports import PaymentEventType
from app.domain.exceptions import LeadCapReachedError, PaymentGatewayError
from app.domain.models import Category, CreditEntryKind, Professional, PurchaseStatus
from app.domain.value_objects import Money
from tests.conftest import World
from tests.factories import make_lead
from tests.fakes.payments import VALID_SIGNATURE, FakePaymentGateway


@pytest.fixture
def lead(world: World, carpentry: Category):
    # Una sola plaza: cualquier plaza cedida por error la ocupa otro al instante.
    item = make_lead(category_id=carpentry.id, max_purchases=1)
    world.leads.items[item.id] = item
    return item


@pytest.fixture
def ana(world: World, carpentry: Category) -> Professional:
    return world.add_professional(category_ids={carpentry.id})


@pytest.fixture
def luis(world: World, carpentry: Category) -> Professional:
    return world.add_professional(category_ids={carpentry.id})


async def send(
    world: World,
    event_type: PaymentEventType,
    purchase_id: UUID,
    event_id: str,
    *,
    raw_type: str | None = None,
    payment_intent_id: str | None = "pi_late",
):
    return await world.handle_event.execute(
        payload=FakePaymentGateway.event_payload(
            event_id=event_id,
            event_type=event_type,
            purchase_id=purchase_id,
            raw_type=raw_type,
            payment_intent_id=payment_intent_id,
        ),
        signature=VALID_SIGNATURE,
    )


async def reserve(world: World, lead_id: UUID, professional_id: UUID) -> UUID:
    result = await world.start_purchase.execute(lead_id=lead_id, professional_id=professional_id)
    return result.purchase_id


class TestDeclinedCardThenPaid:
    async def test_a_second_card_in_the_same_session_unlocks_the_contact(
        self, world: World, lead, ana: Professional, luis: Professional
    ) -> None:
        """El escenario del issue: rechazo, alguien intenta comprar, pago con otra tarjeta."""
        purchase_id = await reserve(world, lead.id, ana.id)

        # El rechazo de la primera tarjeta llega como `payment_intent.payment_failed`,
        # que el adaptador ya no traduce como cierre de la compra.
        await send(
            world,
            PaymentEventType.IGNORED,
            purchase_id,
            "evt_declined",
            raw_type="payment_intent.payment_failed",
        )
        assert world.purchases.items[purchase_id].status is PurchaseStatus.RESERVED

        # La plaza sigue guardada para Ana: Luis no puede quedarsela mientras tanto.
        with pytest.raises(LeadCapReachedError):
            await reserve(world, lead.id, luis.id)

        await send(world, PaymentEventType.CHECKOUT_COMPLETED, purchase_id, "evt_paid")

        purchase = world.purchases.items[purchase_id]
        assert purchase.status is PurchaseStatus.PAID
        assert purchase.unlocks_contact is True
        assert lead.purchases_count == 1
        assert world.payments.payment_refunds == {}

    async def test_a_payment_in_the_last_minute_of_the_session_still_counts(
        self, world: World, lead, ana: Professional
    ) -> None:
        """La reserva dura mas que la sesion: un pago a tiempo encuentra su plaza."""
        purchase_id = await reserve(world, lead.id, ana.id)
        world.clock.advance(minutes=30)

        await send(world, PaymentEventType.CHECKOUT_COMPLETED, purchase_id, "evt_paid")

        assert world.purchases.items[purchase_id].status is PurchaseStatus.PAID
        assert world.payments.payment_refunds == {}


class TestPaymentOnAClosedPurchaseIsRefunded:
    async def test_payment_after_the_reservation_was_released_and_taken(
        self, world: World, lead, ana: Professional, luis: Professional
    ) -> None:
        purchase_id = await reserve(world, lead.id, ana.id)
        world.clock.advance(minutes=36)
        assert await world.release_reservations.execute() == 1
        luis_purchase = await reserve(world, lead.id, luis.id)

        outcome = await send(world, PaymentEventType.CHECKOUT_COMPLETED, purchase_id, "evt_late")

        assert outcome.handled is True
        purchase = world.purchases.items[purchase_id]
        assert purchase.status is PurchaseStatus.EXPIRED
        assert purchase.unlocks_contact is False
        assert purchase.stripe_payment_intent_id == "pi_late"
        assert world.payments.payment_refunds == {f"late-payment-refund-{purchase_id}": "pi_late"}
        # La plaza sigue siendo de Luis y el lead no pasa de su cap.
        assert lead.purchases_count == 0
        await send(world, PaymentEventType.CHECKOUT_COMPLETED, luis_purchase, "evt_luis")
        assert lead.purchases_count == 1

    async def test_payment_on_a_failed_purchase_is_refunded_even_with_room(
        self, world: World, lead, ana: Professional
    ) -> None:
        """Decision de producto: un cobro sobre una compra cerrada no la reactiva."""
        purchase_id = await reserve(world, lead.id, ana.id)
        await send(world, PaymentEventType.PAYMENT_FAILED, purchase_id, "evt_failed")

        await send(world, PaymentEventType.CHECKOUT_COMPLETED, purchase_id, "evt_late")

        assert world.purchases.items[purchase_id].status is PurchaseStatus.FAILED
        assert len(world.payments.payment_refunds) == 1
        assert lead.purchases_count == 0

    async def test_expired_reservation_not_yet_closed_is_closed_and_refunded(
        self, world: World, lead, ana: Professional
    ) -> None:
        """Ni el evento de caducidad ni el job han pasado: la reserva ya no guarda plaza."""
        purchase_id = await reserve(world, lead.id, ana.id)
        world.clock.advance(minutes=36)

        await send(world, PaymentEventType.CHECKOUT_COMPLETED, purchase_id, "evt_late")

        assert world.purchases.items[purchase_id].status is PurchaseStatus.EXPIRED
        assert len(world.payments.payment_refunds) == 1
        assert lead.purchases_count == 0
        # El job ya no la encuentra: no hay doble cierre.
        assert await world.release_reservations.execute() == 0

    async def test_redeliveries_do_not_refund_twice(
        self, world: World, lead, ana: Professional
    ) -> None:
        purchase_id = await reserve(world, lead.id, ana.id)
        await send(world, PaymentEventType.CHECKOUT_EXPIRED, purchase_id, "evt_expired")

        first = await send(world, PaymentEventType.CHECKOUT_COMPLETED, purchase_id, "evt_late")
        again = await send(world, PaymentEventType.CHECKOUT_COMPLETED, purchase_id, "evt_late")
        # Otro event_id para el mismo cobro: la clave de idempotencia lo frena en la pasarela.
        await send(world, PaymentEventType.CHECKOUT_COMPLETED, purchase_id, "evt_late_2")

        assert first.duplicate is False
        assert again.duplicate is True
        assert len(world.payments.payment_refunds) == 1

    async def test_the_refund_notification_leaves_the_purchase_closed(
        self, world: World, lead, ana: Professional
    ) -> None:
        """Nuestro reembolso vuelve como `charge.refunded`: no es el reembolso de 4.6."""
        purchase_id = await reserve(world, lead.id, ana.id)
        await send(world, PaymentEventType.CHECKOUT_EXPIRED, purchase_id, "evt_expired")
        await send(world, PaymentEventType.CHECKOUT_COMPLETED, purchase_id, "evt_late")

        outcome = await send(world, PaymentEventType.REFUNDED, purchase_id, "evt_refunded")

        assert outcome.handled is True
        assert world.purchases.items[purchase_id].status is PurchaseStatus.EXPIRED
        # No ocupa plaza: el contacto nunca se cedio.
        assert world.purchases.items[purchase_id].occupies_slot_at(world.clock.now()) is False

    async def test_a_gateway_failure_is_retried_until_the_refund_goes_through(
        self, world: World, lead, ana: Professional
    ) -> None:
        """El reembolso se pide antes de guardar: si falla, no queda nada a medias."""
        purchase_id = await reserve(world, lead.id, ana.id)
        await send(world, PaymentEventType.CHECKOUT_EXPIRED, purchase_id, "evt_expired")
        world.payments.fail_on_refund = True

        with pytest.raises(PaymentGatewayError):
            await send(world, PaymentEventType.CHECKOUT_COMPLETED, purchase_id, "evt_late")
        # El evento no queda como procesado: el reintento de la pasarela lo repite.
        assert "evt_late" not in world.processed_events.seen
        assert world.purchases.items[purchase_id].stripe_payment_intent_id is None

        world.payments.fail_on_refund = False
        retry = await send(world, PaymentEventType.CHECKOUT_COMPLETED, purchase_id, "evt_late")

        assert retry.duplicate is False
        assert len(world.payments.payment_refunds) == 1
        assert world.purchases.items[purchase_id].stripe_payment_intent_id == "pi_late"

    async def test_without_a_payment_intent_the_gateway_retries(
        self, world: World, lead, ana: Professional
    ) -> None:
        purchase_id = await reserve(world, lead.id, ana.id)
        await send(world, PaymentEventType.CHECKOUT_EXPIRED, purchase_id, "evt_expired")

        with pytest.raises(PaymentGatewayError):
            await send(
                world,
                PaymentEventType.CHECKOUT_COMPLETED,
                purchase_id,
                "evt_late",
                payment_intent_id=None,
            )
        assert world.payments.payment_refunds == {}


class TestLateClosingEventsAreHarmless:
    @pytest.mark.parametrize(
        "event_type", [PaymentEventType.PAYMENT_FAILED, PaymentEventType.CHECKOUT_EXPIRED]
    )
    async def test_closing_a_paid_purchase_does_nothing(
        self, world: World, lead, ana: Professional, event_type: PaymentEventType
    ) -> None:
        """Stripe no garantiza el orden: el fallo puede llegar despues del pago."""
        purchase_id = await reserve(world, lead.id, ana.id)
        await send(world, PaymentEventType.CHECKOUT_COMPLETED, purchase_id, "evt_paid")

        outcome = await send(world, event_type, purchase_id, "evt_late_close")

        assert outcome.duplicate is False
        assert world.purchases.items[purchase_id].status is PurchaseStatus.PAID
        assert lead.purchases_count == 1

    async def test_failure_after_expiry_keeps_it_expired(
        self, world: World, lead, ana: Professional
    ) -> None:
        purchase_id = await reserve(world, lead.id, ana.id)
        await send(world, PaymentEventType.CHECKOUT_EXPIRED, purchase_id, "evt_expired")
        await send(world, PaymentEventType.PAYMENT_FAILED, purchase_id, "evt_failed")
        assert world.purchases.items[purchase_id].status is PurchaseStatus.EXPIRED

    async def test_a_second_refund_notification_is_harmless(
        self, world: World, lead, ana: Professional
    ) -> None:
        """Stripe emite un `charge.refunded` por cada reembolso parcial del mismo cobro."""
        purchase_id = await reserve(world, lead.id, ana.id)
        await send(world, PaymentEventType.CHECKOUT_COMPLETED, purchase_id, "evt_paid")
        await send(world, PaymentEventType.REFUNDED, purchase_id, "evt_refund_1")
        await send(world, PaymentEventType.REFUNDED, purchase_id, "evt_refund_2")

        assert world.purchases.items[purchase_id].status is PurchaseStatus.REFUNDED
        assert lead.purchases_count == 1

    async def test_a_payment_redelivered_after_an_admin_refund_does_not_reopen_it(
        self, world: World, lead, ana: Professional
    ) -> None:
        purchase_id = await reserve(world, lead.id, ana.id)
        await send(world, PaymentEventType.CHECKOUT_COMPLETED, purchase_id, "evt_paid")
        await send(world, PaymentEventType.REFUNDED, purchase_id, "evt_refund")

        await send(world, PaymentEventType.CHECKOUT_COMPLETED, purchase_id, "evt_paid_again")

        assert world.purchases.items[purchase_id].status is PurchaseStatus.REFUNDED
        assert world.payments.payment_refunds == {}
        assert lead.purchases_count == 1


class TestLatePaymentWithCredit:
    async def test_credit_is_returned_once_and_only_the_card_part_is_refunded(
        self, world: World
    ) -> None:
        category = world.add_category(slug="fontaneria", suggested_lead_price=Money(1800, "EUR"))
        item = make_lead(category_id=category.id, max_purchases=1)
        world.leads.items[item.id] = item
        buyer = world.add_professional(category_ids={category.id}, balance_cents=1000)
        purchase_id = await reserve(world, item.id, buyer.id)
        assert world.purchases.items[purchase_id].amount_due == Money(800, "EUR")
        world.clock.advance(minutes=36)

        await send(world, PaymentEventType.CHECKOUT_COMPLETED, purchase_id, "evt_late")
        await world.release_reservations.execute()

        # El saldo vuelve una sola vez; la tarjeta (los 8 EUR) la devuelve la pasarela.
        assert world.accounts.items[buyer.id].balance.amount_cents == 1000
        kinds = [entry.kind for entry in world.ledger.entries]
        assert kinds == [CreditEntryKind.SPEND, CreditEntryKind.SPEND_REVERSAL]
        assert len(world.payments.payment_refunds) == 1
