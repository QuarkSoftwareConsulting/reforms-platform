"""Reglas del token personal de acceso: caducidad, revocacion y registro de uso."""

from __future__ import annotations

from datetime import timedelta
from uuid import uuid4

import pytest

from app.domain.exceptions import ValidationError
from app.domain.models import ACCESS_TOKEN_PREFIX, PersonalAccessToken, hash_access_token
from tests.factories import NOW

SECRET = ACCESS_TOKEN_PREFIX + "abcd" + "x" * 39


def issue(days: int = 90, name: str = "Claude Code") -> PersonalAccessToken:
    return PersonalAccessToken.issue(
        token_id=uuid4(), user_id=uuid4(), name=name, secret=SECRET, now=NOW, days=days
    )


def test_keeps_only_the_hash_and_a_short_prefix_of_the_secret() -> None:
    token = issue()

    assert token.token_hash == hash_access_token(SECRET)
    assert token.prefix == "rh_pat_abcd"
    assert SECRET not in (token.token_hash, token.prefix)
    assert token.expires_at == NOW + timedelta(days=90)


@pytest.mark.parametrize("days", [0, 366])
def test_expiry_must_be_between_one_day_and_one_year(days: int) -> None:
    with pytest.raises(ValidationError):
        issue(days=days)


@pytest.mark.parametrize("name", ["", "   ", "x" * 61])
def test_needs_a_short_name(name: str) -> None:
    with pytest.raises(ValidationError):
        issue(name=name)


def test_is_active_until_it_expires_or_is_revoked() -> None:
    token = issue(days=1)

    assert token.is_active(NOW)
    assert not token.is_active(NOW + timedelta(days=1))
    assert token.revoke(NOW) is True
    assert not token.is_active(NOW)
    assert token.revoke(NOW + timedelta(hours=1)) is False
    assert token.revoked_at == NOW


def test_records_use_at_most_every_few_minutes() -> None:
    token = issue()

    assert token.mark_used(NOW) is True
    assert token.mark_used(NOW + timedelta(minutes=4)) is False
    assert token.last_used_at == NOW
    assert token.mark_used(NOW + timedelta(minutes=5)) is True
    assert token.last_used_at == NOW + timedelta(minutes=5)
