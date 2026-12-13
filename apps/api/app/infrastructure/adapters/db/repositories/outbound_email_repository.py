"""Cola de correos sobre Postgres."""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.application.ports import OutboundEmailRepositoryPort
from app.domain.models import OutboundEmail, OutboundEmailStatus
from app.domain.value_objects import Email
from app.infrastructure.adapters.db.models import OutboundEmailRow


def _to_domain(row: OutboundEmailRow) -> OutboundEmail:
    return OutboundEmail(
        id=row.id,
        kind=row.kind,
        business_key=row.business_key,
        recipient=Email(row.recipient),
        subject=row.subject,
        text_body=row.text_body,
        html_body=row.html_body,
        created_at=row.created_at,
        status=row.status,
        attempts=row.attempts,
        next_attempt_at=row.next_attempt_at,
        sent_at=row.sent_at,
        last_error=row.last_error,
        headers=dict(row.headers or {}),
    )


class SqlAlchemyOutboundEmailRepository(OutboundEmailRepositoryPort):
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def enqueue(self, email: OutboundEmail) -> bool:
        stmt = (
            insert(OutboundEmailRow)
            .values(
                id=email.id,
                kind=email.kind,
                business_key=email.business_key,
                recipient=email.recipient.value,
                subject=email.subject,
                text_body=email.text_body,
                html_body=email.html_body,
                status=email.status,
                attempts=email.attempts,
                next_attempt_at=email.next_attempt_at,
                sent_at=email.sent_at,
                last_error=email.last_error,
                created_at=email.created_at,
                headers=email.headers,
            )
            # Atomico frente a otra transaccion que encole lo mismo a la vez: un
            # "existe?" seguido de INSERT dejaria pasar a las dos.
            .on_conflict_do_nothing(
                index_elements=[OutboundEmailRow.kind, OutboundEmailRow.business_key]
            )
            .returning(OutboundEmailRow.id)
        )
        result = await self._session.execute(stmt)
        return result.scalar_one_or_none() is not None

    async def claim_next_due(self, *, now: datetime) -> OutboundEmail | None:
        stmt = (
            select(OutboundEmailRow)
            .where(
                OutboundEmailRow.status == OutboundEmailStatus.PENDING,
                OutboundEmailRow.next_attempt_at <= now,
            )
            .order_by(OutboundEmailRow.next_attempt_at, OutboundEmailRow.created_at)
            .limit(1)
            # SKIP LOCKED: otra ejecucion del job no espera por este correo ni lo
            # reenvia, pasa al siguiente. Sin el, las dos enviarian el mismo.
            .with_for_update(skip_locked=True)
            .execution_options(populate_existing=True)
        )
        row = (await self._session.execute(stmt)).scalar_one_or_none()
        return None if row is None else _to_domain(row)

    async def update(self, email: OutboundEmail) -> OutboundEmail:
        await self._session.execute(
            update(OutboundEmailRow)
            .where(OutboundEmailRow.id == email.id)
            .values(
                status=email.status,
                attempts=email.attempts,
                next_attempt_at=email.next_attempt_at,
                sent_at=email.sent_at,
                last_error=email.last_error,
            )
        )
        return email
