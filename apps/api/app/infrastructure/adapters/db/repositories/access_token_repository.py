"""Repositorio de tokens personales de acceso."""

from __future__ import annotations

from datetime import datetime
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.application.ports import AccessTokenRepositoryPort
from app.domain.exceptions import NotFoundError
from app.domain.models import PersonalAccessToken
from app.infrastructure.adapters.db.models import PersonalAccessTokenRow


def _to_domain(row: PersonalAccessTokenRow) -> PersonalAccessToken:
    return PersonalAccessToken(
        id=row.id,
        user_id=row.user_id,
        name=row.name,
        token_hash=row.token_hash,
        prefix=row.prefix,
        created_at=row.created_at,
        expires_at=row.expires_at,
        last_used_at=row.last_used_at,
        revoked_at=row.revoked_at,
    )


class SqlAlchemyAccessTokenRepository(AccessTokenRepositoryPort):
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def add(self, token: PersonalAccessToken) -> PersonalAccessToken:
        self._session.add(
            PersonalAccessTokenRow(
                id=token.id,
                user_id=token.user_id,
                name=token.name,
                token_hash=token.token_hash,
                prefix=token.prefix,
                created_at=token.created_at,
                expires_at=token.expires_at,
                last_used_at=token.last_used_at,
                revoked_at=token.revoked_at,
            )
        )
        await self._session.flush()
        return token

    async def update(self, token: PersonalAccessToken) -> PersonalAccessToken:
        # Solo cambian el uso y la revocacion: el hash, el dueno y la caducidad son fijos.
        row = await self._session.get(PersonalAccessTokenRow, token.id)
        if row is None:
            raise NotFoundError("Token de acceso no encontrado")
        row.last_used_at = token.last_used_at
        row.revoked_at = token.revoked_at
        await self._session.flush()
        return token

    async def get_by_hash(self, token_hash: str) -> PersonalAccessToken | None:
        stmt = select(PersonalAccessTokenRow).where(PersonalAccessTokenRow.token_hash == token_hash)
        row = (await self._session.execute(stmt)).scalar_one_or_none()
        return _to_domain(row) if row is not None else None

    async def get_for_user(self, token_id: UUID, user_id: UUID) -> PersonalAccessToken | None:
        stmt = select(PersonalAccessTokenRow).where(
            PersonalAccessTokenRow.id == token_id, PersonalAccessTokenRow.user_id == user_id
        )
        row = (await self._session.execute(stmt)).scalar_one_or_none()
        return _to_domain(row) if row is not None else None

    async def list_for_user(self, user_id: UUID) -> list[PersonalAccessToken]:
        stmt = (
            select(PersonalAccessTokenRow)
            .where(PersonalAccessTokenRow.user_id == user_id)
            .order_by(PersonalAccessTokenRow.created_at.desc(), PersonalAccessTokenRow.id)
        )
        return [_to_domain(row) for row in (await self._session.execute(stmt)).scalars()]

    async def count_active(self, user_id: UUID, *, now: datetime) -> int:
        stmt = select(func.count(PersonalAccessTokenRow.id)).where(
            PersonalAccessTokenRow.user_id == user_id,
            PersonalAccessTokenRow.revoked_at.is_(None),
            PersonalAccessTokenRow.expires_at > now,
        )
        return (await self._session.execute(stmt)).scalar_one()
