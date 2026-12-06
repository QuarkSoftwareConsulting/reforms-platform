"""Tests HTTP del endpoint interno que libera reservas caducadas (issue #62)."""

from __future__ import annotations

import pytest
from httpx import AsyncClient

from app.config import Settings
from app.domain.models import Category
from tests.api.test_lead_lifecycle import create_profile, publish_lead
from tests.fakes import FakeClock

pytestmark = pytest.mark.integration

URL = "/internal/jobs/release-reservations"
TOKEN = "t0ken-de-prueba-" + "x" * 32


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
