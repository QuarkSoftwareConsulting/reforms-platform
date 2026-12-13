"""Resumen diario de solicitudes nuevas y su baja (Etapa 1, fase 5)."""

import asyncio
from collections.abc import Callable
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from html import unescape
from urllib.parse import parse_qs, urlparse
from uuid import UUID, uuid4
from zoneinfo import ZoneInfo

import pytest

from app.application.dto import UpsertProfessionalInput
from app.application.use_cases.daily_digest import (
    MAX_LEADS_IN_DIGEST,
    DigestReport,
    digest_window,
)
from app.domain.exceptions import InvalidUnsubscribeTokenError
from app.domain.models import (
    LeadStatus,
    Professional,
    ProjectSchedule,
    PropertyType,
    PurchaseStatus,
    Service,
    SubscriptionStatus,
    User,
    VerificationStatus,
)
from app.domain.value_objects import Email
from app.infrastructure.adapters.email import HmacUnsubscribeTokens
from tests.conftest import API_URL, WEB_URL, World
from tests.factories import (
    BARCELONA,
    make_consent,
    make_lead,
    make_lead_location,
    make_professional,
    make_purchase,
)

MADRID = ZoneInfo("Europe/Madrid")
# El reloj de los tests (factories.NOW) marca el 1 de marzo a las 13:00 de Madrid: el
# envio de hoy cubre del 28 de febrero a las 12:00 (incluida) al 1 de marzo a las 12:00.
TODAY_NOON = datetime(2026, 3, 1, 12, 0, tzinfo=MADRID)
YESTERDAY_NOON = datetime(2026, 2, 28, 12, 0, tzinfo=MADRID)


class Setup:
    """Un profesional con su usuario, listo para recibir el resumen."""

    def __init__(self, world: World) -> None:
        self.world = world
        self.category = world.add_category()
        self.user: User = world.add_user(email=_email("pro@example.com"))
        self.professional: Professional = _add_subscriber(
            world, user_id=self.user.id, category_ids={self.category.id}
        )

    def add_lead(
        self, *, hours_ago: float = 3, at: datetime | None = None, **kwargs: object
    ) -> UUID:
        created = at or self.world.clock.now() - timedelta(hours=hours_ago)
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
    """Profesional que puede comprar y activo el resumen (desactivado por defecto, D5)."""
    kwargs.setdefault("daily_digest_enabled", True)
    kwargs.setdefault("balance_cents", 5000)
    return world.add_professional(**kwargs)


async def run_digest(world: World) -> DigestReport:
    """Encola el resumen y vacia la cola, como harian el cron del resumen y el de envios."""
    report = await world.send_digest.execute()
    await world.deliver_emails.execute()
    return report


@pytest.fixture
def setup(world: World) -> Setup:
    return Setup(world)


class TestDefaults:
    def test_a_new_professional_has_the_digest_off(self) -> None:
        # D5: nadie recibe un correo diario que no ha pedido; se activa desde el perfil.
        professional = make_professional()
        assert professional.daily_digest_enabled is False


class TestWindow:
    """D4: ventana fija de 12:00 a 12:00, hora de Madrid, sin depender de la ejecucion."""

    @pytest.mark.parametrize(
        "now",
        [
            datetime(2026, 3, 1, 11, 0, tzinfo=UTC),  # 12:00 en punto en Madrid (CET)
            datetime(2026, 3, 1, 11, 20, tzinfo=UTC),  # el cron arranca 20 min tarde
            datetime(2026, 3, 2, 10, 59, tzinfo=UTC),  # justo antes del envio del dia 2
        ],
    )
    def test_the_window_only_depends_on_the_day_of_the_send(self, now: datetime) -> None:
        start, end, day = digest_window(now)

        assert (start, end) == (YESTERDAY_NOON, TODAY_NOON)
        assert day.isoformat() == "2026-03-01"

    def test_the_autumn_time_change_window_spans_25_hours(self) -> None:
        start, end, _ = digest_window(datetime(2026, 10, 25, 12, 5, tzinfo=MADRID))

        assert end.astimezone(UTC) - start.astimezone(UTC) == timedelta(hours=25)

    def test_it_follows_madrid_time_across_the_summer_time_change(self) -> None:
        # El 29 de marzo de 2026 Madrid pasa a CEST: las 12:00 son las 10:00 UTC.
        start, end, day = digest_window(datetime(2026, 3, 29, 10, 5, tzinfo=UTC))

        assert start == datetime(2026, 3, 28, 11, 0, tzinfo=UTC)
        assert end == datetime(2026, 3, 29, 10, 0, tzinfo=UTC)
        assert day.isoformat() == "2026-03-29"

    async def test_the_edges_yesterday_noon_is_in_and_today_noon_is_out(
        self, world: World, setup: Setup
    ) -> None:
        setup.add_lead(at=YESTERDAY_NOON, title="Ayer a las doce")
        setup.add_lead(at=YESTERDAY_NOON - timedelta(seconds=1), title="Antes de la ventana")
        setup.add_lead(at=TODAY_NOON - timedelta(seconds=1), title="Hoy casi a las doce")
        setup.add_lead(at=TODAY_NOON, title="Hoy a las doce")

        await run_digest(world)

        (message,) = world.email_sender.sent
        assert "Ayer a las doce" in message.text
        assert "Hoy casi a las doce" in message.text
        assert "Antes de la ventana" not in message.text
        assert "Hoy a las doce" not in message.text

    async def test_a_late_run_does_not_pull_in_requests_from_after_noon(
        self, world: World, setup: Setup
    ) -> None:
        world.clock.set(TODAY_NOON + timedelta(minutes=20))
        setup.add_lead(at=TODAY_NOON + timedelta(minutes=6), title="Publicada a las 12:06")
        setup.add_lead(at=TODAY_NOON - timedelta(hours=2), title="De esta manana")

        await run_digest(world)
        (today,) = world.email_sender.sent
        assert "De esta manana" in today.text
        assert "Publicada a las 12:06" not in today.text

        # Sale al dia siguiente, a su hora.
        world.clock.set(TODAY_NOON + timedelta(days=1))
        await run_digest(world)
        tomorrow = world.email_sender.sent[1]
        assert "Publicada a las 12:06" in tomorrow.text
        assert "De esta manana" not in tomorrow.text


class TestOncePerDay:
    """Como maximo un resumen por profesional y dia, aunque el envio se repita."""

    async def test_a_second_run_the_same_day_sends_nothing_even_with_new_requests(
        self, world: World, setup: Setup
    ) -> None:
        setup.add_lead(title="Primera")
        await run_digest(world)

        # Entre las dos ejecuciones aparece una solicitud dentro de la ventana.
        setup.add_lead(hours_ago=2, title="Segunda")
        report = await run_digest(world)

        assert report.queued == 0
        assert len(world.email_sender.sent) == 1

    async def test_two_simultaneous_runs_send_a_single_email(
        self, world: World, setup: Setup
    ) -> None:
        setup.add_lead()

        reports = await asyncio.gather(world.send_digest.execute(), world.send_digest.execute())
        await world.deliver_emails.execute()

        assert sorted(r.queued for r in reports) == [0, 1]
        assert len(world.email_sender.sent) == 1

    async def test_the_next_day_it_sends_again_with_only_that_days_requests(
        self, world: World, setup: Setup
    ) -> None:
        setup.add_lead(title="Primera")
        await run_digest(world)

        world.clock.advance(hours=24)
        setup.add_lead(hours_ago=2, title="Segunda")
        await run_digest(world)

        assert len(world.email_sender.sent) == 2
        second = world.email_sender.sent[1]
        assert "Segunda" in second.text
        assert "Primera" not in second.text

    async def test_it_is_queued_even_while_email_delivery_is_disabled(
        self, world: World, setup: Setup
    ) -> None:
        # Con EMAIL_BACKEND=disabled la cola espera: el resumen sale al activarlo.
        setup.add_lead()
        world.deliver_emails.sender = None

        report = await run_digest(world)

        assert report.queued == 1
        assert world.email_sender.sent == []
        assert len(world.outbound_emails.items) == 1


class TestRecipients:
    """D2: solo quien puede comprar: alta aprobada, saldo > 0, sin deuda y aviso activado."""

    @pytest.mark.parametrize("status", [VerificationStatus.INCOMPLETE, VerificationStatus.PENDING])
    async def test_an_unapproved_signup_gets_nothing(
        self, world: World, setup: Setup, status: VerificationStatus
    ) -> None:
        setup.add_lead()
        setup.stored().verification_status = status

        report = await run_digest(world)

        assert report.queued == 0
        assert world.email_sender.sent == []

    async def test_without_balance_gets_nothing(self, world: World, setup: Setup) -> None:
        setup.add_lead()
        world.add_account(setup.professional, balance_cents=0)

        await run_digest(world)

        assert world.email_sender.sent == []

    async def test_with_debt_gets_nothing(self, world: World, setup: Setup) -> None:
        setup.add_lead()
        world.add_account(setup.professional, balance_cents=0, debt_cents=1500)

        await run_digest(world)

        assert world.email_sender.sent == []

    async def test_with_balance_but_debt_gets_nothing(self, world: World, setup: Setup) -> None:
        # La deuda bloquea por si sola, aunque quede saldo (D2).
        setup.add_lead()
        world.add_account(setup.professional, balance_cents=5000, debt_cents=100)

        report = await run_digest(world)

        assert report.queued == 0
        assert world.email_sender.sent == []

    async def test_without_an_account_gets_nothing(self, world: World, setup: Setup) -> None:
        setup.add_lead()
        del world.accounts.items[setup.professional.id]

        await run_digest(world)

        assert world.email_sender.sent == []

    async def test_who_has_not_turned_it_on_gets_nothing(self, world: World, setup: Setup) -> None:
        setup.add_lead()
        setup.stored().daily_digest_enabled = False

        await run_digest(world)

        assert world.email_sender.sent == []

    async def test_an_approved_professional_with_balance_and_no_debt_gets_it(
        self, world: World, setup: Setup
    ) -> None:
        # Supuesto D2 de la issue, por confirmar: no se exige la recarga mensual al dia.
        setup.add_lead()
        world.add_account(
            setup.professional, balance_cents=1, subscription_status=SubscriptionStatus.NONE
        )

        await run_digest(world)

        assert [m.to.value for m in world.email_sender.sent] == ["pro@example.com"]


class TestRobustness:
    async def test_an_error_with_one_professional_does_not_stop_the_rest(
        self, world: World, setup: Setup, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        other_user = world.add_user(email=_email("otra@example.com"), firebase_uid="uid-2")
        _add_subscriber(world, user_id=other_user.id, category_ids={setup.category.id})
        setup.add_lead()
        real_get = world.users.get

        async def broken_for_the_first(user_id: UUID) -> User | None:
            if user_id == setup.user.id:
                raise RuntimeError("dato corrupto")
            return await real_get(user_id)

        monkeypatch.setattr(world.users, "get", broken_for_the_first)

        report = await run_digest(world)

        assert (report.queued, report.failed) == (1, 1)
        assert [m.to.value for m in world.email_sender.sent] == ["otra@example.com"]

    async def test_who_unsubscribes_while_the_run_is_going_is_not_queued(
        self, world: World, setup: Setup, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        setup.add_lead()
        real_count = world.leads.count

        async def unsubscribe_meanwhile(filters: object) -> int:
            # Se da de baja despues de leer la lista y antes de encolar su resumen.
            setup.stored().daily_digest_enabled = False
            return await real_count(filters)  # type: ignore[arg-type]

        monkeypatch.setattr(world.leads, "count", unsubscribe_meanwhile)

        report = await run_digest(world)

        assert report.queued == 0
        assert world.email_sender.sent == []

    async def test_a_run_before_noon_warns_that_it_is_not_todays_digest(
        self, world: World, setup: Setup, caplog: pytest.LogCaptureFixture
    ) -> None:
        world.clock.set(TODAY_NOON - timedelta(minutes=5))

        with caplog.at_level("WARNING"):
            await world.send_digest.execute()

        assert any("resumen_diario_fuera_de_hora" in r.getMessage() for r in caplog.records)

    async def test_a_late_run_does_not_warn(
        self, world: World, setup: Setup, caplog: pytest.LogCaptureFixture
    ) -> None:
        with caplog.at_level("WARNING"):
            await world.send_digest.execute()

        assert not any("fuera_de_hora" in r.getMessage() for r in caplog.records)


class TestSending:
    async def test_sends_new_requests_with_unsubscribe_link_and_one_click_header(
        self, world: World, setup: Setup
    ) -> None:
        setup.add_lead(title="Reparar armario de cocina")

        report = await run_digest(world)

        assert (report.queued, report.skipped) == (1, 0)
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

        await run_digest(world)

        (message,) = world.email_sender.sent
        body = message.text + message.html
        for private in ("Ana Lopez", "ana.lopez@example.com", "611223344"):
            assert private not in body

    async def test_nothing_new_sends_nothing(self, world: World, setup: Setup) -> None:
        report = await run_digest(world)

        assert (report.queued, report.skipped) == (0, 1)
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

        await run_digest(world)

        (message,) = world.email_sender.sent
        assert "Esta si" in message.text
        for excluded in ("Demasiado antigua", "Otro oficio", "Lejos de su zona", "Sin plazas"):
            assert excluded not in message.text

    async def test_each_request_shows_service_postcode_schedule_property_slots_and_vat(
        self, world: World, setup: Setup
    ) -> None:
        wardrobes = Service(
            id=uuid4(), slug="armarios", name_es="Armarios a medida", name_en="Wardrobes"
        )
        setup.category.services.append(wardrobes)
        lead_id = setup.add_lead(
            title="Armario empotrado",
            service_ids=[wardrobes.id],
            property_type=PropertyType.FLAT,
            schedule=ProjectSchedule.WITHIN_WEEKS,
            purchases_count=1,
            # El CP completo solo sale si el cliente acepto mostrarlo (como en el explorador).
            consent=make_consent(allows_public_preview=True),
        )
        postal_code = world.leads.items[lead_id].location.postal_code.value

        await run_digest(world)

        (message,) = world.email_sender.sent
        for body in (message.text, unescape(message.html)):
            assert "Armarios a medida" in body
            assert postal_code in body
            assert "En 2-4 semanas" in body
            assert "Piso" in body
            assert "Quedan 2 de 3 plazas" in body
            assert "IVA incluido" in body

    async def test_leaves_out_requests_it_already_bought(self, world: World, setup: Setup) -> None:
        bought = setup.add_lead(title="Ya comprada")
        setup.add_lead(title="Nueva")
        paid = make_purchase(
            lead_id=bought, professional_id=setup.professional.id, status=PurchaseStatus.PAID
        )
        world.purchases.items[paid.id] = paid

        await run_digest(world)

        (message,) = world.email_sender.sent
        assert "Nueva" in message.text
        assert "Ya comprada" not in message.text
        assert "1 solicitud nueva" in message.subject

    async def test_only_bought_requests_means_nothing_to_send(
        self, world: World, setup: Setup
    ) -> None:
        bought = setup.add_lead()
        paid = make_purchase(
            lead_id=bought, professional_id=setup.professional.id, status=PurchaseStatus.PAID
        )
        world.purchases.items[paid.id] = paid

        report = await run_digest(world)

        assert (report.queued, report.skipped) == (0, 1)

    async def test_a_request_with_only_reserved_slots_still_shows(
        self, world: World, setup: Setup
    ) -> None:
        # D4: una plaza reservada sin pagar no ocupa plaza, ni siquiera la propia.
        lead_id = setup.add_lead(title="Reservada")
        reserved = make_purchase(
            lead_id=lead_id, professional_id=setup.professional.id, status=PurchaseStatus.RESERVED
        )
        world.purchases.items[reserved.id] = reserved

        await run_digest(world)

        (message,) = world.email_sender.sent
        assert "Reservada" in message.text

    async def test_caps_the_list_and_says_how_many_more(self, world: World, setup: Setup) -> None:
        for i in range(MAX_LEADS_IN_DIGEST + 2):
            setup.add_lead(hours_ago=3 + i / 100, title=f"Solicitud {i}")

        await run_digest(world)

        (message,) = world.email_sender.sent
        assert f"Han llegado {MAX_LEADS_IN_DIGEST + 2} solicitudes nuevas" in message.text
        assert "Y 2 más en el listado" in message.text
        assert message.text.count("/proyectos/") == MAX_LEADS_IN_DIGEST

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

        await run_digest(world)

        assert [m.to.value for m in world.email_sender.sent] == ["pro@example.com"]


class TestUnsubscribe:
    async def test_after_unsubscribing_the_professional_is_not_in_next_days_digest(
        self, world: World, setup: Setup
    ) -> None:
        setup.add_lead(title="Hoy")
        await run_digest(world)
        assert len(world.email_sender.sent) == 1

        # Se da de baja con el enlace del correo, sin sesion.
        await world.unsubscribe_digest.execute(setup.token())

        # Al dia siguiente hay solicitudes nuevas, pero ya no recibe nada.
        world.clock.advance(hours=24)
        setup.add_lead(hours_ago=2, title="Manana")
        report = await run_digest(world)

        assert report.queued == 0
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
