"""Resumen diario: casilla del perfil, baja sin sesion y envio, de punta a punta."""

from __future__ import annotations

from uuid import UUID

import pytest
from httpx import AsyncClient

from app.config import Settings
from app.domain.models import Category
from app.infrastructure.api.dependencies import create_unsubscribe_tokens
from tests.api.test_lead_lifecycle import activate_subscription, create_profile, publish_lead
from tests.fakes import FakeClock, FakeEmailSender

pytestmark = pytest.mark.integration

UNSUBSCRIBE = "/notifications/daily-digest/unsubscribe"
CRON_URL = "/internal/jobs/send-daily-digest"
DELIVER_URL = "/internal/jobs/send-notifications"
CRON_TOKEN = "t0ken-de-prueba-" + "x" * 32


@pytest.fixture
def cron_enabled(api_settings: Settings, monkeypatch: pytest.MonkeyPatch) -> None:
    """`api_settings` es de sesion: monkeypatch devuelve el valor al acabar el test."""
    monkeypatch.setattr(api_settings, "cron_token", CRON_TOKEN)


def token_for(settings: Settings, professional_id: str) -> str:
    return create_unsubscribe_tokens(settings).issue(UUID(professional_id))


async def current_profile(api: AsyncClient, headers: dict[str, str]) -> dict:
    response = await api.get("/me/professional", headers=headers)
    assert response.status_code == 200, response.text
    return response.json()


class TestProfileCheckbox:
    async def test_new_professionals_have_it_off_by_default(
        self, api: AsyncClient, carpentry_category: Category, pro_auth: dict[str, str]
    ) -> None:
        profile = await create_profile(api, carpentry_category, pro_auth)

        assert profile["daily_digest_enabled"] is False
        assert (await current_profile(api, pro_auth))["daily_digest_enabled"] is False

    async def test_the_choice_is_saved_and_survives_a_reload(
        self, api: AsyncClient, carpentry_category: Category, pro_auth: dict[str, str]
    ) -> None:
        await create_profile(api, carpentry_category, pro_auth)

        await create_profile(api, carpentry_category, pro_auth, daily_digest_enabled=False)
        assert (await current_profile(api, pro_auth))["daily_digest_enabled"] is False

        # Un guardado que no menciona el aviso no lo reactiva.
        await create_profile(api, carpentry_category, pro_auth, business_name="Reformas Lopez SL")
        reloaded = await current_profile(api, pro_auth)
        assert reloaded["business_name"] == "Reformas Lopez SL"
        assert reloaded["daily_digest_enabled"] is False

        await create_profile(api, carpentry_category, pro_auth, daily_digest_enabled=True)
        assert (await current_profile(api, pro_auth))["daily_digest_enabled"] is True


class TestUnsubscribeLink:
    async def test_works_without_a_session_and_turns_the_digest_off(
        self,
        api: AsyncClient,
        api_settings: Settings,
        carpentry_category: Category,
        pro_auth: dict[str, str],
    ) -> None:
        profile = await create_profile(api, carpentry_category, pro_auth, daily_digest_enabled=True)
        token = token_for(api_settings, profile["id"])

        # Sin cabecera Authorization: es el enlace de un correo.
        response = await api.post(UNSUBSCRIBE, params={"token": token})

        assert response.status_code == 204
        assert (await current_profile(api, pro_auth))["daily_digest_enabled"] is False

    async def test_the_mail_clients_one_click_post_works_too(
        self,
        api: AsyncClient,
        api_settings: Settings,
        carpentry_category: Category,
        pro_auth: dict[str, str],
    ) -> None:
        profile = await create_profile(api, carpentry_category, pro_auth, daily_digest_enabled=True)
        token = token_for(api_settings, profile["id"])

        # RFC 8058: POST con cuerpo de formulario `List-Unsubscribe=One-Click`.
        response = await api.post(
            UNSUBSCRIBE, params={"token": token}, data={"List-Unsubscribe": "One-Click"}
        )

        assert response.status_code == 204
        assert (await current_profile(api, pro_auth))["daily_digest_enabled"] is False

    async def test_opening_the_link_with_a_get_changes_nothing(
        self,
        api: AsyncClient,
        api_settings: Settings,
        carpentry_category: Category,
        pro_auth: dict[str, str],
    ) -> None:
        profile = await create_profile(api, carpentry_category, pro_auth, daily_digest_enabled=True)

        # Los escaneres de enlaces abren los GET: nunca pueden dar de baja a nadie.
        response = await api.get(
            UNSUBSCRIBE, params={"token": token_for(api_settings, profile["id"])}
        )

        assert response.status_code == 405
        assert (await current_profile(api, pro_auth))["daily_digest_enabled"] is True

    async def test_a_tampered_token_answers_with_the_error_code_and_changes_nothing(
        self,
        api: AsyncClient,
        api_settings: Settings,
        carpentry_category: Category,
        pro_auth: dict[str, str],
    ) -> None:
        profile = await create_profile(api, carpentry_category, pro_auth, daily_digest_enabled=True)
        valid = token_for(api_settings, profile["id"])
        tampered = valid[:-2] + ("AA" if not valid.endswith("AA") else "BB")

        for bad in (tampered, "basura", valid.split(".")[0]):
            response = await api.post(UNSUBSCRIBE, params={"token": bad})
            assert response.status_code == 400, bad
            assert response.json()["code"] == "INVALID_UNSUBSCRIBE_TOKEN"

        assert (await api.post(UNSUBSCRIBE)).status_code == 422  # sin token
        assert (await current_profile(api, pro_auth))["daily_digest_enabled"] is True


class TestCronEndpoint:
    async def test_sends_the_digest_and_unsubscribed_professionals_are_left_out(
        self,
        cron_enabled: None,
        api: AsyncClient,
        api_settings: Settings,
        carpentry_category: Category,
        pro_auth: dict[str, str],
        fake_email_sender: FakeEmailSender,
        fake_clock: FakeClock,
    ) -> None:
        profile = await create_profile(
            api, carpentry_category, pro_auth, subscribed=False, daily_digest_enabled=True
        )
        # Solo lo recibe quien puede comprar: alta aprobada y saldo disponible (D2).
        await activate_subscription(api, pro_auth, topup_cents=5000)
        await publish_lead(api, carpentry_category)
        headers = {"X-Cron-Token": CRON_TOKEN}

        # Publicada despues de las 12:00 de Madrid: sale en el resumen del dia siguiente.
        fake_clock.advance(days=1)
        response = await api.post(CRON_URL, headers=headers)

        assert response.status_code == 200
        assert response.json() == {"queued": 1, "skipped": 0, "failed": 0}
        # Repetir el envio el mismo dia no encola otro.
        assert (await api.post(CRON_URL, headers=headers)).json() == {
            "queued": 0,
            "skipped": 1,
            "failed": 0,
        }
        await api.post(DELIVER_URL, headers=headers)
        (message,) = fake_email_sender.sent
        assert message.headers["List-Unsubscribe-Post"] == "List-Unsubscribe=One-Click"

        # Tras darse de baja, otro resumen con solicitudes nuevas ya no le llega.
        await api.post(UNSUBSCRIBE, params={"token": token_for(api_settings, profile["id"])})
        await publish_lead(api, carpentry_category)
        fake_clock.advance(days=1)
        response = await api.post(CRON_URL, headers=headers)
        assert response.json() == {"queued": 0, "skipped": 0, "failed": 0}
        await api.post(DELIVER_URL, headers=headers)
        assert len(fake_email_sender.sent) == 1

    async def test_requires_the_cron_token(
        self, api: AsyncClient, api_settings: Settings, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(api_settings, "cron_token", "")
        assert (await api.post(CRON_URL)).status_code == 404
        monkeypatch.setattr(api_settings, "cron_token", CRON_TOKEN)
        assert (await api.post(CRON_URL)).status_code == 401
