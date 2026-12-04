"""Tests del "desde X" de la portada: lo que paga hoy un profesional, no lo sugerido."""

from app.domain.models import Category, LeadStatus
from app.domain.value_objects import Money
from tests.conftest import World
from tests.factories import make_lead


class TestGetLowestLeadPrice:
    async def test_no_open_lead_means_nothing_to_announce(
        self, world: World, carpentry: Category
    ) -> None:
        assert await world.lowest_lead_price.execute() is None

    async def test_admin_price_wins_over_the_category_suggestion(
        self, world: World, carpentry: Category
    ) -> None:
        """El bug: el oficio sugiere 5 EUR pero la solicitud se cobra a 18 EUR."""
        lead = make_lead(category_id=carpentry.id, price_override=Money(1800, "EUR"))
        world.leads.items[lead.id] = lead

        assert await world.lowest_lead_price.execute() == Money(1800, "EUR")

    async def test_lead_without_admin_price_uses_the_suggestion(
        self, world: World, carpentry: Category
    ) -> None:
        lead = make_lead(category_id=carpentry.id)
        world.leads.items[lead.id] = lead

        assert await world.lowest_lead_price.execute() == carpentry.suggested_lead_price

    async def test_picks_the_cheapest_of_all_open_leads(
        self, world: World, carpentry: Category, plumbing: Category
    ) -> None:
        for lead in (
            make_lead(category_id=carpentry.id, price_override=Money(1800, "EUR")),
            make_lead(category_id=plumbing.id, price_override=Money(1500, "EUR")),
            make_lead(category_id=plumbing.id),
        ):
            world.leads.items[lead.id] = lead

        assert await world.lowest_lead_price.execute() == Money(700, "EUR")

    async def test_ignores_leads_nobody_can_buy(self, world: World, carpentry: Category) -> None:
        withdrawn = make_lead(
            category_id=carpentry.id, status=LeadStatus.DISABLED, price_override=Money(100, "EUR")
        )
        sold_out = make_lead(
            category_id=carpentry.id,
            status=LeadStatus.EXHAUSTED,
            purchases_count=3,
            price_override=Money(200, "EUR"),
        )
        open_lead = make_lead(category_id=carpentry.id, price_override=Money(1800, "EUR"))
        for lead in (withdrawn, sold_out, open_lead):
            world.leads.items[lead.id] = lead

        assert await world.lowest_lead_price.execute() == Money(1800, "EUR")

    async def test_follows_a_price_change_in_the_admin(
        self, world: World, carpentry: Category
    ) -> None:
        lead = make_lead(category_id=carpentry.id, price_override=Money(1800, "EUR"))
        world.leads.items[lead.id] = lead
        await world.set_lead_price.execute(lead_id=lead.id, price=Money(2200, "EUR"))

        assert await world.lowest_lead_price.execute() == Money(2200, "EUR")
