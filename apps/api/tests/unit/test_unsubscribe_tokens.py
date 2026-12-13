"""Token firmado del enlace de baja: solo sirve para un profesional y no se puede fabricar."""

from uuid import uuid4

import pytest

from app.domain.exceptions import InvalidUnsubscribeTokenError
from app.infrastructure.adapters.email import HmacUnsubscribeTokens

# THIS ARE TEST VALUES, DO NOT USE THEM IN PRODUCTION
SECRET = "test-unsubscribe-secret-0123456789abcdef"
tokens = HmacUnsubscribeTokens(secret=SECRET)


def test_round_trip_returns_the_same_professional() -> None:
    professional_id = uuid4()

    assert tokens.verify(tokens.issue(professional_id)) == professional_id


def test_the_token_is_url_safe_and_stable() -> None:
    professional_id = uuid4()
    token = tokens.issue(professional_id)

    assert token == tokens.issue(professional_id)
    assert all(c.isalnum() or c in "-_." for c in token)


def test_each_professional_gets_a_different_token() -> None:
    assert tokens.issue(uuid4()) != tokens.issue(uuid4())


def test_swapping_the_id_keeps_the_old_signature_and_fails() -> None:
    mine, theirs = tokens.issue(uuid4()), tokens.issue(uuid4())
    forged = theirs.split(".")[0] + "." + mine.split(".")[1]

    with pytest.raises(InvalidUnsubscribeTokenError):
        tokens.verify(forged)


def test_another_secret_cannot_verify_it() -> None:
    other = HmacUnsubscribeTokens(secret="otro-secreto-distinto-0123456789abcdef")

    with pytest.raises(InvalidUnsubscribeTokenError):
        other.verify(tokens.issue(uuid4()))


@pytest.mark.parametrize("garbage", ["", ".", "a.b", "a.b.c", "!!!.???", "\x00", "é.é", " "])
def test_garbage_never_raises_anything_but_the_domain_error(garbage: str) -> None:
    with pytest.raises(InvalidUnsubscribeTokenError):
        tokens.verify(garbage)


def test_an_empty_secret_is_refused_at_construction() -> None:
    with pytest.raises(ValueError):
        HmacUnsubscribeTokens(secret="")
