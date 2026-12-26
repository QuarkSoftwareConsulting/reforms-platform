"""Tokens personales de acceso: los emite el admin y los usa su cliente de chat (MCP)."""

from __future__ import annotations

from dataclasses import dataclass
from uuid import UUID

from app.application.dto import IssuedAccessToken
from app.application.ports import (
    AccessTokenRepositoryPort,
    ClockPort,
    IdGeneratorPort,
    SecretGeneratorPort,
    UnitOfWork,
    UserRepositoryPort,
)
from app.application.use_cases.feature_flags import IsFeatureEnabled
from app.domain.exceptions import (
    AccessTokenLimitError,
    AccessTokenNotFoundError,
    FeatureDisabledError,
    PermissionDeniedError,
    UserNotFoundError,
)
from app.domain.models import (
    ACCESS_TOKEN_PREFIX,
    AI_ASSISTANTS_FLAG,
    MAX_ACTIVE_ACCESS_TOKENS,
    PersonalAccessToken,
    User,
    hash_access_token,
)


@dataclass(slots=True)
class IssueAccessToken:
    """Crea un token para el admin que lo pide. El secreto sale solo en esta respuesta.

    Solo con la flag de asistentes encendida. Listar y revocar no la miran: con la flag
    apagada sigue siendo posible retirar un token emitido antes.
    """

    tokens: AccessTokenRepositoryPort
    users: UserRepositoryPort
    secrets: SecretGeneratorPort
    clock: ClockPort
    ids: IdGeneratorPort
    uow: UnitOfWork
    feature: IsFeatureEnabled

    async def execute(self, *, user_id: UUID, name: str, days: int) -> IssuedAccessToken:
        if not await self.feature.execute(AI_ASSISTANTS_FLAG):
            raise FeatureDisabledError()
        async with self.uow:
            # Bloquear al usuario serializa dos altas simultaneas: sin eso las dos
            # contarian 9 activos y quedarian 11.
            user = await self.users.get_for_update(user_id)
            if user is None:
                raise UserNotFoundError()
            if not user.is_admin:
                raise PermissionDeniedError("Solo un administrador conecta un asistente")
            now = self.clock.now()
            if await self.tokens.count_active(user_id, now=now) >= MAX_ACTIVE_ACCESS_TOKENS:
                raise AccessTokenLimitError(max=MAX_ACTIVE_ACCESS_TOKENS)
            secret = ACCESS_TOKEN_PREFIX + self.secrets.new_secret()
            token = PersonalAccessToken.issue(
                token_id=self.ids.new_id(),
                user_id=user_id,
                name=name,
                secret=secret,
                now=now,
                days=days,
            )
            return IssuedAccessToken(token=await self.tokens.add(token), secret=secret)


@dataclass(slots=True)
class ListAccessTokens:
    tokens: AccessTokenRepositoryPort

    async def execute(self, *, user_id: UUID) -> list[PersonalAccessToken]:
        return await self.tokens.list_for_user(user_id)


@dataclass(slots=True)
class RevokeAccessToken:
    """Revoca un token propio. Repetirlo no falla: el resultado es el mismo."""

    tokens: AccessTokenRepositoryPort
    clock: ClockPort
    uow: UnitOfWork

    async def execute(self, *, user_id: UUID, token_id: UUID) -> PersonalAccessToken:
        async with self.uow:
            token = await self.tokens.get_for_user(token_id, user_id)
            if token is None:
                raise AccessTokenNotFoundError()
            if token.revoke(self.clock.now()):
                await self.tokens.update(token)
            return token


@dataclass(slots=True)
class AuthenticateAccessToken:
    """Del secreto que envia el cliente de chat al admin que lo emitio, o `None`.

    El rol se lee de la BD en cada llamada (AGENTS.md 4.14): un admin degradado deja de
    entrar al momento aunque su token siga vigente. `None` no distingue el motivo:
    quien prueba secretos no debe saber cual existe.
    """

    tokens: AccessTokenRepositoryPort
    users: UserRepositoryPort
    clock: ClockPort
    uow: UnitOfWork

    async def execute(self, secret: str) -> User | None:
        if not secret.startswith(ACCESS_TOKEN_PREFIX):
            return None
        async with self.uow:
            token = await self.tokens.get_by_hash(hash_access_token(secret))
            now = self.clock.now()
            if token is None or not token.is_active(now):
                return None
            user = await self.users.get(token.user_id)
            if user is None or not user.is_admin:
                return None
            if token.mark_used(now):
                await self.tokens.update(token)
            return user
