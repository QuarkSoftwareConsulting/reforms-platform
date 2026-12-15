"""Correo al cliente con los profesionales que compraron su solicitud.

Issue #82: al ocuparse la ultima plaza, por los dos caminos que marcan una compra como
pagada (el webhook de la pasarela y la compra cubierta con saldo). Issue #83: a las 24 h
de publicarse, con los que haya, desde el job horario.
"""

from datetime import timedelta
from uuid import UUID

import pytest

from app.application.ports import PaymentEventType
from app.application.use_cases.lead_completed_notice import OUTBOX_KIND
from app.domain.models import (
    Category,
    Lead,
    OutboundEmail,
    Professional,
    ProfessionalType,
    PurchaseStatus,
)
from app.domain.value_objects import PhoneNumber
from tests.conftest import World
from tests.factories import make_contact, make_lead
from tests.fakes.payments import VALID_SIGNATURE, FakePaymentGateway

SLOTS = 5


@pytest.fixture
def lead(world: World, carpentry: Category) -> Lead:
    item = make_lead(category_id=carpentry.id, max_purchases=SLOTS)
    world.leads.items[item.id] = item
    return item


def _professional(world: World, category: Category, index: int, **kwargs: object) -> Professional:
    defaults: dict[str, object] = {
        "category_ids": {category.id},
        "legal_name": f"Reformas Numero {index} SL",
        "professional_type": ProfessionalType.COMPANY,
        "phone": PhoneNumber(f"+3460000000{index}"),
    }
    defaults.update(kwargs)
    return world.add_professional(**defaults)


async def _pay(world: World, lead: Lead, professional: Professional, event_id: str) -> UUID:
    reservation = await world.start_purchase.execute(
        lead_id=lead.id, professional_id=professional.id
    )
    await world.handle_event.execute(
        payload=_event(event_id, PaymentEventType.CHECKOUT_COMPLETED, reservation.purchase_id),
        signature=VALID_SIGNATURE,
    )
    return reservation.purchase_id


def _event(event_id: str, event_type: PaymentEventType, purchase_id: UUID) -> bytes:
    return FakePaymentGateway.event_payload(
        event_id=event_id, event_type=event_type, purchase_id=purchase_id
    )


async def _fill_all_but_one(world: World, lead: Lead, category: Category) -> list[UUID]:
    return [
        await _pay(world, lead, _professional(world, category, index), f"evt_{index}")
        for index in range(1, SLOTS)
    ]


def _notices(world: World) -> list[OutboundEmail]:
    return [e for e in world.outbound_emails.items.values() if e.kind == OUTBOX_KIND]


class TestEnqueuedWhenTheLastSlotIsPaid:
    async def test_paying_the_fifth_by_card_enqueues_one_email_to_the_client(
        self, world: World, lead: Lead, carpentry: Category
    ) -> None:
        await _fill_all_but_one(world, lead, carpentry)
        assert _notices(world) == [], "con plazas libres no se avisa al cliente"

        await _pay(world, lead, _professional(world, carpentry, 5), "evt_5")

        [notice] = _notices(world)
        assert notice.business_key == str(lead.id)
        assert notice.recipient == lead.contact.email
        for index in range(1, SLOTS + 1):
            assert f"Reformas Numero {index} SL" in notice.text_body
            assert f"+3460000000{index}" in notice.text_body
            assert f"Reformas Numero {index} SL" in (notice.html_body or "")
        assert "Empresa" in notice.text_body

    async def test_paying_the_fifth_with_credit_enqueues_the_email(
        self, world: World, lead: Lead, carpentry: Category
    ) -> None:
        await _fill_all_but_one(world, lead, carpentry)
        buyer = _professional(world, carpentry, 5, balance_cents=10_000)

        result = await world.start_purchase.execute(lead_id=lead.id, professional_id=buyer.id)

        assert world.purchases.items[result.purchase_id].status is PurchaseStatus.PAID
        [notice] = _notices(world)
        assert "Reformas Numero 5 SL" in notice.text_body

    async def test_each_professional_shows_legal_name_type_and_mobile(
        self, world: World, lead: Lead, carpentry: Category
    ) -> None:
        types = [
            ProfessionalType.SELF_EMPLOYED,
            ProfessionalType.COMPANY,
            ProfessionalType.INDEPENDENT,
            ProfessionalType.COMPANY,
            ProfessionalType.SELF_EMPLOYED,
        ]
        for index, kind in enumerate(types, start=1):
            pro = _professional(world, carpentry, index, professional_type=kind)
            await _pay(world, lead, pro, f"evt_{index}")

        [notice] = _notices(world)
        lines = notice.text_body.splitlines()
        assert any("Reformas Numero 1 SL" in line and "Autónomo" in line for line in lines)
        assert any(
            "Reformas Numero 3 SL" in line and "Trabajador independiente" in line for line in lines
        )
        assert any("Reformas Numero 2 SL" in line and "Empresa" in line for line in lines)


class TestRefundedPurchases:
    async def test_a_refunded_purchase_takes_a_slot_but_is_not_listed(
        self, world: World, lead: Lead, carpentry: Category
    ) -> None:
        paid = await _fill_all_but_one(world, lead, carpentry)
        await world.handle_event.execute(
            payload=_event("evt_refund", PaymentEventType.REFUNDED, paid[0]),
            signature=VALID_SIGNATURE,
        )

        await _pay(world, lead, _professional(world, carpentry, 5), "evt_5")

        [notice] = _notices(world)
        assert "Reformas Numero 1 SL" not in notice.text_body
        assert "+34600000001" not in notice.text_body
        assert "Reformas Numero 1 SL" not in (notice.html_body or "")
        for index in range(2, SLOTS + 1):
            assert f"Reformas Numero {index} SL" in notice.text_body


class TestNoDuplicates:
    async def test_a_replayed_webhook_does_not_enqueue_a_second_email(
        self, world: World, lead: Lead, carpentry: Category
    ) -> None:
        await _fill_all_but_one(world, lead, carpentry)
        pro = _professional(world, carpentry, 5)
        reservation = await world.start_purchase.execute(lead_id=lead.id, professional_id=pro.id)
        payload = _event("evt_5", PaymentEventType.CHECKOUT_COMPLETED, reservation.purchase_id)

        await world.handle_event.execute(payload=payload, signature=VALID_SIGNATURE)
        await world.handle_event.execute(payload=payload, signature=VALID_SIGNATURE)
        await world.handle_event.execute(
            payload=_event(
                "evt_5_bis", PaymentEventType.CHECKOUT_COMPLETED, reservation.purchase_id
            ),
            signature=VALID_SIGNATURE,
        )

        assert len(_notices(world)) == 1


class TestLeadWithoutEmail:
    async def test_a_lead_without_email_enqueues_nothing_and_does_not_fail(
        self, world: World, carpentry: Category
    ) -> None:
        item = make_lead(
            category_id=carpentry.id, max_purchases=SLOTS, contact=make_contact(email=None)
        )
        world.leads.items[item.id] = item
        await _fill_all_but_one(world, item, carpentry)

        purchase_id = await _pay(world, item, _professional(world, carpentry, 5), "evt_5")

        assert world.purchases.items[purchase_id].status is PurchaseStatus.PAID
        assert item.purchases_count == SLOTS
        assert _notices(world) == []


class TestNoticeAfter24Hours:
    """Issue #83: a las 24 h de publicarse, el cliente recibe los que haya."""

    async def _pay_some(self, world: World, lead: Lead, category: Category, count: int) -> None:
        for index in range(1, count + 1):
            await _pay(world, lead, _professional(world, category, index), f"evt_{index}")

    async def test_not_sent_at_23_hours_59_minutes(
        self, world: World, lead: Lead, carpentry: Category
    ) -> None:
        await self._pay_some(world, lead, carpentry, 2)
        world.clock.set(lead.published_at + timedelta(hours=23, minutes=59))

        report = await world.send_client_notices.execute()

        assert report.queued == 0
        assert _notices(world) == []

    async def test_sent_at_24_hours_with_the_paid_professionals(
        self, world: World, lead: Lead, carpentry: Category
    ) -> None:
        await self._pay_some(world, lead, carpentry, 2)
        world.clock.set(lead.published_at + timedelta(hours=24))

        report = await world.send_client_notices.execute()

        assert report.queued == 1
        [notice] = _notices(world)
        assert notice.business_key == str(lead.id)
        assert notice.recipient == lead.contact.email
        assert "Reformas Numero 1 SL" in notice.text_body
        assert "Reformas Numero 2 SL" in notice.text_body
        assert "+34600000002" in notice.text_body
        assert "24 horas" in notice.text_body
        assert "Ya están cubiertas" not in notice.text_body

    async def test_not_sent_without_paid_purchases(
        self, world: World, lead: Lead, carpentry: Category
    ) -> None:
        # Una reserva sin pagar y una compra reembolsada no son compras pagadas.
        [refunded] = [
            await _pay(world, lead, _professional(world, carpentry, 1), "evt_1"),
        ]
        await world.handle_event.execute(
            payload=_event("evt_refund", PaymentEventType.REFUNDED, refunded),
            signature=VALID_SIGNATURE,
        )
        await world.start_purchase.execute(
            lead_id=lead.id, professional_id=_professional(world, carpentry, 2).id
        )
        world.clock.set(lead.published_at + timedelta(hours=25))

        report = await world.send_client_notices.execute()

        assert report.queued == 0
        assert _notices(world) == []

    async def test_not_sent_again_when_the_full_lead_already_notified(
        self, world: World, lead: Lead, carpentry: Category
    ) -> None:
        await self._pay_some(world, lead, carpentry, SLOTS)
        assert len(_notices(world)) == 1
        world.clock.set(lead.published_at + timedelta(hours=24))

        report = await world.send_client_notices.execute()

        assert report.queued == 0
        assert len(_notices(world)) == 1

    async def test_a_purchase_after_the_notice_sends_nothing_new(
        self, world: World, lead: Lead, carpentry: Category
    ) -> None:
        await self._pay_some(world, lead, carpentry, 1)
        world.clock.set(lead.published_at + timedelta(hours=24))
        await world.send_client_notices.execute()

        for index in range(2, SLOTS + 1):
            await _pay(world, lead, _professional(world, carpentry, index), f"evt_{index}")
        await world.send_client_notices.execute()

        [notice] = _notices(world)
        assert "Reformas Numero 1 SL" in notice.text_body
        assert "Reformas Numero 2 SL" not in notice.text_body

    async def test_running_the_job_twice_enqueues_once(
        self, world: World, lead: Lead, carpentry: Category
    ) -> None:
        await self._pay_some(world, lead, carpentry, 1)
        world.clock.set(lead.published_at + timedelta(hours=30))

        first = await world.send_client_notices.execute()
        second = await world.send_client_notices.execute()

        assert (first.queued, second.queued) == (1, 0)
        assert len(_notices(world)) == 1

    async def test_a_lead_without_email_is_skipped_without_error(
        self, world: World, carpentry: Category
    ) -> None:
        item = make_lead(
            category_id=carpentry.id, max_purchases=SLOTS, contact=make_contact(email=None)
        )
        world.leads.items[item.id] = item
        await self._pay_some(world, item, carpentry, 1)
        world.clock.set(item.published_at + timedelta(hours=24))

        report = await world.send_client_notices.execute()

        assert (report.queued, report.failed) == (0, 0)
        assert _notices(world) == []
