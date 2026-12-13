"""Servidor MCP del panel: herramientas contra los casos de uso con fakes."""

from __future__ import annotations

import json
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import timedelta
from typing import Any

from mcp import Client
from mcp.types import CallToolResult

from app.application.use_cases import (
    ApproveProfessional,
    CountAdminUsers,
    GetAdminMetrics,
    GetMetricsTimeseries,
    ListAdminLeads,
    ListAdminProfessionals,
    ListAdminUsers,
    ListCategories,
)
from app.domain.models import (
    LeadSource,
    LeadStatus,
    PurchaseStatus,
    User,
    UserRole,
    VerificationStatus,
)
from app.domain.value_objects import Email, Money, TaxId
from app.infrastructure.mcp.server import AdminQueries, build_mcp_server
from tests.conftest import World
from tests.factories import NOW, make_lead, make_purchase
from tests.fakes.repositories import InMemoryCategoryRepository

READ_TOOLS = {
    "count_pending_professionals",
    "list_pending_professionals",
    "get_marketplace_summary",
    "get_activity",
    "list_trades",
    "search_leads",
    "count_users",
    "search_users",
}


@dataclass
class WorldQueries:
    categories: InMemoryCategoryRepository
    admin_professionals: ListAdminProfessionals
    admin_metrics: GetAdminMetrics
    metrics_timeseries: GetMetricsTimeseries
    admin_leads: ListAdminLeads
    admin_users: ListAdminUsers
    admin_user_counts: CountAdminUsers
    list_categories: ListCategories
    approve_professional: ApproveProfessional


def server_for(world: World, *, admin: User | None = None) -> Any:
    @asynccontextmanager
    async def open_queries() -> AsyncIterator[AdminQueries]:
        yield WorldQueries(
            categories=world.categories,
            admin_professionals=world.list_admin_professionals,
            admin_metrics=world.admin_metrics,
            metrics_timeseries=world.metrics_timeseries,
            admin_leads=world.list_admin_leads,
            admin_users=world.list_admin_users,
            admin_user_counts=world.count_admin_users,
            list_categories=world.list_categories,
            approve_professional=world.approve_professional,
        )

    return build_mcp_server(open_queries, current_admin=lambda: admin)


def text_of(result: CallToolResult) -> str:
    return json.dumps(result.structured_content) + "".join(
        block.text for block in result.content if block.type == "text"
    )


def payload(result: CallToolResult) -> dict[str, Any]:
    assert not result.is_error, result.content
    assert result.structured_content is not None
    return result.structured_content


def add_pending(world: World, name: str, days_ago: int) -> None:
    world.add_professional(
        business_name=name,
        verification_status=VerificationStatus.PENDING,
        submitted_at=NOW - timedelta(days=days_ago),
        legal_name="Juan Perez Garcia",
        tax_id=TaxId("12345678Z"),
        address="Calle Mayor 1, Madrid",
    )


async def test_every_tool_but_approval_is_read_only(world: World) -> None:
    async with Client(server_for(world)) as client:
        tools = [t for t in (await client.list_tools()).tools if t.name != "approve_professional"]

    assert {tool.name for tool in tools} == READ_TOOLS
    for tool in tools:
        assert tool.annotations is not None
        assert tool.annotations.read_only_hint is True
        assert tool.annotations.destructive_hint is False


async def test_counts_only_professionals_awaiting_review(world: World) -> None:
    add_pending(world, "Reformas Sol", days_ago=3)
    add_pending(world, "Fontaneria Rio", days_ago=1)
    world.add_professional(verification_status=VerificationStatus.APPROVED)
    world.add_professional(verification_status=VerificationStatus.INCOMPLETE)
    world.add_professional(verification_status=VerificationStatus.REJECTED)

    async with Client(server_for(world)) as client:
        result = await client.call_tool("count_pending_professionals")

    assert payload(result) == {"pending": 2}


async def test_lists_the_queue_oldest_first_and_reports_the_full_total(world: World) -> None:
    add_pending(world, "Reciente", days_ago=1)
    add_pending(world, "Antiguo", days_ago=9)
    add_pending(world, "Intermedio", days_ago=4)

    async with Client(server_for(world)) as client:
        result = await client.call_tool("list_pending_professionals", {"limit": 2})

    data = payload(result)
    assert data["total"] == 3
    assert [item["business_name"] for item in data["items"]] == ["Antiguo", "Intermedio"]


async def test_the_queue_never_carries_personal_or_tax_data(world: World) -> None:
    add_pending(world, "Reformas Sol", days_ago=2)

    async with Client(server_for(world)) as client:
        result = await client.call_tool("list_pending_professionals")

    # Lo que sale va al proveedor del chat: ni en el JSON estructurado ni en el texto.
    serialized = json.dumps(payload(result)) + "".join(
        block.text for block in result.content if block.type == "text"
    )
    for secret in ("+34600111222", "12345678Z", "Juan Perez", "Calle Mayor"):
        assert secret not in serialized
    assert set(payload(result)["items"][0]) == {
        "id",
        "business_name",
        "city",
        "trades",
        "submitted_at",
    }


async def test_rejects_a_limit_above_the_maximum(world: World) -> None:
    async with Client(server_for(world)) as client:
        result = await client.call_tool("list_pending_professionals", {"limit": 500})

    assert result.is_error


async def test_summary_reports_sales_and_revenue_per_currency(world: World) -> None:
    lead = make_lead()
    world.leads.items[lead.id] = lead
    paid = make_purchase(
        lead_id=lead.id, status=PurchaseStatus.PAID, price=Money(750, "EUR"), paid_at=NOW
    )
    world.purchases.items[paid.id] = paid

    async with Client(server_for(world)) as client:
        result = await client.call_tool("get_marketplace_summary")

    data = payload(result)
    assert data["leads_total"] == 1
    assert data["paid_purchases"] == 1
    assert data["leads_with_sales"] == 1
    assert data["purchase_revenue"] == ["7.50 EUR"]


async def test_approval_is_declared_as_a_non_destructive_write(world: World) -> None:
    async with Client(server_for(world)) as client:
        tools = {tool.name: tool for tool in (await client.list_tools()).tools}

    annotations = tools["approve_professional"].annotations
    assert annotations is not None
    assert annotations.read_only_hint is False
    assert annotations.destructive_hint is False


# ------------------------------------------------------------- Usuarios ----


async def test_counts_users_by_role_and_by_signup_day_in_madrid(world: World) -> None:
    world.add_user(role=UserRole.ADMIN, created_at=NOW - timedelta(days=30))
    world.add_user(created_at=NOW - timedelta(days=2))
    # 23:30 UTC del 28 de febrero = 00:30 del 1 de marzo en Madrid: cuenta en marzo.
    world.add_user(created_at=NOW.replace(day=28, month=2, hour=23, minute=30))
    world.add_user(created_at=NOW)

    async with Client(server_for(world)) as client:
        everything = payload(await client.call_tool("count_users"))
        march = payload(
            await client.call_tool(
                "count_users", {"from_day": "2026-03-01", "to_day": "2026-03-01"}
            )
        )

    assert everything == {"total": 4, "professionals": 3, "admins": 1}
    assert march == {"total": 2, "professionals": 2, "admins": 0}


async def test_count_users_rejects_an_inverted_range(world: World) -> None:
    async with Client(server_for(world)) as client:
        result = await client.call_tool(
            "count_users", {"from_day": "2026-03-02", "to_day": "2026-03-01"}
        )

    assert result.is_error


async def test_search_users_masks_the_email_and_hides_personal_data(world: World) -> None:
    user = world.add_user(email=Email("maria.garcia@example.com"), display_name="Maria Garcia")
    world.add_professional(
        user_id=user.id,
        business_name="Reformas Sol",
        legal_name="Maria Garcia Ruiz",
        tax_id=TaxId("12345678Z"),
    )
    world.add_user(email=Email("otro@example.com"))

    async with Client(server_for(world)) as client:
        result = await client.call_tool("search_users", {"query": "reformas"})

    data = payload(result)
    assert data["total"] == 1
    item = data["items"][0]
    assert item["email"] == "m***********@example.com"
    assert item["business_name"] == "Reformas Sol"
    assert item["verification_status"] == "approved"
    assert item["account_active"] is True
    for secret in ("maria.garcia@", "Maria Garcia", "12345678Z", "+34600111222"):
        assert secret not in text_of(result)


# --------------------------------------------------------------- Leads ----


async def test_search_leads_filters_by_trade_and_status_without_client_data(
    world: World,
) -> None:
    plumbing = world.add_category(slug="fontaneria", name_es="Fontaneria")
    carpentry = world.add_category(slug="carpinteria", name_es="Carpinteria")
    for category, status in [
        (plumbing, LeadStatus.PUBLISHED),
        (plumbing, LeadStatus.PUBLISHED),
        (plumbing, LeadStatus.DISABLED),
        (carpentry, LeadStatus.PUBLISHED),
    ]:
        lead = make_lead(category_id=category.id, status=status)
        world.leads.items[lead.id] = lead

    async with Client(server_for(world)) as client:
        result = await client.call_tool(
            "search_leads", {"trade": "fontaneria", "status": "published"}
        )

    data = payload(result)
    assert data["total"] == 2
    assert {item["trade"] for item in data["items"]} == {"Fontaneria"}
    assert data["items"][0]["source"] == LeadSource.ORGANIC
    for secret in ("Ana", "+34611223344", "ana.lopez", "armario"):
        assert secret not in text_of(result)


async def test_search_leads_rejects_an_unknown_trade(world: World) -> None:
    async with Client(server_for(world)) as client:
        result = await client.call_tool("search_leads", {"trade": "astronauta"})

    assert result.is_error


async def test_list_trades_gives_the_slugs_to_filter_with(world: World) -> None:
    world.add_category(slug="fontaneria", name_es="Fontaneria")

    async with Client(server_for(world)) as client:
        result = await client.call_tool("list_trades")

    assert {"slug": "fontaneria", "name": "Fontaneria"} in payload(result)["result"]


# ------------------------------------------------------------ Dashboard ----


async def test_activity_adds_up_the_range_and_only_lists_days_on_request(world: World) -> None:
    lead = make_lead()
    world.leads.items[lead.id] = lead
    for days_ago in (0, 1, 10):
        purchase = make_purchase(
            lead_id=lead.id,
            status=PurchaseStatus.PAID,
            price=Money(500, "EUR"),
            paid_at=NOW - timedelta(days=days_ago),
        )
        world.purchases.items[purchase.id] = purchase

    async with Client(server_for(world)) as client:
        week = payload(
            await client.call_tool(
                "get_activity", {"from_day": "2026-02-23", "to_day": "2026-03-01"}
            )
        )
        daily = payload(
            await client.call_tool(
                "get_activity",
                {"from_day": "2026-02-28", "to_day": "2026-03-01", "include_daily": True},
            )
        )

    assert week["paid_purchases"] == 2
    assert week["purchase_revenue"] == ["10.00 EUR"]
    assert week["leads_created"] == 1
    assert week["days"] is None
    assert [day["paid_purchases"] for day in daily["days"]] == [1, 1]


# ----------------------------------------------------------- Aprobacion ----


async def test_approves_a_pending_professional_in_the_token_owners_name(world: World) -> None:
    admin = world.add_user(role=UserRole.ADMIN)
    professional = world.add_professional(
        business_name="Reformas Sol",
        verification_status=VerificationStatus.PENDING,
        submitted_at=NOW - timedelta(days=1),
    )

    async with Client(server_for(world, admin=admin)) as client:
        result = await client.call_tool(
            "approve_professional", {"professional_id": str(professional.id)}
        )

    assert payload(result)["verification_status"] == "approved"
    stored = world.professionals.items[professional.id]
    assert stored.verification_status is VerificationStatus.APPROVED
    assert [event.actor_user_id for event in world.professionals.events] == [admin.id]


async def test_cannot_approve_without_an_authenticated_admin(world: World) -> None:
    professional = world.add_professional(
        verification_status=VerificationStatus.PENDING, submitted_at=NOW
    )

    async with Client(server_for(world, admin=None)) as client:
        result = await client.call_tool(
            "approve_professional", {"professional_id": str(professional.id)}
        )

    assert result.is_error
    stored = world.professionals.items[professional.id]
    assert stored.verification_status is VerificationStatus.PENDING


async def test_approving_a_professional_not_in_review_fails(world: World) -> None:
    admin = world.add_user(role=UserRole.ADMIN)
    professional = world.add_professional(verification_status=VerificationStatus.INCOMPLETE)

    async with Client(server_for(world, admin=admin)) as client:
        result = await client.call_tool(
            "approve_professional", {"professional_id": str(professional.id)}
        )

    assert result.is_error
    stored = world.professionals.items[professional.id]
    assert stored.verification_status is VerificationStatus.INCOMPLETE
