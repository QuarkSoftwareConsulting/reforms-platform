"""Tests HTTP del endpoint interno que libera reservas caducadas (issue #62)."""

from __future__ import annotations

import pytest
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncEngine, async_sessionmaker

from app.application.ports import EmailMessage
from app.application.use_cases import EmailOutbox
from app.config import Settings
from app.domain.models import Category
from app.domain.value_objects import Email
from app.infrastructure.adapters.clock import Uuid4Generator
from app.infrastructure.adapters.db.repositories import SqlAlchemyOutboundEmailRepository
from tests.api.test_lead_lifecycle import CLIENT_EMAIL, create_profile, pay, publish_lead
from tests.fakes import FakeClock, FakeEmailSender

pytestmark = pytest.mark.integration

URL = "/internal/jobs/release-reservations"
TOKEN = "t0ken-de-prueba-" + "x" * 32
RECIPIENT = "pro@example.com"


class TestAuthentication:
    async def test_not_configured_token_hides_the_endpoint(self, api: AsyncClient) -> None:
        response = await api.post(URL, headers={"X-Cron-Token": TOKEN})
        assert response.status_code == 404

    async def test_missing_or_wrong_token_is_rejected(
        self, api: AsyncClient, api_settings: Settings
    ) -> None:
        api_settings.cron_token = TOKEN
        assert (await api.post(URL)).status_code == 401
        assert (await api.post(URL, headers={"X-Cron-Token": "otro"})).status_code == 401
        # Cabecera no ASCII: debe ser 401, no un 500 por la comparacion.
        hostile = {"X-Cron-Token": b"\xc3\xb1and\xc3\xba"}
        assert (await api.post(URL, headers=hostile)).status_code == 401


class TestRelease:
    async def test_releases_expired_reservations_and_returns_only_the_count(
        self,
        api: AsyncClient,
        api_settings: Settings,
        fake_clock: FakeClock,
        carpentry_category: Category,
        pro_auth: dict[str, str],
    ) -> None:
        api_settings.cron_token = TOKEN
        created = await publish_lead(api, carpentry_category)
        await create_profile(api, carpentry_category, pro_auth)
        bought = await api.post(f"/leads/{created['id']}/purchase", headers=pro_auth)
        assert bought.status_code in (200, 201), bought.text

        headers = {"X-Cron-Token": TOKEN}
        assert (await api.post(URL, headers=headers)).json() == {"released": 0}

        fake_clock.advance(minutes=60)
        response = await api.post(URL, headers=headers)
        assert response.status_code == 200
        assert response.json() == {"released": 1}


SEND_URL = "/internal/jobs/send-notifications"


class TestSendNotifications:
    """Endpoint que vacia la cola de correos (issue #78)."""

    @staticmethod
    async def enqueue(engine: AsyncEngine, clock: FakeClock, key: str) -> None:
        factory = async_sessionmaker(engine, expire_on_commit=False, autoflush=False)
        async with factory() as session:
            outbox = EmailOutbox(
                emails=SqlAlchemyOutboundEmailRepository(session),
                clock=clock,
                ids=Uuid4Generator(),
            )
            await outbox.enqueue(
                kind="daily_digest",
                business_key=key,
                message=EmailMessage(to=Email(RECIPIENT), subject="Tus solicitudes", text="Hola"),
            )
            await session.commit()

    async def test_requires_the_cron_token(self, api: AsyncClient, api_settings: Settings) -> None:
        api_settings.cron_token = TOKEN
        assert (await api.post(SEND_URL)).status_code == 401
        assert (await api.post(SEND_URL, headers={"X-Cron-Token": "otro"})).status_code == 401

    async def test_sends_pending_emails_once_and_returns_only_counters(
        self,
        api: AsyncClient,
        api_engine: AsyncEngine,
        api_settings: Settings,
        fake_clock: FakeClock,
        fake_email_sender: FakeEmailSender,
    ) -> None:
        api_settings.cron_token = TOKEN
        headers = {"X-Cron-Token": TOKEN}
        await self.enqueue(api_engine, fake_clock, "pro-1:2026-03-01")
        await self.enqueue(api_engine, fake_clock, "pro-2:2026-03-01")
        fake_email_sender.fail_next = True

        response = await api.post(SEND_URL, headers=headers)
        assert response.status_code == 200
        assert response.json() == {"sent": 1, "retrying": 1, "failed": 0}
        assert RECIPIENT not in response.text

        # El fallido espera su turno; pasado, sale. El enviado no se repite.
        assert (await api.post(SEND_URL, headers=headers)).json()["sent"] == 0
        fake_clock.advance(minutes=5)
        assert (await api.post(SEND_URL, headers=headers)).json()["sent"] == 1
        assert len(fake_email_sender.sent) == 2


class TestSendClientNotices:
    """Issue #83: el planificador lo llama cada hora."""

    URL = "/internal/jobs/send-client-notices"

    async def test_requires_the_cron_token(self, api: AsyncClient, api_settings: Settings) -> None:
        api_settings.cron_token = TOKEN
        assert (await api.post(self.URL)).status_code == 401
        assert (await api.post(self.URL, headers={"X-Cron-Token": "otro"})).status_code == 401

    async def test_returns_only_counters(self, api: AsyncClient, api_settings: Settings) -> None:
        api_settings.cron_token = TOKEN

        response = await api.post(self.URL, headers={"X-Cron-Token": TOKEN})

        assert response.status_code == 200
        assert response.json() == {"queued": 0, "skipped": 0, "failed": 0}

    async def test_summary_and_individual_notice_use_the_same_delivery_job(
        self,
        api: AsyncClient,
        api_settings: Settings,
        fake_clock: FakeClock,
        carpentry_category: Category,
        pro_auth: dict[str, str],
        fake_email_sender: FakeEmailSender,
    ) -> None:
        api_settings.cron_token = TOKEN
        headers = {"X-Cron-Token": TOKEN}
        early = await publish_lead(api, carpentry_category, title="Reparar la cocina")
        late = await publish_lead(api, carpentry_category, title="Reparar el dormitorio")
        await create_profile(api, carpentry_category, pro_auth)

        bought = await api.post(f"/leads/{early['id']}/purchase", headers=pro_auth)
        assert bought.status_code in (200, 201), bought.text
        await pay(api, bought.json()["purchase_id"], event_id="evt_early")
        assert (await api.post(SEND_URL, headers=headers)).json()["sent"] == 0

        fake_clock.advance(hours=24, minutes=15)
        bought = await api.post(f"/leads/{late['id']}/purchase", headers=pro_auth)
        assert bought.status_code in (200, 201), bought.text
        await pay(api, bought.json()["purchase_id"], event_id="evt_late")
        assert (await api.post(SEND_URL, headers=headers)).json()["sent"] == 1

        response = await api.post(self.URL, headers=headers)
        assert response.json() == {"queued": 1, "skipped": 0, "failed": 0}
        assert (await api.post(SEND_URL, headers=headers)).json()["sent"] == 1
        individual, summary = fake_email_sender.sent
        assert individual.to == summary.to == Email(CLIENT_EMAIL)
        assert "Reparar el dormitorio" in individual.text
        assert "Reparar la cocina" in summary.text
        assert (await api.post(self.URL, headers=headers)).json()["queued"] == 0
