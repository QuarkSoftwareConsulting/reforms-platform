"""Emitir, revocar y autenticar tokens personales de acceso (con fakes)."""

from __future__ import annotations

import asyncio
from uuid import uuid4

import pytest

from app.domain.exceptions import (
    AccessTokenLimitError,
    AccessTokenNotFoundError,
    FeatureDisabledError,
    PermissionDeniedError,
)
from app.domain.models import (
    AI_ASSISTANTS_FLAG,
    MAX_ACTIVE_ACCESS_TOKENS,
    FeatureFlag,
    FlagEnvironment,
    User,
    UserRole,
)
from tests.conftest import World


def enable_assistants(world: World, *, enabled: bool = True) -> None:
    world.feature_flags.items = [
        FeatureFlag(
            name=AI_ASSISTANTS_FLAG,
            version="0.1.0",
            environment=FlagEnvironment.DEV,
            enabled=enabled,
        )
    ]


@pytest.fixture
def admin(world: World) -> User:
    enable_assistants(world)
    return world.add_user(role=UserRole.ADMIN)


async def issue(world: World, user: User, *, days: int = 90) -> str:
    issued = await world.issue_access_token.execute(user_id=user.id, name="Claude", days=days)
    return issued.secret


class TestIssue:
    async def test_returns_the_secret_once_and_stores_only_its_hash(
        self, world: World, admin: User
    ) -> None:
        issued = await world.issue_access_token.execute(user_id=admin.id, name="Claude", days=30)

        assert issued.secret == "rh_pat_secret-0001"
        stored = world.access_tokens.items[issued.token.id]
        assert stored.user_id == admin.id
        assert issued.secret not in (stored.token_hash, stored.prefix)

    @pytest.mark.parametrize("flag", [None, False], ids=["sin-fila", "apagada"])
    async def test_needs_the_assistants_flag(
        self, world: World, admin: User, flag: bool | None
    ) -> None:
        if flag is None:
            world.feature_flags.items = []
        else:
            enable_assistants(world, enabled=flag)

        with pytest.raises(FeatureDisabledError):
            await issue(world, admin)
        assert world.access_tokens.items == {}

    async def test_with_the_flag_off_old_tokens_can_still_be_revoked(
        self, world: World, admin: User
    ) -> None:
        issued = await world.issue_access_token.execute(user_id=admin.id, name="x", days=30)
        enable_assistants(world, enabled=False)

        own = await world.list_access_tokens.execute(user_id=admin.id)
        revoked = await world.revoke_access_token.execute(
            user_id=admin.id, token_id=issued.token.id
        )

        assert [token.id for token in own] == [issued.token.id]
        assert revoked.revoked_at is not None

    async def test_only_admins_get_tokens(self, world: World) -> None:
        enable_assistants(world)
        professional = world.add_user(role=UserRole.PROFESSIONAL)

        with pytest.raises(PermissionDeniedError):
            await issue(world, professional)
        assert world.access_tokens.items == {}

    async def test_caps_active_tokens_but_not_revoked_or_expired_ones(
        self, world: World, admin: User
    ) -> None:
        for _ in range(MAX_ACTIVE_ACCESS_TOKENS - 1):
            await issue(world, admin)
        expired = await world.issue_access_token.execute(user_id=admin.id, name="x", days=1)
        world.clock.advance(days=1)
        await issue(world, admin)  # el caducado deja hueco

        with pytest.raises(AccessTokenLimitError) as error:
            await issue(world, admin)
        assert error.value.details == {"max": MAX_ACTIVE_ACCESS_TOKENS}

        own = await world.list_access_tokens.execute(user_id=admin.id)
        await world.revoke_access_token.execute(user_id=admin.id, token_id=own[0].id)
        await issue(world, admin)  # el revocado tambien
        assert expired.token.id in world.access_tokens.items

    async def test_two_simultaneous_requests_cannot_exceed_the_cap(
        self, world: World, admin: User
    ) -> None:
        for _ in range(MAX_ACTIVE_ACCESS_TOKENS - 1):
            await issue(world, admin)

        results = await asyncio.gather(
            issue(world, admin), issue(world, admin), return_exceptions=True
        )

        assert sum(isinstance(r, AccessTokenLimitError) for r in results) == 1, results
        assert await world.access_tokens.count_active(admin.id, now=world.clock.now()) == (
            MAX_ACTIVE_ACCESS_TOKENS
        )


class TestRevoke:
    async def test_revoking_twice_is_harmless(self, world: World, admin: User) -> None:
        issued = await world.issue_access_token.execute(user_id=admin.id, name="x", days=30)

        first = await world.revoke_access_token.execute(user_id=admin.id, token_id=issued.token.id)
        world.clock.advance(hours=1)
        again = await world.revoke_access_token.execute(user_id=admin.id, token_id=issued.token.id)

        assert first.revoked_at == again.revoked_at

    async def test_an_admin_cannot_revoke_someone_elses_token(
        self, world: World, admin: User
    ) -> None:
        other = world.add_user(role=UserRole.ADMIN)
        issued = await world.issue_access_token.execute(user_id=other.id, name="x", days=30)

        with pytest.raises(AccessTokenNotFoundError):
            await world.revoke_access_token.execute(user_id=admin.id, token_id=issued.token.id)
        with pytest.raises(AccessTokenNotFoundError):
            await world.revoke_access_token.execute(user_id=admin.id, token_id=uuid4())
        assert world.access_tokens.items[issued.token.id].revoked_at is None


class TestAuthenticate:
    async def test_resolves_the_secret_to_its_admin(self, world: World, admin: User) -> None:
        secret = await issue(world, admin)

        user = await world.authenticate_access_token.execute(secret)

        assert user is not None
        assert user.id == admin.id

    @pytest.mark.parametrize(
        "secret", ["", "rh_pat_otro", "secret-0001", "Bearer rh_pat_secret-0001"]
    )
    async def test_rejects_unknown_secrets(self, world: World, admin: User, secret: str) -> None:
        await issue(world, admin)

        assert await world.authenticate_access_token.execute(secret) is None

    async def test_rejects_expired_and_revoked_tokens(self, world: World, admin: User) -> None:
        short = await world.issue_access_token.execute(user_id=admin.id, name="x", days=1)
        revoked = await world.issue_access_token.execute(user_id=admin.id, name="y", days=30)
        await world.revoke_access_token.execute(user_id=admin.id, token_id=revoked.token.id)
        world.clock.advance(days=1)

        assert await world.authenticate_access_token.execute(short.secret) is None
        assert await world.authenticate_access_token.execute(revoked.secret) is None

    async def test_a_demoted_admin_is_locked_out_at_once(self, world: World, admin: User) -> None:
        secret = await issue(world, admin)
        world.users.items[admin.id].role = UserRole.PROFESSIONAL

        assert await world.authenticate_access_token.execute(secret) is None

    async def test_records_the_last_use(self, world: World, admin: User) -> None:
        issued = await world.issue_access_token.execute(user_id=admin.id, name="x", days=30)

        await world.authenticate_access_token.execute(issued.secret)

        assert world.access_tokens.items[issued.token.id].last_used_at == world.clock.now()
