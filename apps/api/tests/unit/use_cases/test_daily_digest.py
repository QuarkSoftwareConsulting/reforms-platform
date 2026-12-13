"""Resumen diario de solicitudes nuevas y su baja (Etapa 1, fase 5)."""

from collections.abc import Callable
from dataclasses import replace
from datetime import timedelta
from html import unescape
from urllib.parse import parse_qs, urlparse
from uuid import UUID, uuid4

import pytest

from app.application.dto import UpsertProfessionalInput
from app.application.use_cases.daily_digest import MAX_LEADS_IN_DIGEST
from app.domain.exceptions import InvalidUnsubscribeTokenError
from app.domain.models import LeadStatus, Professional, User, VerificationStatus
from app.domain.value_objects import Email
from app.infrastructure.adapters.email import HmacUnsubscribeTokens
from tests.conftest import API_URL, WEB_URL, World
from tests.factories import BARCELONA, make_lead, make_lead_location, make_professional


class Setup:
    """Un profesional con su usuario, listo para recibir el resumen."""

    def __init__(self, world: World) -> None:
        self.world = world
        self.category = world.add_category()
        self.user: User = world.add_user(email=_email("pro@example.com"))
        self.professional: Professional = _add_subscriber(
            world, user_id=self.user.id, category_ids={self.category.id}
        )

    def add_lead(self, *, hours_ago: float = 1, **kwargs: object) -> UUID:
        created = self.world.clock.now() - timedelta(hours=hours_ago)
        lead = make_lead(
            category_id=kwargs.pop("category_id", self.category.id),
            created_at=created,
            published_at=created,
            **kwargs,
        )
        self.world.leads.items[lead.id] = lead
        return lead.id

    def stored(self) -> Professional:
        return self.world.professionals.items[self.professional.id]

    def token(self) -> str:
        return self.world.unsubscribe_tokens.issue(self.professional.id)


def _email(value: str) -> Email:
    return Email(value)


def _add_subscriber(world: World, **kwargs: object) -> Professional:
    """Profesional que ya activo el resumen desde su perfil (desactivado por defecto, D5)."""
    kwargs.setdefault("daily_digest_enabled", True)
    return world.add_professional(**kwargs)


@pytest.fixture
def setup(world: World) -> Setup:
    return Setup(world)


class TestDefaults:
    def test_a_new_professional_has_the_digest_off(self) -> None:
        # D5: nobody gets a daily email they did not ask for; it is enabled from the profile.
        professional = make_professional()
        assert professional.daily_digest_enabled is False


class TestSending:
    async def test_sends_new_requests_with_unsubscribe_link_and_one_click_header(
        self, world: World, setup: Setup
    ) -> None:
        setup.add_lead(title="Reparar armario de cocina")

        report = await world.send_digest.execute()

        assert (report.sent, report.skipped, report.failed) == (1, 0, 0)
        (message,) = world.email_sender.sent
        assert message.to.value == "pro@example.com"
        assert "1 solicitud nueva" in message.subject
        assert "Reparar armario de cocina" in message.text
        assert "Reparar armario de cocina" in message.html

        # Enlace de baja visible, con token firmado de ESTE profesional.
        link = next(w for w in message.text.split() if "/baja-resumen" in w)
        parsed = urlparse(link)
        assert f"{parsed.scheme}://{parsed.netloc}" == WEB_URL
        assert parsed.path == "/es/baja-resumen"
        (token,) = parse_qs(parsed.query)["token"]
        assert world.unsubscribe_tokens.verify(token) == setup.professional.id
        assert unescape(message.html).count(link) >= 1

        # Baja de un clic (RFC 8058): POST del cliente de correo al API.
        header = message.headers["List-Unsubscribe"]
        assert header.startswith(f"<{API_URL}/api/v1/notifications/daily-digest/unsubscribe?token=")
        assert header.endswith(">")
        assert message.headers["List-Unsubscribe-Post"] == "List-Unsubscribe=One-Click"

    async def test_never_shows_the_clients_contact_data(self, world: World, setup: Setup) -> None:
        setup.add_lead()

        await world.send_digest.execute()

        (message,) = world.email_sender.sent
        body = message.text + message.html
        for private in ("Ana Lopez", "ana.lopez@example.com", "611223344"):
            assert private not in body

    async def test_nothing_new_sends_nothing(self, world: World, setup: Setup) -> None:
        report = await world.send_digest.execute()

        assert (report.sent, report.skipped) == (0, 1)
        assert world.email_sender.sent == []

    async def test_only_offers_what_the_explorer_would_show(
        self, world: World, setup: Setup
    ) -> None:
        setup.add_lead(hours_ago=30, title="Demasiado antigua")
        setup.add_lead(category_id=uuid4(), title="Otro oficio")
        setup.add_lead(
            title="Lejos de su zona",
            location=make_lead_location(
                postal_code="08001", city="Barcelona", province="Barcelona", coordinates=BARCELONA
            ),
        )
        setup.add_lead(status=LeadStatus.EXHAUSTED, title="Sin plazas")
        setup.add_lead(title="Esta si")

        await world.send_digest.execute()

        (message,) = world.email_sender.sent
        assert "Esta si" in message.text
        for excluded in ("Demasiado antigua", "Otro oficio", "Lejos de su zona", "Sin plazas"):
            assert excluded not in message.text

    async def test_does_not_resend_and_continues_where_the_last_one_ended(
        self, world: World, setup: Setup
    ) -> None:
        setup.add_lead(title="Primera")
        await world.send_digest.execute()
        assert len(world.email_sender.sent) == 1

        # Segunda pasada el mismo dia: ni un correo mas.
        await world.send_digest.execute()
        assert len(world.email_sender.sent) == 1

        # Al dia siguiente, solo lo nuevo.
        world.clock.advance(hours=24)
        setup.add_lead(hours_ago=2, title="Segunda")
        await world.send_digest.execute()
        assert len(world.email_sender.sent) == 2
        second = world.email_sender.sent[1]
        assert "Segunda" in second.text
        assert "Primera" not in second.text

    async def test_caps_the_list_and_says_how_many_more(self, world: World, setup: Setup) -> None:
        for i in range(MAX_LEADS_IN_DIGEST + 2):
            setup.add_lead(hours_ago=1 + i / 100, title=f"Solicitud {i}")

        await world.send_digest.execute()

        (message,) = world.email_sender.sent
        assert f"Han llegado {MAX_LEADS_IN_DIGEST + 2} solicitudes nuevas" in message.text
        assert "Y 2 más en el listado" in message.text
        assert message.text.count("/proyectos/") == MAX_LEADS_IN_DIGEST

    async def test_a_failed_delivery_does_not_block_others_and_is_retried_next_time(
        self, world: World, setup: Setup
    ) -> None:
        other_category = world.add_category(slug="fontaneria", name_es="Fontaneria")
        other_user = world.add_user(email=_email("otra@example.com"), firebase_uid="uid-2")
        _add_subscriber(world, user_id=other_user.id, category_ids={other_category.id})
        setup.add_lead(title="Para el primero")
        setup.add_lead(category_id=other_category.id, title="Para la segunda")
        world.email_sender.fail_next = True

        report = await world.send_digest.execute()

        assert (report.sent, report.failed) == (1, 1)
        failed_id = next(
            p.id for p in world.professionals.items.values() if p.daily_digest_last_sent_at is None
        )
        # No avanzo su "ultimo envio": el siguiente resumen incluira lo que se quedo.
        report = await world.send_digest.execute()
        assert (report.sent, report.failed) == (1, 0)
        retried = world.professionals.items[failed_id]
        assert retried.daily_digest_last_sent_at == world.clock.now()

    async def test_skips_rejected_professionals_and_those_without_trades(
        self, world: World, setup: Setup
    ) -> None:
        setup.add_lead()
        rejected_user = world.add_user(email=_email("rech@example.com"), firebase_uid="uid-r")
        _add_subscriber(
            world,
            user_id=rejected_user.id,
            category_ids={setup.category.id},
            verification_status=VerificationStatus.REJECTED,
        )
        bare_user = world.add_user(email=_email("sin@example.com"), firebase_uid="uid-s")
        _add_subscriber(world, user_id=bare_user.id, category_ids=set())

        await world.send_digest.execute()

        assert [m.to.value for m in world.email_sender.sent] == ["pro@example.com"]

    async def test_without_a_configured_sender_it_does_nothing(
        self, world: World, setup: Setup
    ) -> None:
        setup.add_lead()
        world.send_digest.sender = None

        report = await world.send_digest.execute()

        assert (report.sent, report.skipped, report.failed) == (0, 0, 0)
        assert setup.stored().daily_digest_last_sent_at is None


class TestUnsubscribe:
    async def test_after_unsubscribing_the_professional_is_not_in_next_days_digest(
        self, world: World, setup: Setup
    ) -> None:
        setup.add_lead(title="Hoy")
        await world.send_digest.execute()
        assert len(world.email_sender.sent) == 1

        # Se da de baja con el enlace del correo, sin sesion.
        await world.unsubscribe_digest.execute(setup.token())

        # Al dia siguiente hay solicitudes nuevas, pero ya no recibe nada.
        world.clock.advance(hours=24)
        setup.add_lead(hours_ago=2, title="Manana")
        report = await world.send_digest.execute()

        assert report.sent == 0
        assert len(world.email_sender.sent) == 1
        assert setup.stored().daily_digest_enabled is False

    async def test_unsubscribing_is_idempotent(self, world: World, setup: Setup) -> None:
        token = setup.token()

        await world.unsubscribe_digest.execute(token)
        await world.unsubscribe_digest.execute(token)

        assert setup.stored().daily_digest_enabled is False

    async def test_it_only_touches_the_digest_flag(self, world: World, setup: Setup) -> None:
        before = setup.stored().verification_status

        await world.unsubscribe_digest.execute(setup.token())

        assert setup.stored().verification_status is before
        assert setup.stored().category_ids == {setup.category.id}

    async def test_a_token_only_works_for_its_professional(
        self, world: World, setup: Setup
    ) -> None:
        other_user = world.add_user(email=_email("otra@example.com"), firebase_uid="uid-2")
        other = _add_subscriber(world, user_id=other_user.id, category_ids={setup.category.id})

        await world.unsubscribe_digest.execute(setup.token())

        assert setup.stored().daily_digest_enabled is False
        assert other.daily_digest_enabled is True

    @pytest.mark.parametrize(
        "mangle",
        [
            lambda t: t[:-2] + ("AA" if not t.endswith("AA") else "BB"),  # firma alterada
            lambda t: t.split(".")[0] + "." + t.split(".")[1][::-1],  # firma invertida
            lambda t: str(uuid4()) + "." + t.split(".")[1],  # firma de otro profesional
            lambda t: t.split(".")[0],  # sin firma
            lambda t: "",  # vacio
            lambda t: "basura",
            lambda t: t + ".extra",
            lambda t: t.replace(".", "%2E"),
            lambda t: "é" + t,
        ],
    )
    async def test_a_tampered_token_fails_and_changes_nothing(
        self, world: World, setup: Setup, mangle: Callable[[str], str]
    ) -> None:
        tampered = mangle(setup.token())

        with pytest.raises(InvalidUnsubscribeTokenError):
            await world.unsubscribe_digest.execute(tampered)

        assert setup.stored().daily_digest_enabled is True

    async def test_a_token_signed_with_another_secret_is_rejected(
        self, world: World, setup: Setup
    ) -> None:
        forged = HmacUnsubscribeTokens(secret="otro-secreto-distinto-0123456789abcdef").issue(
            setup.professional.id
        )

        with pytest.raises(InvalidUnsubscribeTokenError):
            await world.unsubscribe_digest.execute(forged)

        assert setup.stored().daily_digest_enabled is True

    async def test_a_valid_token_for_a_missing_professional_is_rejected_like_any_other(
        self, world: World
    ) -> None:
        token = world.unsubscribe_tokens.issue(uuid4())

        with pytest.raises(InvalidUnsubscribeTokenError):
            await world.unsubscribe_digest.execute(token)


class TestProfileCheckbox:
    async def test_it_starts_off_and_is_turned_on_and_off_from_the_profile(
        self, world: World
    ) -> None:
        category = world.add_category()
        user = world.add_user(email=_email("pro@example.com"))
        data = UpsertProfessionalInput(
            business_name="Reformas SL",
            phone="+34600111222",
            postal_code="28001",
            service_radius_km=20,
            category_ids={category.id},
        )
        created = await world.upsert_profile.execute(user_id=user.id, data=data)
        assert created.daily_digest_enabled is False

        enabled = await world.upsert_profile.execute(
            user_id=user.id, data=replace(data, daily_digest_enabled=True)
        )
        assert enabled.daily_digest_enabled is True

        saved = await world.upsert_profile.execute(
            user_id=user.id, data=replace(data, daily_digest_enabled=False)
        )

        assert saved.daily_digest_enabled is False
        assert await world.professionals.list_daily_digest_recipients() == []

    async def test_saving_the_profile_without_the_field_keeps_the_choice(
        self, world: World
    ) -> None:
        category = world.add_category()
        user = world.add_user(email=_email("pro@example.com"))
        data = UpsertProfessionalInput(
            business_name="Reformas SL",
            phone="+34600111222",
            postal_code="28001",
            service_radius_km=20,
            category_ids={category.id},
            daily_digest_enabled=False,
        )
        await world.upsert_profile.execute(user_id=user.id, data=data)

        # Un cliente que no conoce el aviso guarda el perfil sin enviarlo.
        saved = await world.upsert_profile.execute(
            user_id=user.id, data=replace(data, daily_digest_enabled=None)
        )

        assert saved.daily_digest_enabled is False
