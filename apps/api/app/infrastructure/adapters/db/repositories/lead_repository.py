"""Repositorio de leads sobre PostGIS."""

from __future__ import annotations

from datetime import datetime
from uuid import UUID

from sqlalchemy import Select, String, case, cast, exists, func, literal, or_, select, tuple_
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.application.ports import (
    AdminLeadFilters,
    DailyCount,
    LeadDashboardCounts,
    LeadRepositoryPort,
    LeadSearchFilters,
    LeadSearchRow,
    OpenLeadPrice,
)
from app.domain.exceptions import LeadNotFoundError
from app.domain.models import EXPLORER_STATUSES, Lead, LeadSource, LeadStatus, PurchaseStatus
from app.domain.models.lead import CLIENT_NOTICE_DELAY
from app.domain.value_objects import Money
from app.infrastructure.adapters.db.aggregates import daily_counts
from app.infrastructure.adapters.db.mappers import apply_lead, lead_to_domain, to_geography
from app.infrastructure.adapters.db.models import (
    LeadConsentRow,
    LeadPhotoRow,
    LeadPurchaseRow,
    LeadRow,
    LeadServiceRow,
    OutboundEmailRow,
)

# Relaciones que el mapeo a dominio lee siempre; cargarlas de antemano evita la carga
# perezosa, que en async falla con MissingGreenlet.
_LEAD_RELATIONS = (
    selectinload(LeadRow.photos),
    selectinload(LeadRow.consents),
    selectinload(LeadRow.services),
)


class SqlAlchemyLeadRepository(LeadRepositoryPort):
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    # ------------------------------ Escritura ----------------------------

    async def add(self, lead: Lead) -> Lead:
        row = LeadRow(id=lead.id)
        apply_lead(row, lead)
        row.photos = [
            LeadPhotoRow(
                lead_id=lead.id,
                storage_key=photo.storage_key,
                sort_order=photo.sort_order,
            )
            for photo in lead.photos
        ]
        # Se asigna siempre, aunque este vacia: deja la coleccion en estado cargado
        # y evita una carga perezosa (imposible en contexto async) si alguien lee
        # este mismo objeto despues desde la sesion.
        row.consents = (
            [
                LeadConsentRow(
                    lead_id=lead.id,
                    policy_version=lead.consent.policy_version,
                    ip_address=lead.consent.ip_address,
                    user_agent=lead.consent.user_agent,
                    max_recipients=lead.consent.max_recipients,
                    accepted_at=lead.consent.accepted_at,
                    external_channel=lead.consent.channel,
                    external_campaign_reference=lead.consent.campaign_reference,
                    allows_public_preview=lead.consent.allows_public_preview,
                )
            ]
            if lead.consent is not None
            else []
        )
        row.services = [
            LeadServiceRow(lead_id=lead.id, service_id=service_id, sort_order=index)
            for index, service_id in enumerate(lead.service_ids)
        ]
        self._session.add(row)
        await self._session.flush()
        # Se devuelve la entidad recibida: la fila acaba de escribirse y su columna
        # geografica todavia contiene el WKT sin convertir a WKB.
        return lead

    async def update(self, lead: Lead) -> Lead:
        row = await self._load_row(lead.id)
        if row is None:
            raise LeadNotFoundError()
        apply_lead(row, lead)
        await self._session.flush()
        return lead

    # ------------------------------ Lectura ------------------------------

    async def get(self, lead_id: UUID) -> Lead | None:
        row = await self._load_row(lead_id)
        return lead_to_domain(row) if row is not None else None

    async def _load_row(self, lead_id: UUID) -> LeadRow | None:
        """Carga la fila con sus relaciones resueltas.

        Se usa `select(...).populate_existing()` en vez de `session.get(...)` porque
        `get` devuelve la instancia ya presente en la sesion sin aplicar los
        `selectinload`, y leer una relacion no cargada en async falla con
        MissingGreenlet.
        """
        stmt = (
            select(LeadRow)
            .where(LeadRow.id == lead_id)
            .options(*_LEAD_RELATIONS)
            .execution_options(populate_existing=True)
        )
        return (await self._session.execute(stmt)).scalar_one_or_none()

    async def get_for_update(self, lead_id: UUID) -> Lead | None:
        """Bloquea la fila del lead hasta el final de la transaccion.

        `with_for_update` es lo que serializa las compras concurrentes; sin el, dos
        profesionales podrian leer el mismo recuento de plazas libres y superar el
        cap. Las relaciones se cargan aparte porque Postgres no admite FOR UPDATE
        junto a los OUTER JOIN que generaria un eager load.
        """
        stmt = select(LeadRow).where(LeadRow.id == lead_id).with_for_update()
        row = (await self._session.execute(stmt)).scalar_one_or_none()
        if row is None:
            return None
        await self._session.refresh(row, ["photos", "consents", "services"])
        return lead_to_domain(row)

    # ------------------------------ Busqueda -----------------------------

    def _base_query(self, filters: LeadSearchFilters) -> Select[tuple[LeadRow]]:
        stmt = select(LeadRow).where(LeadRow.status.in_(EXPLORER_STATUSES))

        if filters.category_ids:
            stmt = stmt.where(LeadRow.category_id.in_(filters.category_ids))
        if filters.province:
            stmt = stmt.where(LeadRow.province == filters.province)
        if filters.open_only:
            stmt = stmt.where(LeadRow.status == LeadStatus.PUBLISHED)
        if filters.created_from is not None:
            stmt = stmt.where(LeadRow.created_at >= filters.created_from)
        if filters.created_before is not None:
            stmt = stmt.where(LeadRow.created_at < filters.created_before)
        if filters.exclude_purchased_by is not None:
            stmt = stmt.where(
                ~exists().where(
                    LeadPurchaseRow.lead_id == LeadRow.id,
                    LeadPurchaseRow.professional_id == filters.exclude_purchased_by,
                    LeadPurchaseRow.status == PurchaseStatus.PAID,
                )
            )
        if filters.restricted_category_ids:
            chose_services = exists().where(LeadServiceRow.lead_id == LeadRow.id)
            offers_one = exists().where(
                LeadServiceRow.lead_id == LeadRow.id,
                LeadServiceRow.service_id.in_(filters.service_ids),
            )
            stmt = stmt.where(
                or_(
                    LeadRow.category_id.not_in(filters.restricted_category_ids),
                    ~chose_services,
                    offers_one,
                )
            )
        if filters.center is not None and filters.radius_km is not None:
            # ST_DWithin sobre geography usa metros y aprovecha el indice GIST.
            stmt = stmt.where(
                func.ST_DWithin(
                    LeadRow.location,
                    to_geography(filters.center),
                    filters.radius_km * 1000,
                )
            )
        return stmt

    async def search(
        self, filters: LeadSearchFilters, *, requester_professional_id: UUID | None = None
    ) -> list[LeadSearchRow]:
        distance = (
            func.ST_Distance(LeadRow.location, to_geography(filters.center))
            if filters.center is not None
            else None
        )

        stmt = (
            self._base_query(filters)
            .options(*_LEAD_RELATIONS)
            # Los cerrados se ven, pero despues de los que aun se pueden comprar.
            .order_by(
                (LeadRow.status == LeadStatus.EXHAUSTED).asc(),
                LeadRow.created_at.desc(),
                LeadRow.id.desc(),
            )
            .limit(filters.limit)
            .offset(filters.offset)
        )
        if distance is not None:
            stmt = stmt.add_columns(distance.label("distance_m"))

        result = await self._session.execute(stmt)
        rows = result.all()

        lead_rows = [row[0] for row in rows]
        purchased_ids = await self._purchased_lead_ids(
            [row.id for row in lead_rows], requester_professional_id
        )

        search_rows: list[LeadSearchRow] = []
        for record in rows:
            lead_row = record[0]
            distance_km = (
                round(record[1] / 1000, 1)
                if distance is not None and record[1] is not None
                else None
            )
            search_rows.append(
                LeadSearchRow(
                    lead=lead_to_domain(lead_row),
                    distance_km=distance_km,
                    purchased_by_requester=lead_row.id in purchased_ids,
                )
            )
        return search_rows

    async def count(self, filters: LeadSearchFilters) -> int:
        stmt = self._base_query(filters).with_only_columns(func.count(LeadRow.id))
        return (await self._session.execute(stmt)).scalar_one()

    async def search_admin(self, filters: AdminLeadFilters) -> list[Lead]:
        stmt = select(LeadRow).options(*_LEAD_RELATIONS)
        if filters.category_id is not None:
            stmt = stmt.where(LeadRow.category_id == filters.category_id)
        if filters.status is not None:
            stmt = stmt.where(LeadRow.status == filters.status)
        if filters.source is not None:
            stmt = stmt.where(LeadRow.source == filters.source)
        stmt = stmt.order_by(LeadRow.created_at.desc()).limit(filters.limit).offset(filters.offset)
        rows = (await self._session.execute(stmt)).scalars().all()
        return [lead_to_domain(row) for row in rows]

    async def count_admin(self, filters: AdminLeadFilters) -> int:
        stmt = select(func.count(LeadRow.id))
        if filters.category_id is not None:
            stmt = stmt.where(LeadRow.category_id == filters.category_id)
        if filters.status is not None:
            stmt = stmt.where(LeadRow.status == filters.status)
        if filters.source is not None:
            stmt = stmt.where(LeadRow.source == filters.source)
        return (await self._session.execute(stmt)).scalar_one()

    async def daily_created(self, *, start: datetime, end: datetime, tz: str) -> list[DailyCount]:
        return await daily_counts(self._session, at=LeadRow.created_at, start=start, end=end, tz=tz)

    async def list_awaiting_client_notice(
        self,
        *,
        published_until: datetime,
        notice_kind: str,
        limit: int,
        after: tuple[datetime, UUID] | None = None,
    ) -> list[tuple[datetime, UUID]]:
        paid = exists().where(
            LeadPurchaseRow.lead_id == LeadRow.id,
            LeadPurchaseRow.status == PurchaseStatus.PAID,
            LeadPurchaseRow.paid_at - LeadRow.published_at < CLIENT_NOTICE_DELAY,
        )
        # La clave del aviso es el id del lead en texto (`str(UUID)`), igual que el
        # `uuid::text` de Postgres: minusculas y con guiones.
        noticed = exists().where(
            OutboundEmailRow.kind == notice_kind,
            OutboundEmailRow.business_key == cast(LeadRow.id, String),
        )
        stmt = (
            select(LeadRow.published_at, LeadRow.id)
            .where(
                LeadRow.published_at <= published_until,
                LeadRow.client_email.is_not(None),
                paid,
                ~noticed,
            )
            .order_by(LeadRow.published_at, LeadRow.id)
            .limit(limit)
        )
        if after is not None:
            published_at, lead_id = after
            stmt = stmt.where(
                tuple_(LeadRow.published_at, LeadRow.id)
                > tuple_(literal(published_at), literal(lead_id))
            )
        return [
            (published_at, lead_id)
            for published_at, lead_id in (await self._session.execute(stmt)).tuples()
            if published_at is not None
        ]

    async def open_prices(self) -> list[OpenLeadPrice]:
        stmt = (
            select(
                LeadRow.category_id,
                LeadRow.price_override_cents,
                LeadRow.price_override_currency,
            )
            .where(
                LeadRow.status == LeadStatus.PUBLISHED,
                LeadRow.purchases_count < LeadRow.max_purchases,
            )
            .distinct()
        )
        return [
            OpenLeadPrice(
                category_id=category_id,
                price_override=(
                    Money(cents, currency) if cents is not None and currency is not None else None
                ),
            )
            for category_id, cents, currency in (await self._session.execute(stmt)).all()
        ]

    async def dashboard_counts(self) -> LeadDashboardCounts:
        stmt = select(
            func.count(LeadRow.id),
            func.sum(case((LeadRow.status == LeadStatus.PUBLISHED, 1), else_=0)),
            func.sum(case((LeadRow.status == LeadStatus.EXHAUSTED, 1), else_=0)),
            func.sum(case((LeadRow.status == LeadStatus.DISABLED, 1), else_=0)),
            func.sum(case((LeadRow.source == LeadSource.ORGANIC, 1), else_=0)),
            func.sum(case((LeadRow.source == LeadSource.ADMIN, 1), else_=0)),
        )
        row = (await self._session.execute(stmt)).one()
        return LeadDashboardCounts(
            total=int(row[0] or 0),
            published=int(row[1] or 0),
            exhausted=int(row[2] or 0),
            disabled=int(row[3] or 0),
            organic=int(row[4] or 0),
            admin=int(row[5] or 0),
        )

    async def _purchased_lead_ids(
        self, lead_ids: list[UUID], professional_id: UUID | None
    ) -> set[UUID]:
        """Marca de una sola consulta cuales de los leads listados ya compro."""
        if professional_id is None or not lead_ids:
            return set()
        stmt = select(LeadPurchaseRow.lead_id).where(
            LeadPurchaseRow.professional_id == professional_id,
            LeadPurchaseRow.lead_id.in_(lead_ids),
            LeadPurchaseRow.status == PurchaseStatus.PAID,
        )
        return set((await self._session.execute(stmt)).scalars().all())
