"""Servidor MCP de solo lectura: herramientas contra los casos de uso con fakes."""

from __future__ import annotations

import json
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import timedelta
from typing import Any

from mcp import Client
from mcp.types import CallToolResult

from app.application.use_cases import GetAdminMetrics, ListAdminProfessionals
from app.domain.models import PurchaseStatus, VerificationStatus
from app.domain.value_objects import Money, TaxId
from app.infrastructure.mcp.server import AdminQueries, build_mcp_server
from tests.conftest import World
from tests.factories import NOW, make_lead, make_purchase


@dataclass
class WorldQueries:
    admin_professionals: ListAdminProfessionals
    admin_metrics: GetAdminMetrics


def server_for(world: World) -> Any:
    @asynccontextmanager
    async def open_queries() -> AsyncIterator[AdminQueries]:
        yield WorldQueries(world.list_admin_professionals, world.admin_metrics)

    return build_mcp_server(open_queries)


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


async def test_every_tool_is_declared_read_only(world: World) -> None:
    async with Client(server_for(world)) as client:
        tools = (await client.list_tools()).tools

    assert {tool.name for tool in tools} == {
        "count_pending_professionals",
        "list_pending_professionals",
        "get_marketplace_summary",
    }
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
