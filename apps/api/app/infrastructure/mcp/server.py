"""Servidor MCP del panel de administracion.

Es otro adaptador de entrada, como el API HTTP: cada herramienta llama a un caso de uso
que ya existe y no anade reglas. Lo que devuelve sale de la plataforma hacia el
proveedor del chat (Anthropic, OpenAI, Google...), asi que cada salida es una
lista blanca: nada de telefono, NIF, razon social, documentos ni datos del cliente, y
el email de un usuario solo enmascarado.

Todo es de consulta salvo `approve_professional`, que firma con el admin dueno del
token de acceso de la peticion (`auth.py`).
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import AsyncIterator, Callable
from contextlib import AbstractAsyncContextManager, asynccontextmanager
from datetime import date, datetime
from typing import Annotated, Protocol
from uuid import UUID

import structlog
from fastapi import FastAPI
from mcp.server.mcpserver import MCPServer
from mcp.types import ToolAnnotations
from pydantic import BaseModel, Field

from app.application.ports import (
    AdminLeadFilters,
    AdminUserFilters,
    CategoryRepositoryPort,
)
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
from app.domain.models import LeadSource, LeadStatus, User, UserRole, VerificationStatus
from app.domain.value_objects import Money
from app.infrastructure.api.dependencies import Infrastructure, RequestContainer

logger = structlog.get_logger(__name__)

INSTRUCTIONS = (
    "Herramientas del panel de administracion de Reforma Hub, un marketplace pay-per-lead "
    "de oficios en la Comunidad de Madrid. Los clientes publican solicitudes (leads) sin "
    "cuenta; los usuarios son profesionales y administradores. Todo es de consulta salvo "
    "approve_professional: confirma con el administrador antes de usarla. Para rechazar "
    "altas, cambiar precios o roles, el administrador usa el panel web."
)
LIST_MAX = 50
CATEGORY_LOCALE = "es"

READ_ONLY = ToolAnnotations(
    readOnlyHint=True, destructiveHint=False, idempotentHint=True, openWorldHint=False
)
# Aprobar cambia el estado del alta, pero no borra nada y repetirlo falla sin efecto.
APPROVAL = ToolAnnotations(
    readOnlyHint=False, destructiveHint=False, idempotentHint=False, openWorldHint=False
)

Limit = Annotated[int, Field(ge=1, le=LIST_MAX)]
Offset = Annotated[int, Field(ge=0)]
Day = Annotated[date | None, Field(description="Dia en hora de Madrid, formato AAAA-MM-DD")]


class AdminQueries(Protocol):
    """Lo que necesitan las herramientas. `RequestContainer` lo cumple."""

    @property
    def categories(self) -> CategoryRepositoryPort: ...

    @property
    def admin_professionals(self) -> ListAdminProfessionals: ...

    @property
    def admin_metrics(self) -> GetAdminMetrics: ...

    @property
    def metrics_timeseries(self) -> GetMetricsTimeseries: ...

    @property
    def admin_leads(self) -> ListAdminLeads: ...

    @property
    def admin_users(self) -> ListAdminUsers: ...

    @property
    def admin_user_counts(self) -> CountAdminUsers: ...

    @property
    def list_categories(self) -> ListCategories: ...

    @property
    def approve_professional(self) -> ApproveProfessional: ...


QueriesFactory = Callable[[], AbstractAsyncContextManager[AdminQueries]]
CurrentAdmin = Callable[[], User | None]


# --------------------------------------------------------------- Salidas ----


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


class ApprovedProfessional(BaseModel):
    id: UUID
    business_name: str
    verification_status: VerificationStatus


class MarketplaceSummary(BaseModel):
    leads_total: int
    leads_published: int = Field(description="Solicitudes con plazas a la venta")
    leads_exhausted: int = Field(description="Solicitudes con todas las plazas vendidas")
    leads_disabled: int
    leads_organic: int = Field(description="Publicadas por el cliente desde la web")
    leads_admin: int = Field(description="Introducidas por el admin (campanas)")
    professionals_total: int
    active_accounts: int = Field(description="Profesionales con la recarga mensual al dia")
    paid_purchases: int = Field(description="Contactos vendidos")
    leads_with_sales: int = Field(description="Solicitudes con al menos una venta")
    coverage_rate: float = Field(description="Fraccion de solicitudes con al menos una venta")
    purchase_revenue: list[str] = Field(description="Ingresos por contactos, por moneda")
    topup_revenue: list[str] = Field(description="Ingresos por recargas, por moneda")


class ActivityDay(BaseModel):
    day: date
    leads_created: int
    paid_purchases: int
    purchase_revenue: list[str]
    topups: int
    topup_revenue: list[str]


class Activity(BaseModel):
    start: date
    end: date
    timezone: str
    leads_created: int = Field(description="Solicitudes publicadas en el rango")
    paid_purchases: int = Field(description="Contactos vendidos en el rango")
    purchase_revenue: list[str]
    topups: int = Field(description="Recargas mensuales cobradas en el rango")
    topup_revenue: list[str]
    days: list[ActivityDay] | None = Field(
        description="Un punto por dia; solo si se pidio con include_daily"
    )


class Trade(BaseModel):
    slug: str
    name: str


class LeadItem(BaseModel):
    id: UUID
    trade: str
    city: str
    status: LeadStatus
    source: LeadSource
    price: str
    purchases: int = Field(description="Plazas vendidas o reservadas")
    max_purchases: int
    published_at: datetime


class LeadList(BaseModel):
    total: int = Field(description="Solicitudes que cumplen los filtros")
    items: list[LeadItem] = Field(description="Lo mas reciente primero")


class UserCount(BaseModel):
    total: int
    professionals: int
    admins: int


class UserItem(BaseModel):
    id: UUID
    role: UserRole
    email: str = Field(description="Enmascarado: solo sirve para reconocerlo")
    created_at: datetime
    business_name: str | None = Field(description="Nombre comercial, si es profesional")
    verification_status: VerificationStatus | None
    account_active: bool = Field(description="Recarga mensual al dia")


class UserList(BaseModel):
    total: int
    items: list[UserItem] = Field(description="Lo mas reciente primero")


def _amounts(by_currency: dict[str, int]) -> list[str]:
    return [str(Money(cents, currency)) for currency, cents in sorted(by_currency.items())]


# ----------------------------------------------------------- Herramientas ----


def build_mcp_server(open_queries: QueriesFactory, *, current_admin: CurrentAdmin) -> MCPServer:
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
    async def list_pending_professionals(limit: Limit = 10) -> PendingProfessionalList:
        """Cola de altas pendientes de revisar, lo mas antiguo primero.

        Solo datos de directorio (nombre comercial, ciudad, oficios, fecha). Para ver
        documentos, el administrador abre el expediente en el panel web.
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
        """Cifras acumuladas desde el inicio: solicitudes, profesionales, ventas e ingresos.

        Para un periodo concreto usa get_activity.
        """
        async with open_queries() as queries:
            metrics = await queries.admin_metrics.execute()
        logger.info("mcp_tool", tool="get_marketplace_summary")
        return MarketplaceSummary(
            leads_total=metrics.leads_total,
            leads_published=metrics.leads_published,
            leads_exhausted=metrics.leads_exhausted,
            leads_disabled=metrics.leads_disabled,
            leads_organic=metrics.leads_organic,
            leads_admin=metrics.leads_admin,
            professionals_total=metrics.professionals_total,
            active_accounts=metrics.active_accounts,
            paid_purchases=metrics.paid_purchases,
            leads_with_sales=metrics.paid_leads,
            coverage_rate=round(metrics.coverage_rate, 4),
            purchase_revenue=_amounts(metrics.revenue_by_currency),
            topup_revenue=_amounts(metrics.topup_revenue_by_currency),
        )

    @server.tool(annotations=READ_ONLY)
    async def get_activity(
        from_day: Day = None, to_day: Day = None, include_daily: bool = False
    ) -> Activity:
        """Actividad de un periodo, como el Resumen del panel: solicitudes, ventas, recargas.

        Ambos dias incluidos, en hora de Madrid. Sin fechas, los ultimos 30 dias; maximo
        366. Con include_daily=true devuelve ademas un punto por dia.
        """
        async with open_queries() as queries:
            series = await queries.metrics_timeseries.execute(start=from_day, end=to_day)
        revenue: dict[str, int] = defaultdict(int)
        topup_revenue: dict[str, int] = defaultdict(int)
        for point in series.points:
            for currency, cents in point.revenue_by_currency.items():
                revenue[currency] += cents
            for currency, cents in point.topup_revenue_by_currency.items():
                topup_revenue[currency] += cents
        logger.info("mcp_tool", tool="get_activity", days=len(series.points))
        return Activity(
            start=series.start,
            end=series.end,
            timezone=series.timezone,
            leads_created=sum(point.leads_created for point in series.points),
            paid_purchases=sum(point.paid_purchases for point in series.points),
            purchase_revenue=_amounts(revenue),
            topups=sum(point.topups for point in series.points),
            topup_revenue=_amounts(topup_revenue),
            days=(
                [
                    ActivityDay(
                        day=point.day,
                        leads_created=point.leads_created,
                        paid_purchases=point.paid_purchases,
                        purchase_revenue=_amounts(point.revenue_by_currency),
                        topups=point.topups,
                        topup_revenue=_amounts(point.topup_revenue_by_currency),
                    )
                    for point in series.points
                ]
                if include_daily
                else None
            ),
        )

    @server.tool(annotations=READ_ONLY)
    async def list_trades() -> list[Trade]:
        """Oficios activos del catalogo. El slug sirve para filtrar search_leads."""
        async with open_queries() as queries:
            categories = await queries.list_categories.execute()
        logger.info("mcp_tool", tool="list_trades")
        return [Trade(slug=c.slug, name=c.name(CATEGORY_LOCALE)) for c in categories]

    @server.tool(annotations=READ_ONLY)
    async def search_leads(
        status: LeadStatus | None = None,
        source: LeadSource | None = None,
        trade: Annotated[str | None, Field(description="Slug del oficio (list_trades)")] = None,
        limit: Limit = 10,
        offset: Offset = 0,
    ) -> LeadList:
        """Cuenta y lista solicitudes con filtros. `total` es el numero que cumple los filtros.

        Sin datos del cliente ni el texto de la solicitud: solo oficio, ciudad, estado,
        origen, precio y plazas vendidas.
        """
        async with open_queries() as queries:
            category_id: UUID | None = None
            if trade is not None:
                category = await queries.categories.get_by_slug(trade.strip().lower())
                if category is None:
                    raise ValueError(f"Oficio desconocido: {trade!r}. Consulta list_trades.")
                category_id = category.id
            result = await queries.admin_leads.execute(
                AdminLeadFilters(
                    category_id=category_id,
                    status=status,
                    source=source,
                    limit=limit,
                    offset=offset,
                )
            )
        logger.info("mcp_tool", tool="search_leads", returned=len(result.items))
        return LeadList(
            total=result.total,
            items=[
                LeadItem(
                    id=item.lead.id,
                    trade=item.category.name(CATEGORY_LOCALE),
                    city=item.lead.city,
                    status=item.status,
                    source=item.source,
                    price=str(item.price),
                    purchases=item.purchases_count,
                    max_purchases=item.max_purchases,
                    published_at=item.published_at,
                )
                for item in result.items
            ],
        )

    @server.tool(annotations=READ_ONLY)
    async def count_users(
        from_day: Day = None,
        to_day: Day = None,
        verification_status: VerificationStatus | None = None,
    ) -> UserCount:
        """Cuantos usuarios hay, por rol. Con fechas, solo los dados de alta en ese rango.

        Los clientes no tienen cuenta (publican sin registrarse): no cuentan aqui; para
        ellos usa search_leads o get_activity. verification_status filtra profesionales
        por estado del alta.
        """
        async with open_queries() as queries:
            counts = await queries.admin_user_counts.execute(
                from_day=from_day, to_day=to_day, verification_status=verification_status
            )
        logger.info("mcp_tool", tool="count_users")
        return UserCount(
            total=counts.total, professionals=counts.professionals, admins=counts.admins
        )

    @server.tool(annotations=READ_ONLY)
    async def search_users(
        query: Annotated[
            str | None, Field(description="Texto en email, nombre o nombre comercial")
        ] = None,
        role: UserRole | None = None,
        verification_status: VerificationStatus | None = None,
        limit: Limit = 10,
        offset: Offset = 0,
    ) -> UserList:
        """Busca usuarios (profesionales y administradores), lo mas reciente primero.

        El email sale enmascarado y no hay telefono, NIF ni documentos: para eso, el
        expediente en el panel web.
        """
        async with open_queries() as queries:
            result = await queries.admin_users.execute(
                AdminUserFilters(
                    query=query,
                    role=role,
                    verification_status=verification_status,
                    limit=limit,
                    offset=offset,
                )
            )
        logger.info("mcp_tool", tool="search_users", returned=len(result.items))
        return UserList(
            total=result.total,
            items=[
                UserItem(
                    id=item.user.id,
                    role=item.user.role,
                    email=item.user.email.masked,
                    created_at=item.user.created_at,
                    business_name=item.professional.business_name if item.professional else None,
                    verification_status=(
                        item.professional.verification_status if item.professional else None
                    ),
                    account_active=item.account_active,
                )
                for item in result.items
            ],
        )

    @server.tool(annotations=APPROVAL)
    async def approve_professional(professional_id: UUID) -> ApprovedProfessional:
        """Aprueba el alta de un profesional en revision: podra comprar contactos.

        Pide confirmacion al administrador antes de llamarla. Solo para altas en
        estado pending (list_pending_professionals). Rechazar se hace en el panel web:
        reembolsa el primer cobro.
        """
        # El token ya se valido (y el rol en la BD) al entrar la peticion.
        admin = current_admin()
        if admin is None or not admin.is_admin:
            raise PermissionError("La peticion no viene de un administrador autenticado")
        async with open_queries() as queries:
            professional = await queries.approve_professional.execute(
                professional_id=professional_id, admin_user_id=admin.id
            )
        logger.info(
            "mcp_tool",
            tool="approve_professional",
            professional_id=str(professional.id),
            admin_user_id=str(admin.id),
        )
        return ApprovedProfessional(
            id=professional.id,
            business_name=professional.business_name,
            verification_status=professional.verification_status,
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
