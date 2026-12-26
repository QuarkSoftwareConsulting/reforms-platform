"""Test HTTP del ciclo completo: publicar, explorar, comprar y desbloquear.

El invariante que mas se vigila aqui: ningun endpoint puede devolver los datos de
contacto del cliente sin una compra pagada.
"""

from __future__ import annotations

from urllib.parse import parse_qs, urlparse
from uuid import UUID, uuid4

import pytest
from httpx import AsyncClient

from app.application.ports import AuthenticatedIdentity, PaymentEventType
from app.domain.models import Category
from tests.api.conftest import ADMIN_TOKEN, PRO_TOKEN
from tests.fakes import FAKE_CODE, FakePhoneVerifier, FakeTokenVerifier
from tests.fakes.payments import VALID_SIGNATURE, FakePaymentGateway

pytestmark = pytest.mark.integration

CLIENT_NAME = "Ana Lopez"
CLIENT_PHONE = "+34611223344"
CLIENT_EMAIL = "ana.lopez@example.com"

LEAD_PAYLOAD = {
    "title": "Reparar armario de cocina",
    "description": (
        "Se ha descolgado la puerta del armario alto de la cocina y necesito "
        "que la vuelvan a montar y ajusten las bisagras."
    ),
    "postal_code": "28001",
    "client_name": CLIENT_NAME,
    "client_phone": CLIENT_PHONE,
    "client_email": CLIENT_EMAIL,
    "photo_keys": [],
    "property_type": "flat",
    "schedule": "within_weeks",
    "consent": {"accepted": True},
}

PROFILE_PAYLOAD = {
    "business_name": "Carpinteria Lopez",
    "phone": "+34600111222",
    "postal_code": "28001",
    "service_radius_km": 25,
    "professional_type": "self_employed",
    "legal_name": "Marta Ruiz Perez",
    "tax_id": "12345678Z",
    "address": "Calle Mayor 1, Madrid",
}
ADMIN_HEADERS = {"Authorization": f"Bearer {ADMIN_TOKEN}"}


async def publish_lead(api: AsyncClient, category: Category, **overrides: object) -> dict:
    payload = {**LEAD_PAYLOAD, "category_id": str(category.id), **overrides}
    response = await api.post("/leads", json=payload)
    assert response.status_code == 201, response.text
    return response.json()


async def create_profile(
    api: AsyncClient,
    category: Category,
    headers: dict[str, str],
    *,
    subscribed: bool = True,
    approved: bool = True,
    **overrides: object,
) -> dict:
    """Crea (o actualiza) el perfil y, por defecto, lo deja listo para comprar.

    Comprar exige el alta aprobada y la recarga al dia; sin saldo, las compras siguen
    pasando por el checkout, que es lo que prueban la mayoria de estos tests. El alta
    se aprueba por el mismo camino que en produccion (documento, envio y admin).
    """
    payload = {**PROFILE_PAYLOAD, "category_ids": [str(category.id)], **overrides}
    response = await api.put("/me/professional", json=payload, headers=headers)
    assert response.status_code == 200, response.text
    profile = response.json()
    if approved and profile["verification"]["status"] != "approved":
        profile = await approve_registration(api, headers, profile["id"])
    if subscribed:
        await activate_subscription(api, headers)
    return profile


async def approve_registration(
    api: AsyncClient, headers: dict[str, str], professional_id: str
) -> dict:
    upload = await api.post(
        "/me/professional/uploads",
        json={"purpose": "document", "filename": "036.pdf", "content_type": "application/pdf"},
        headers=headers,
    )
    assert upload.status_code == 200, upload.text
    document = await api.post(
        "/me/professional/documents",
        json={
            "kind": "tax_registration",
            "storage_key": upload.json()["storage_key"],
            "filename": "036.pdf",
        },
        headers=headers,
    )
    assert document.status_code == 201, document.text
    submitted = await api.post("/me/professional/submit", headers=headers)
    assert submitted.status_code == 200, submitted.text
    approved = await api.post(
        f"/admin/professionals/{professional_id}/approve", headers=ADMIN_HEADERS
    )
    assert approved.status_code == 200, approved.text
    return approved.json()


async def activate_subscription(
    api: AsyncClient, headers: dict[str, str], *, topup_cents: int | None = None
) -> None:
    """Recarga al dia por el mismo camino que produccion: checkout + `invoice.paid`."""
    account = (await api.get("/me/account", headers=headers)).json()
    if account["is_active"]:
        return
    started = await api.post("/me/subscription/checkout", headers=headers)
    assert started.status_code == 200, started.text
    customer_id = parse_qs(urlparse(started.json()["checkout_url"]).query)["customer"][0]
    response = await api.post(
        "/webhooks/stripe",
        content=FakePaymentGateway.subscription_event_payload(
            event_id=f"evt_inv_{uuid4().hex}",
            event_type=PaymentEventType.INVOICE_PAID,
            customer_id=customer_id,
            invoice_id=f"in_{uuid4().hex}",
            amount_cents=topup_cents,
        ),
        headers={"Stripe-Signature": VALID_SIGNATURE},
    )
    assert response.status_code == 200, response.text


async def pay(api: AsyncClient, purchase_id: str, event_id: str = "evt_1") -> None:
    """Simula la confirmacion de Stripe llamando al webhook real."""
    response = await api.post(
        "/webhooks/stripe",
        content=FakePaymentGateway.event_payload(
            event_id=event_id,
            event_type=PaymentEventType.CHECKOUT_COMPLETED,
            purchase_id=UUID(purchase_id),
        ),
        headers={"Stripe-Signature": VALID_SIGNATURE},
    )
    assert response.status_code == 200, response.text
    assert response.json()["handled"] is True


class TestPublicPublication:
    async def test_client_publishes_without_an_account(
        self, api: AsyncClient, carpentry_category: Category
    ) -> None:
        created = await publish_lead(api, carpentry_category)

        assert created["status"] == "published"
        assert created["city"] == "Madrid"
        assert created["province"] == "Madrid"

    async def test_publication_without_consent_is_rejected(
        self, api: AsyncClient, carpentry_category: Category
    ) -> None:
        response = await api.post(
            "/leads",
            json={
                **LEAD_PAYLOAD,
                "category_id": str(carpentry_category.id),
                "consent": {"accepted": False},
            },
        )
        assert response.status_code == 422
        assert response.json()["code"] == "CONSENT_REQUIRED"

    async def test_unknown_postal_code_is_rejected(
        self, api: AsyncClient, carpentry_category: Category
    ) -> None:
        response = await api.post(
            "/leads",
            json={
                **LEAD_PAYLOAD,
                "category_id": str(carpentry_category.id),
                "postal_code": "28999",
            },
        )
        assert response.status_code == 422
        assert response.json()["code"] == "UNKNOWN_POSTAL_CODE"

    async def test_postal_code_outside_madrid_is_rejected(
        self, api: AsyncClient, carpentry_category: Category
    ) -> None:
        # 08001 existe en el catalogo: el rechazo es por cobertura.
        response = await api.post(
            "/leads",
            json={
                **LEAD_PAYLOAD,
                "category_id": str(carpentry_category.id),
                "postal_code": "08001",
            },
        )
        assert response.status_code == 422
        assert response.json()["code"] == "POSTAL_CODE_NOT_COVERED"

    @pytest.mark.parametrize("field", ["property_type", "schedule"])
    async def test_property_type_and_schedule_are_required(
        self, api: AsyncClient, carpentry_category: Category, field: str
    ) -> None:
        payload = {**LEAD_PAYLOAD, "category_id": str(carpentry_category.id)}
        del payload[field]
        response = await api.post("/leads", json=payload)
        assert response.status_code == 422
        assert response.json()["code"] == "VALIDATION_ERROR"

    async def test_service_from_another_category_is_rejected(
        self, api: AsyncClient, carpentry_category: Category
    ) -> None:
        response = await api.post(
            "/leads",
            json={
                **LEAD_PAYLOAD,
                "category_id": str(carpentry_category.id),
                "service_ids": [str(uuid4())],
            },
        )
        assert response.status_code == 422
        assert response.json()["code"] == "INVALID_SERVICE"

    async def test_photo_key_outside_the_leads_prefix_is_rejected(
        self, api: AsyncClient, carpentry_category: Category
    ) -> None:
        response = await api.post(
            "/leads",
            json={
                **LEAD_PAYLOAD,
                "category_id": str(carpentry_category.id),
                "photo_keys": ["../../etc/passwd"],
            },
        )
        assert response.status_code == 422
        assert response.json()["code"] == "VALIDATION_ERROR"

    async def test_short_description_is_rejected(
        self, api: AsyncClient, carpentry_category: Category
    ) -> None:
        response = await api.post(
            "/leads",
            json={
                **LEAD_PAYLOAD,
                "category_id": str(carpentry_category.id),
                "description": "corto",
            },
        )
        assert response.status_code == 422


class TestAuthorization:
    async def test_explorer_requires_authentication(self, api: AsyncClient) -> None:
        response = await api.get("/leads")
        assert response.status_code == 401
        assert response.json()["code"] == "UNAUTHENTICATED"

    async def test_invalid_token_is_rejected(self, api: AsyncClient) -> None:
        response = await api.get("/leads", headers={"Authorization": "Bearer basura"})
        assert response.status_code == 401

    async def test_malformed_authorization_header_is_rejected(self, api: AsyncClient) -> None:
        response = await api.get("/leads", headers={"Authorization": PRO_TOKEN})
        assert response.status_code == 401

    async def test_professional_without_profile_is_told_to_complete_it(
        self, api: AsyncClient, pro_auth: dict[str, str]
    ) -> None:
        response = await api.get("/leads", headers=pro_auth)
        assert response.status_code == 404
        assert response.json()["code"] == "PROFESSIONAL_NOT_FOUND"

    async def test_me_endpoint_reports_missing_profile(
        self, api: AsyncClient, pro_auth: dict[str, str]
    ) -> None:
        response = await api.get("/me", headers=pro_auth)
        assert response.status_code == 200
        body = response.json()
        assert body["email"] == "pro@example.com"
        assert body["role"] == "professional"
        assert body["professional"] is None

    async def test_admin_claim_creates_the_account_as_admin(
        self, api: AsyncClient, admin_auth: dict[str, str]
    ) -> None:
        response = await api.get("/me", headers=admin_auth)
        assert response.status_code == 200
        assert response.json()["role"] == "admin"


async def test_guest_can_browse_available_jobs_without_customer_data(
    api: AsyncClient, carpentry_category: Category
) -> None:
    job = await publish_lead(api, carpentry_category)
    await publish_lead(api, carpentry_category)
    disabled = await publish_lead(api, carpentry_category)
    response = await api.post(f"/admin/leads/{disabled['id']}/disable", headers=ADMIN_HEADERS)
    assert response.status_code == 200

    first = await api.get("/leads/available", params={"limit": 1})
    second = await api.get("/leads/available", params={"limit": 1, "offset": 1})
    assert first.status_code == second.status_code == 200
    assert first.json()["total"] == second.json()["total"] == 2
    items = first.json()["items"] + second.json()["items"]
    assert len({item["id"] for item in items}) == 2
    assert all(
        set(item) == {"id", "category_name", "service_names", "city", "price"} for item in items
    )
    assert (await api.get(f"/leads/{job['id']}")).status_code == 401
    assert (await api.post(f"/leads/{job['id']}/purchase")).status_code == 401


class TestExplorerHidesPii:
    async def test_listing_never_exposes_client_contact(
        self, api: AsyncClient, carpentry_category: Category, pro_auth: dict[str, str]
    ) -> None:
        await publish_lead(api, carpentry_category)
        await create_profile(api, carpentry_category, pro_auth)

        response = await api.get("/leads", headers=pro_auth)
        assert response.status_code == 200
        body = response.text

        assert CLIENT_NAME not in body
        assert CLIENT_PHONE not in body
        assert CLIENT_EMAIL not in body
        assert response.json()["total"] == 1

    async def test_listing_shows_distance_price_and_masked_hints(
        self, api: AsyncClient, carpentry_category: Category, pro_auth: dict[str, str]
    ) -> None:
        await publish_lead(api, carpentry_category)
        await create_profile(api, carpentry_category, pro_auth)

        item = (await api.get("/leads", headers=pro_auth)).json()["items"][0]

        assert item["city"] == "Madrid"
        assert item["postal_code_prefix"] == "28"
        assert item["distance_km"] == pytest.approx(0, abs=1)
        assert item["price"]["amount_cents"] == 500
        # El precio se publica con IVA incluido y su desglose al 21 %.
        assert item["price_breakdown"]["net"]["amount_cents"] == 413
        assert item["price_breakdown"]["vat"]["amount_cents"] == 87
        assert item["price_breakdown"]["rate_percent"] == 21
        assert item["remaining_slots"] == 5
        assert item["purchases_count"] == 0
        assert item["max_purchases"] == 5
        assert item["is_closed"] is False
        assert item["masked_phone"].endswith("44")
        assert item["already_purchased"] is False

    async def test_listing_shows_services_property_type_and_schedule(
        self, api: AsyncClient, carpentry_category: Category, pro_auth: dict[str, str]
    ) -> None:
        wardrobes = carpentry_category.services[1]
        await publish_lead(api, carpentry_category, service_ids=[str(wardrobes.id)])
        await create_profile(api, carpentry_category, pro_auth)

        item = (await api.get("/leads", headers=pro_auth)).json()["items"][0]

        assert [s["name"] for s in item["services"]] == ["Armarios a medida"]
        assert item["property_type"] == "flat"
        assert item["schedule"] == "within_weeks"

    async def test_listing_shows_first_name_and_postal_code_but_no_surname(
        self, api: AsyncClient, carpentry_category: Category, pro_auth: dict[str, str]
    ) -> None:
        await publish_lead(api, carpentry_category)
        await create_profile(api, carpentry_category, pro_auth)

        response = await api.get("/leads", headers=pro_auth)
        item = response.json()["items"][0]

        assert item["client_first_name"] == "Ana"
        assert item["postal_code"] == LEAD_PAYLOAD["postal_code"]
        assert "Lopez" not in response.text

    async def test_detail_hides_contact_before_paying(
        self, api: AsyncClient, carpentry_category: Category, pro_auth: dict[str, str]
    ) -> None:
        created = await publish_lead(api, carpentry_category)
        await create_profile(api, carpentry_category, pro_auth)

        response = await api.get(f"/leads/{created['id']}", headers=pro_auth)
        assert response.status_code == 200
        body = response.json()

        assert body["is_unlocked"] is False
        assert body["contact"] is None
        assert CLIENT_PHONE not in response.text

    async def test_leads_outside_the_radius_are_not_listed(
        self, api: AsyncClient, carpentry_category: Category, pro_auth: dict[str, str]
    ) -> None:
        # Alcala queda a unos 30 km de la base (28001) y el radio es de 25.
        await publish_lead(api, carpentry_category, postal_code="28801")
        await create_profile(api, carpentry_category, pro_auth)

        assert (await api.get("/leads", headers=pro_auth)).json()["total"] == 0

    async def test_widening_the_radius_reveals_farther_leads(
        self, api: AsyncClient, carpentry_category: Category, pro_auth: dict[str, str]
    ) -> None:
        await publish_lead(api, carpentry_category, postal_code="28801")
        await create_profile(api, carpentry_category, pro_auth, service_radius_km=10)

        narrow = await api.get("/leads", headers=pro_auth)
        wide = await api.get("/leads?radius_km=50", headers=pro_auth)

        assert narrow.json()["total"] == 0
        assert wide.json()["total"] == 1


class TestPurchaseFlow:
    async def test_purchase_reserves_and_returns_a_checkout_url(
        self,
        api: AsyncClient,
        carpentry_category: Category,
        pro_auth: dict[str, str],
        fake_gateway: FakePaymentGateway,
    ) -> None:
        created = await publish_lead(api, carpentry_category)
        await create_profile(api, carpentry_category, pro_auth)

        response = await api.post(f"/leads/{created['id']}/purchase", headers=pro_auth)
        assert response.status_code == 201, response.text
        body = response.json()

        assert body["checkout_url"].startswith("https://checkout.test/")
        assert body["amount"]["amount_cents"] == 500
        assert body["expires_at"] is not None
        assert len(fake_gateway.requests) == 1

    async def test_contact_stays_locked_until_the_webhook_confirms(
        self, api: AsyncClient, carpentry_category: Category, pro_auth: dict[str, str]
    ) -> None:
        """Volver de la pasarela no basta: la confirmacion la da Stripe firmada."""
        created = await publish_lead(api, carpentry_category)
        await create_profile(api, carpentry_category, pro_auth)
        await api.post(f"/leads/{created['id']}/purchase", headers=pro_auth)

        detail = await api.get(f"/leads/{created['id']}", headers=pro_auth)
        assert detail.json()["is_unlocked"] is False
        assert detail.json()["purchase"]["status"] == "reserved"

    async def test_paid_purchase_unlocks_the_contact(
        self, api: AsyncClient, carpentry_category: Category, pro_auth: dict[str, str]
    ) -> None:
        created = await publish_lead(api, carpentry_category)
        await create_profile(api, carpentry_category, pro_auth)
        purchase = (await api.post(f"/leads/{created['id']}/purchase", headers=pro_auth)).json()

        await pay(api, purchase["purchase_id"])

        detail = (await api.get(f"/leads/{created['id']}", headers=pro_auth)).json()
        assert detail["is_unlocked"] is True
        assert detail["contact"]["name"] == CLIENT_NAME
        assert detail["contact"]["phone"] == CLIENT_PHONE
        assert detail["contact"]["email"] == CLIENT_EMAIL

    async def test_history_lists_the_unlocked_contact(
        self, api: AsyncClient, carpentry_category: Category, pro_auth: dict[str, str]
    ) -> None:
        created = await publish_lead(api, carpentry_category)
        await create_profile(api, carpentry_category, pro_auth)
        purchase = (await api.post(f"/leads/{created['id']}/purchase", headers=pro_auth)).json()
        await pay(api, purchase["purchase_id"])

        history = (await api.get("/me/purchases", headers=pro_auth)).json()

        assert len(history) == 1
        assert history[0]["is_unlocked"] is True
        assert history[0]["contact"]["phone"] == CLIENT_PHONE
        assert history[0]["purchase"]["status"] == "paid"

    async def test_buying_the_same_lead_twice_is_rejected(
        self, api: AsyncClient, carpentry_category: Category, pro_auth: dict[str, str]
    ) -> None:
        created = await publish_lead(api, carpentry_category)
        await create_profile(api, carpentry_category, pro_auth)
        await api.post(f"/leads/{created['id']}/purchase", headers=pro_auth)

        response = await api.post(f"/leads/{created['id']}/purchase", headers=pro_auth)
        assert response.status_code == 409
        assert response.json()["code"] == "LEAD_ALREADY_PURCHASED"

    async def test_lead_of_another_trade_cannot_be_purchased(
        self, api: AsyncClient, carpentry_category: Category, pro_auth: dict[str, str], api_engine
    ) -> None:
        from sqlalchemy.ext.asyncio import async_sessionmaker

        from app.infrastructure.adapters.db.models import CategoryRow

        factory = async_sessionmaker(api_engine, expire_on_commit=False)
        plumbing = CategoryRow(
            id=uuid4(),
            slug="fontaneria",
            name_es="Fontaneria",
            name_en="Plumbing",
            suggested_lead_price_cents=700,
            currency="EUR",
            active=True,
        )
        async with factory() as session:
            session.add(plumbing)
            await session.commit()

        response = await api.post("/leads", json={**LEAD_PAYLOAD, "category_id": str(plumbing.id)})
        plumbing_lead = response.json()
        await create_profile(api, carpentry_category, pro_auth)

        purchase = await api.post(f"/leads/{plumbing_lead['id']}/purchase", headers=pro_auth)
        assert purchase.status_code == 409
        assert purchase.json()["code"] == "CATEGORY_MISMATCH"


class TestAdminPricing:
    """El precio de un contacto lo pone el admin; el sugerido del oficio es el fallback."""

    async def test_admin_price_is_what_the_professional_sees_and_pays(
        self,
        api: AsyncClient,
        carpentry_category: Category,
        pro_auth: dict[str, str],
        admin_auth: dict[str, str],
        fake_gateway: FakePaymentGateway,
    ) -> None:
        created = await publish_lead(api, carpentry_category)
        await create_profile(api, carpentry_category, pro_auth)

        priced = await api.put(
            f"/admin/leads/{created['id']}/price",
            json={"amount_cents": 2500},
            headers=admin_auth,
        )
        assert priced.status_code == 200, priced.text
        assert priced.json()["sale_price"]["amount_cents"] == 2500
        assert priced.json()["suggested_price"]["amount_cents"] == 500
        assert priced.json()["is_custom"] is True

        item = (await api.get("/leads", headers=pro_auth)).json()["items"][0]
        assert item["price"]["amount_cents"] == 2500
        assert item["category"]["suggested_lead_price"]["amount_cents"] == 500

        purchase = (await api.post(f"/leads/{created['id']}/purchase", headers=pro_auth)).json()
        assert purchase["amount"]["amount_cents"] == 2500
        # Lo que se cobra en la pasarela tiene que ser lo mismo, no el sugerido.
        assert fake_gateway.requests[-1].amount.amount_cents == 2500

    async def test_landing_announces_what_a_professional_pays_not_the_suggestion(
        self,
        api: AsyncClient,
        carpentry_category: Category,
        admin_auth: dict[str, str],
    ) -> None:
        empty = await api.get("/lowest-lead-price")
        assert empty.status_code == 200
        assert empty.json() == {"amount": None}

        created = await publish_lead(api, carpentry_category)
        suggested = await api.get("/lowest-lead-price")
        assert suggested.json()["amount"]["amount_cents"] == 500

        await api.put(
            f"/admin/leads/{created['id']}/price", json={"amount_cents": 1800}, headers=admin_auth
        )
        priced = await api.get("/lowest-lead-price")
        # Solo el importe, y es el que se cobra: el oficio sigue sugiriendo 5 EUR.
        assert list(priced.json()) == ["amount"]
        assert priced.json()["amount"]["amount_cents"] == 1800
        assert CLIENT_PHONE not in priced.text

    async def test_clearing_the_price_returns_to_the_category_suggestion(
        self,
        api: AsyncClient,
        carpentry_category: Category,
        pro_auth: dict[str, str],
        admin_auth: dict[str, str],
    ) -> None:
        created = await publish_lead(api, carpentry_category)
        await create_profile(api, carpentry_category, pro_auth)
        await api.put(
            f"/admin/leads/{created['id']}/price",
            json={"amount_cents": 2500},
            headers=admin_auth,
        )

        cleared = await api.put(
            f"/admin/leads/{created['id']}/price", json={"amount_cents": None}, headers=admin_auth
        )

        assert cleared.json()["is_custom"] is False
        assert cleared.json()["sale_price"]["amount_cents"] == 500
        detail = (await api.get(f"/leads/{created['id']}", headers=pro_auth)).json()
        assert detail["lead"]["price"]["amount_cents"] == 500

    async def test_category_suggestion_does_not_override_a_lead_price(
        self,
        api: AsyncClient,
        carpentry_category: Category,
        pro_auth: dict[str, str],
        admin_auth: dict[str, str],
    ) -> None:
        priced = await publish_lead(api, carpentry_category)
        plain = await publish_lead(api, carpentry_category)
        await create_profile(api, carpentry_category, pro_auth)
        await api.put(
            f"/admin/leads/{priced['id']}/price", json={"amount_cents": 1500}, headers=admin_auth
        )

        response = await api.put(
            f"/admin/categories/{carpentry_category.id}",
            json={
                "name_es": carpentry_category.name_es,
                "name_en": carpentry_category.name_en,
                "suggested_price_cents": 800,
                "sort_order": carpentry_category.sort_order,
                "active": True,
            },
            headers=admin_auth,
        )
        assert response.status_code == 200, response.text
        assert response.json()["suggested_lead_price"]["amount_cents"] == 800

        prices = {
            item["id"]: item["price"]["amount_cents"]
            for item in (await api.get("/leads", headers=pro_auth)).json()["items"]
        }
        assert prices[priced["id"]] == 1500
        assert prices[plain["id"]] == 800

    async def test_a_professional_cannot_change_a_price(
        self, api: AsyncClient, carpentry_category: Category, pro_auth: dict[str, str]
    ) -> None:
        created = await publish_lead(api, carpentry_category)

        response = await api.put(
            f"/admin/leads/{created['id']}/price", json={"amount_cents": 100}, headers=pro_auth
        )

        assert response.status_code == 403
        assert response.json()["code"] == "PERMISSION_DENIED"

    async def test_price_above_the_safety_cap_is_rejected(
        self, api: AsyncClient, carpentry_category: Category, admin_auth: dict[str, str]
    ) -> None:
        created = await publish_lead(api, carpentry_category)

        response = await api.put(
            f"/admin/leads/{created['id']}/price",
            json={"amount_cents": 10_000_000},
            headers=admin_auth,
        )

        assert response.status_code == 422

    async def test_price_in_another_currency_is_rejected(
        self, api: AsyncClient, carpentry_category: Category, admin_auth: dict[str, str]
    ) -> None:
        created = await publish_lead(api, carpentry_category)

        response = await api.put(
            f"/admin/leads/{created['id']}/price",
            json={"amount_cents": 2500, "currency": "USD"},
            headers=admin_auth,
        )

        assert response.status_code == 422
        assert response.json()["code"] == "CURRENCY_MISMATCH"


class TestWebhookSecurity:
    async def test_unsigned_webhook_is_rejected(self, api: AsyncClient) -> None:
        response = await api.post(
            "/webhooks/stripe",
            content=FakePaymentGateway.event_payload(
                event_id="evt_forged", event_type=PaymentEventType.CHECKOUT_COMPLETED
            ),
            headers={"Stripe-Signature": "firma-falsa"},
        )
        assert response.status_code == 401
        assert response.json()["code"] == "UNAUTHENTICATED"

    async def test_replayed_webhook_is_reported_as_duplicate(
        self, api: AsyncClient, carpentry_category: Category, pro_auth: dict[str, str]
    ) -> None:
        created = await publish_lead(api, carpentry_category)
        await create_profile(api, carpentry_category, pro_auth)
        purchase = (await api.post(f"/leads/{created['id']}/purchase", headers=pro_auth)).json()

        payload = FakePaymentGateway.event_payload(
            event_id="evt_replay",
            event_type=PaymentEventType.CHECKOUT_COMPLETED,
            purchase_id=UUID(purchase["purchase_id"]),
        )
        headers = {"Stripe-Signature": VALID_SIGNATURE}

        first = await api.post("/webhooks/stripe", content=payload, headers=headers)
        second = await api.post("/webhooks/stripe", content=payload, headers=headers)

        assert first.json()["handled"] is True
        assert second.json()["duplicate"] is True

        detail = (await api.get(f"/leads/{created['id']}", headers=pro_auth)).json()
        assert detail["lead"]["remaining_slots"] == 4, "solo se debe contar una venta"

    async def test_payment_on_a_closed_purchase_is_refunded_not_rejected_forever(
        self,
        api: AsyncClient,
        carpentry_category: Category,
        pro_auth: dict[str, str],
        fake_gateway: FakePaymentGateway,
    ) -> None:
        """Issue #63: un cobro sobre una compra cerrada respondia 409 en cada reintento.

        Con la BD real: si el reembolso falla, el rollback deshace tambien el registro
        del evento y el reintento de la pasarela lo procesa de verdad.
        """
        created = await publish_lead(api, carpentry_category)
        await create_profile(api, carpentry_category, pro_auth)
        purchase = (await api.post(f"/leads/{created['id']}/purchase", headers=pro_auth)).json()
        purchase_id = UUID(purchase["purchase_id"])
        headers = {"Stripe-Signature": VALID_SIGNATURE}

        expired = await api.post(
            "/webhooks/stripe",
            content=FakePaymentGateway.event_payload(
                event_id="evt_expired",
                event_type=PaymentEventType.CHECKOUT_EXPIRED,
                purchase_id=purchase_id,
            ),
            headers=headers,
        )
        assert expired.status_code == 200, expired.text

        late_payment = FakePaymentGateway.event_payload(
            event_id="evt_late",
            event_type=PaymentEventType.CHECKOUT_COMPLETED,
            purchase_id=purchase_id,
        )
        fake_gateway.fail_on_refund = True
        failed = await api.post("/webhooks/stripe", content=late_payment, headers=headers)
        assert failed.status_code == 503, failed.text

        fake_gateway.fail_on_refund = False
        retried = await api.post("/webhooks/stripe", content=late_payment, headers=headers)
        assert retried.status_code == 200, retried.text
        assert retried.json()["duplicate"] is False
        again = await api.post("/webhooks/stripe", content=late_payment, headers=headers)
        assert again.json()["duplicate"] is True

        assert fake_gateway.payment_refunds == {
            f"late-payment-refund-{purchase_id}": "pi_test_0001"
        }
        detail = (await api.get(f"/leads/{created['id']}", headers=pro_auth)).json()
        assert detail["is_unlocked"] is False
        assert detail["lead"]["remaining_slots"] == 5

    async def test_irrelevant_event_is_acknowledged_but_not_handled(self, api: AsyncClient) -> None:
        response = await api.post(
            "/webhooks/stripe",
            content=FakePaymentGateway.event_payload(
                event_id="evt_noise",
                event_type=PaymentEventType.IGNORED,
                raw_type="customer.updated",
            ),
            headers={"Stripe-Signature": VALID_SIGNATURE},
        )
        assert response.status_code == 200
        assert response.json() == {"received": True, "handled": False, "duplicate": False}


class TestCatalogAndProfile:
    async def test_categories_are_public(
        self, api: AsyncClient, carpentry_category: Category
    ) -> None:
        response = await api.get("/categories")
        assert response.status_code == 200
        assert [c["slug"] for c in response.json()] == ["carpinteria"]

    async def test_categories_list_their_services_in_catalog_order(
        self, api: AsyncClient, carpentry_category: Category
    ) -> None:
        english = await api.get("/categories", headers={"Accept-Language": "en"})
        services = english.json()[0]["services"]
        assert [s["slug"] for s in services] == ["puertas", "armarios"]
        assert services[1]["name"] == "Fitted wardrobes"

    async def test_category_names_follow_accept_language(
        self, api: AsyncClient, carpentry_category: Category
    ) -> None:
        spanish = await api.get("/categories")
        english = await api.get("/categories", headers={"Accept-Language": "en-US,en;q=0.9"})

        assert spanish.json()[0]["name"] == "Carpinteria"
        assert english.json()[0]["name"] == "Carpentry"

    async def test_profile_can_be_updated_without_duplicating(
        self, api: AsyncClient, carpentry_category: Category, pro_auth: dict[str, str]
    ) -> None:
        first = await create_profile(api, carpentry_category, pro_auth)
        second = await create_profile(
            api, carpentry_category, pro_auth, service_radius_km=60, postal_code="28801"
        )

        assert first["id"] == second["id"]
        assert second["service_radius_km"] == 60
        assert second["city"] == "Alcala de Henares"

    async def test_invalid_radius_is_rejected_by_the_schema(
        self, api: AsyncClient, carpentry_category: Category, pro_auth: dict[str, str]
    ) -> None:
        response = await api.put(
            "/me/professional",
            json={
                **PROFILE_PAYLOAD,
                "category_ids": [str(carpentry_category.id)],
                "service_radius_km": 5000,
            },
            headers=pro_auth,
        )
        assert response.status_code == 422

    async def test_profile_requires_at_least_one_trade(
        self, api: AsyncClient, pro_auth: dict[str, str]
    ) -> None:
        response = await api.put(
            "/me/professional",
            json={**PROFILE_PAYLOAD, "category_ids": []},
            headers=pro_auth,
        )
        assert response.status_code == 422

    async def test_postal_code_lookup_is_public(self, api: AsyncClient) -> None:
        response = await api.get("/postal-codes/28001")
        assert response.status_code == 200
        assert response.json()["city"] == "Madrid"

    async def test_presign_returns_upload_target(self, api: AsyncClient) -> None:
        response = await api.post(
            "/leads/photos/presign",
            json={"filename": "cocina.jpg", "content_type": "image/jpeg"},
        )
        assert response.status_code == 200
        assert response.json()["storage_key"].startswith("leads/")


class TestLeadCapOverHttp:
    async def test_sixth_professional_gets_cap_reached(
        self,
        api: AsyncClient,
        carpentry_category: Category,
        fake_tokens: FakeTokenVerifier,
    ) -> None:
        """Cinco compras agotan el lead; la sexta recibe 409 LEAD_CAP_REACHED."""
        created = await publish_lead(api, carpentry_category)

        for index in range(6):
            token = f"token-pro-{index}"
            fake_tokens.register(
                token,
                AuthenticatedIdentity(
                    provider_uid=f"fb-pro-{index}", email=f"pro{index}@example.com"
                ),
            )
            headers = {"Authorization": f"Bearer {token}"}
            await create_profile(api, carpentry_category, headers)

            response = await api.post(f"/leads/{created['id']}/purchase", headers=headers)
            if index < 5:
                assert response.status_code == 201, response.text
                await pay(api, response.json()["purchase_id"], event_id=f"evt_{index}")
            else:
                assert response.status_code == 409
                assert response.json()["code"] == "LEAD_CAP_REACHED"

        # El que se quedo sin plaza sigue viendo el lead, pero como cerrado.
        items = (await api.get("/leads", headers=headers)).json()["items"]
        closed = next(item for item in items if item["id"] == created["id"])
        assert closed["is_closed"] is True
        assert closed["remaining_slots"] == 0
        assert closed["purchases_count"] == 5


class TestClientEmailOverHttp:
    async def test_missing_email_has_its_own_code(
        self, api: AsyncClient, carpentry_category: Category
    ) -> None:
        payload = {**LEAD_PAYLOAD, "category_id": str(carpentry_category.id)}
        for body in (
            {**payload, "client_email": None},
            {k: v for k, v in payload.items() if k != "client_email"},
        ):
            response = await api.post("/leads", json=body)
            assert response.status_code == 422
            assert response.json()["code"] == "CLIENT_EMAIL_REQUIRED"

    async def test_malformed_email_keeps_its_code(
        self, api: AsyncClient, carpentry_category: Category
    ) -> None:
        payload = {**LEAD_PAYLOAD, "category_id": str(carpentry_category.id)}
        response = await api.post("/leads", json={**payload, "client_email": "no-es-un-email"})
        assert response.status_code == 422
        assert response.json()["code"] == "INVALID_EMAIL"


class TestPhoneVerificationOverHttp:
    async def test_without_a_provider_no_code_is_required(
        self, api: AsyncClient, carpentry_category: Category
    ) -> None:
        response = await api.post("/leads/phone-verification", json={"phone": CLIENT_PHONE})
        assert response.status_code == 200
        assert response.json() == {"required": False}
        # Y se publica sin codigo, como hasta ahora.
        await publish_lead(api, carpentry_category)

    @pytest.mark.sms
    async def test_publishing_needs_the_code_from_the_sms(
        self,
        api: AsyncClient,
        carpentry_category: Category,
        fake_phone_verifier: FakePhoneVerifier,
    ) -> None:
        sent = await api.post("/leads/phone-verification", json={"phone": CLIENT_PHONE})
        assert sent.json() == {"required": True}
        assert fake_phone_verifier.sent_to == [CLIENT_PHONE]

        payload = {**LEAD_PAYLOAD, "category_id": str(carpentry_category.id)}
        wrong = await api.post("/leads", json={**payload, "phone_verification_code": "000000"})
        assert wrong.status_code == 422
        assert wrong.json()["code"] == "PHONE_NOT_VERIFIED"

        right = await api.post("/leads", json={**payload, "phone_verification_code": FAKE_CODE})
        assert right.status_code == 201, right.text

    @pytest.mark.sms
    async def test_sms_per_ip_are_capped_even_rotating_a_forged_header(
        self, api: AsyncClient, fake_phone_verifier: FakePhoneVerifier
    ) -> None:
        # Como en Cloud Run: el cliente escribe lo que quiera a la izquierda y el
        # proxy anade su IP real al final. Rotar la parte falsa no abre cupo.
        for attempt in range(10):
            response = await api.post(
                "/leads/phone-verification",
                json={"phone": CLIENT_PHONE},
                headers={"X-Forwarded-For": f"1.2.3.{attempt}, 83.45.12.9"},
            )
            assert response.status_code == 200, response.text

        blocked = await api.post(
            "/leads/phone-verification",
            json={"phone": CLIENT_PHONE},
            headers={"X-Forwarded-For": "9.9.9.9, 83.45.12.9"},
        )
        assert blocked.status_code == 429
        assert blocked.json()["code"] == "TOO_MANY_VERIFICATION_ATTEMPTS"
        assert len(fake_phone_verifier.sent_to) == 10

        other = await api.post(
            "/leads/phone-verification",
            json={"phone": CLIENT_PHONE},
            headers={"X-Forwarded-For": "90.1.2.3"},
        )
        assert other.status_code == 200

    @pytest.mark.sms
    async def test_a_landline_is_rejected_before_sending(
        self, api: AsyncClient, fake_phone_verifier: FakePhoneVerifier
    ) -> None:
        response = await api.post("/leads/phone-verification", json={"phone": "912345678"})
        assert response.status_code == 422
        assert response.json()["code"] == "PHONE_NOT_MOBILE"
        assert fake_phone_verifier.sent_to == []
