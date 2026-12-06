"""Endpoints de los correos de cuenta, de punta a punta con Firebase y SendGrid falsos."""

from httpx import AsyncClient

from app.application.ports import AuthenticatedIdentity
from tests.fakes import FakeAuthActionLinks, FakeEmailSender, FakeTokenVerifier

UNVERIFIED_TOKEN = "unverified-token"


async def test_password_reset_answers_204_whether_or_not_the_account_exists(
    api: AsyncClient, fake_auth_links: FakeAuthActionLinks, fake_email_sender: FakeEmailSender
) -> None:
    fake_auth_links.accounts.add("ana@example.com")

    known = await api.post("/auth/password-reset", json={"email": "ana@example.com"})
    unknown = await api.post("/auth/password-reset", json={"email": "nadie@example.com"})

    assert known.status_code == unknown.status_code == 204
    assert known.content == unknown.content == b""
    # Solo la cuenta que existe recibe correo.
    assert [m.to.value for m in fake_email_sender.sent] == ["ana@example.com"]


async def test_password_reset_stops_sending_after_the_recipient_limit_but_answers_the_same(
    api: AsyncClient, fake_auth_links: FakeAuthActionLinks, fake_email_sender: FakeEmailSender
) -> None:
    fake_auth_links.accounts.add("ana@example.com")

    # El limite por destinatario es 3 por hora: la cuarta peticion responde igual (204),
    # sin error que delate nada, pero ya no envia.
    statuses = [
        (await api.post("/auth/password-reset", json={"email": "ana@example.com"})).status_code
        for _ in range(4)
    ]

    assert statuses == [204, 204, 204, 204]
    assert len(fake_email_sender.sent) == 3


async def test_password_reset_rejects_a_malformed_email_with_its_own_code(
    api: AsyncClient,
) -> None:
    response = await api.post("/auth/password-reset", json={"email": "no-es-un-email"})
    assert response.status_code == 422
    assert response.json()["code"] == "INVALID_EMAIL"


async def test_password_reset_needs_no_login(api: AsyncClient) -> None:
    response = await api.post("/auth/password-reset", json={"email": "ana@example.com"})
    assert response.status_code == 204


async def test_verification_requires_authentication(api: AsyncClient) -> None:
    response = await api.post("/auth/email-verification", json={})
    assert response.status_code == 401


async def test_verification_goes_to_the_address_of_the_token(
    api: AsyncClient,
    fake_tokens: FakeTokenVerifier,
    fake_email_sender: FakeEmailSender,
) -> None:
    fake_tokens.register(
        UNVERIFIED_TOKEN,
        AuthenticatedIdentity(
            provider_uid="uid-unverified",
            email="nuevo@example.com",
            email_verified=False,
            display_name="Nuevo",
        ),
    )
    response = await api.post(
        "/auth/email-verification",
        json={"locale": "es"},
        headers={"Authorization": f"Bearer {UNVERIFIED_TOKEN}"},
    )
    assert response.status_code == 204
    assert [m.to.value for m in fake_email_sender.sent] == ["nuevo@example.com"]


async def test_verification_sends_nothing_when_already_verified(
    api: AsyncClient, pro_auth: dict[str, str], fake_email_sender: FakeEmailSender
) -> None:
    response = await api.post("/auth/email-verification", json={}, headers=pro_auth)
    assert response.status_code == 204
    assert fake_email_sender.sent == []
