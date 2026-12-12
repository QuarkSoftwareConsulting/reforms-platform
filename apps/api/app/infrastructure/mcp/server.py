"""Servidor MCP de solo lectura para el panel de administracion.

Es otro adaptador de entrada, como el API HTTP: cada herramienta llama a un caso de uso
que ya existe y no anade reglas. Lo que devuelve sale de la plataforma hacia el
proveedor del chat (Anthropic, OpenAI, Google...), asi que cada salida es una
lista blanca: nada de telefono, NIF, razon social, documentos ni datos del cliente.
"""

from __future__ import annotations

from collections.abc import AsyncIterator, Callable
from contextlib import AbstractAsyncContextManager, asynccontextmanager
from datetime import datetime
from typing import Annotated, Protocol
from uuid import UUID

import structlog
from fastapi import FastAPI
from mcp.server.mcpserver import MCPServer
from mcp.types import ToolAnnotations
from pydantic import BaseModel, Field

from app.application.use_cases import GetAdminMetrics, ListAdminProfessionals
from app.domain.models import VerificationStatus
from app.domain.value_objects import Money
from app.infrastructure.api.dependencies import Infrastructure, RequestContainer

logger = structlog.get_logger(__name__)

# Lo que ve el modelo en el chat: deja claro que no puede cambiar nada.
INSTRUCTIONS = (
    "Herramientas de consulta del panel de administracion de Reforma Hub, un marketplace "
    "pay-per-lead de oficios en la Comunidad de Madrid. Son de solo lectura: no aprueban, "
    "rechazan ni modifican nada. Para actuar, el administrador usa el panel web."
)
LIST_MAX = 50
CATEGORY_LOCALE = "es"

READ_ONLY = ToolAnnotations(
    readOnlyHint=True, destructiveHint=False, idempotentHint=True, openWorldHint=False
)


class AdminQueries(Protocol):
    """Los casos de uso que necesitan las herramientas. `RequestContainer` lo cumple."""

    @property
    def admin_professionals(self) -> ListAdminProfessionals: ...

    @property
    def admin_metrics(self) -> GetAdminMetrics: ...


QueriesFactory = Callable[[], AbstractAsyncContextManager[AdminQueries]]


class PendingCount(BaseModel):
    pending: int = Field(description="Profesionales con el alta enviada y sin revisar")


class PendingProfessional(BaseModel):
    id: UUID
    business_name: str = Field(description="Nombre comercial")
    city: str | None
    trades: list[str] = Field(description="Oficios que declara")
    submitted_at: datetime | None = Field(description="Cuando envio el alta (UTC)")


class PendingProfessionalList(BaseModel):
    total: int = Field(description="Total en la cola, aunque la lista venga recortada")
    items: list[PendingProfessional] = Field(description="Lo mas antiguo primero")


class MarketplaceSummary(BaseModel):
    leads_total: int
    leads_published: int = Field(description="Solicitudes con plazas a la venta")
    leads_exhausted: int = Field(description="Solicitudes con todas las plazas vendidas")
    leads_disabled: int
    professionals_total: int
    active_accounts: int = Field(description="Profesionales con la recarga mensual al dia")
    paid_purchases: int = Field(description="Contactos vendidos")
    leads_with_sales: int = Field(description="Solicitudes con al menos una venta")
    purchase_revenue: list[str] = Field(description="Ingresos por contactos, por moneda")
    topup_revenue: list[str] = Field(description="Ingresos por recargas, por moneda")


def _amounts(by_currency: dict[str, int]) -> list[str]:
    return [str(Money(cents, currency)) for currency, cents in sorted(by_currency.items())]


def build_mcp_server(open_queries: QueriesFactory) -> MCPServer:
    server = MCPServer(name="reforma-hub-admin", instructions=INSTRUCTIONS)

    @server.tool(annotations=READ_ONLY)
    async def count_pending_professionals() -> PendingCount:
        """Cuantos profesionales esperan que un administrador revise su alta."""
        async with open_queries() as queries:
            result = await queries.admin_professionals.execute(
                query=None, limit=1, offset=0, verification_status=VerificationStatus.PENDING
            )
        logger.info("mcp_tool", tool="count_pending_professionals")
        return PendingCount(pending=result.total)

    @server.tool(annotations=READ_ONLY)
    async def list_pending_professionals(
        limit: Annotated[int, Field(ge=1, le=LIST_MAX)] = 10,
    ) -> PendingProfessionalList:
        """Cola de altas pendientes de revisar, lo mas antiguo primero.

        Solo datos de directorio (nombre comercial, ciudad, oficios, fecha). Para ver
        documentos o aprobar, el administrador abre el expediente en el panel web.
        """
        async with open_queries() as queries:
            result = await queries.admin_professionals.execute(
                query=None,
                limit=limit,
                offset=0,
                verification_status=VerificationStatus.PENDING,
            )
        logger.info("mcp_tool", tool="list_pending_professionals", returned=len(result.items))
        return PendingProfessionalList(
            total=result.total,
            items=[
                PendingProfessional(
                    id=item.professional.id,
                    business_name=item.professional.business_name,
                    city=item.professional.city,
                    trades=[category.name(CATEGORY_LOCALE) for category in item.categories],
                    submitted_at=item.professional.submitted_at,
                )
                for item in result.items
            ],
        )

    @server.tool(annotations=READ_ONLY)
    async def get_marketplace_summary() -> MarketplaceSummary:
        """Cifras acumuladas del marketplace: solicitudes, profesionales, ventas e ingresos."""
        async with open_queries() as queries:
            metrics = await queries.admin_metrics.execute()
        logger.info("mcp_tool", tool="get_marketplace_summary")
        return MarketplaceSummary(
            leads_total=metrics.leads_total,
            leads_published=metrics.leads_published,
            leads_exhausted=metrics.leads_exhausted,
            leads_disabled=metrics.leads_disabled,
            professionals_total=metrics.professionals_total,
            active_accounts=metrics.active_accounts,
            paid_purchases=metrics.paid_purchases,
            leads_with_sales=metrics.paid_leads,
            purchase_revenue=_amounts(metrics.revenue_by_currency),
            topup_revenue=_amounts(metrics.topup_revenue_by_currency),
        )

    return server


def container_queries(app: FastAPI) -> QueriesFactory:
    """Una sesion de BD por llamada a herramienta, como una peticion HTTP."""

    @asynccontextmanager
    async def open_queries() -> AsyncIterator[AdminQueries]:
        # Se lee al llamar, no al montar: la infraestructura nace en el lifespan.
        infra: Infrastructure = app.state.infrastructure
        async with infra.session_factory() as session:
            yield RequestContainer.build(infra, session)

    return open_queries
