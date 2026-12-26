#!/usr/bin/env python
"""Verificacion end-to-end del flujo de compra de un contacto.

Ejercita el recorrido completo contra los servicios REALES que hay en local
(Postgres+PostGIS, emulador de Firebase Auth, adaptador de Stripe) en vez de
fakes, porque los fakes no detectan los desajustes con los SDK: el bug de
`event.data.object` (un StripeObject, no un dict) sobrevivio a toda la suite
unitaria y solo aparecio aqui.

Uso:
    pnpm verify:flow                    # desde la raiz del repo
    pnpm verify:flow -- --keep          # no borra los datos de prueba
    pnpm verify:flow -- --verbose       # muestra los cuerpos de las respuestas
    uv run python -m scripts.verify_purchase_flow   # desde apps/api

Requiere: `pnpm infra:up`, `pnpm api:dev` y el emulador de Firebase Auth.
Sale con codigo 1 en el primer fallo.
"""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import hmac
import json
import re
import sys
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import asyncpg  # type: ignore[import-untyped]
import httpx

API_ROOT = Path(__file__).resolve().parent.parent
ENV_FILE = API_ROOT / ".env"

CLIENT_NAME = "Verificacion Automatica"
CLIENT_PHONE = "+34611000999"
CLIENT_EMAIL = "verificacion@example.test"
POSTAL_CODE = "28001"
CATEGORY_SLUG = "obras-menores"
# Tipo de inmueble y programacion: obligatorios en el formulario publico.
PROJECT_DATA = {"property_type": "flat", "schedule": "within_weeks"}
# Datos de alta del profesional (F02): sin ellos no se puede enviar a revision.
REGISTRATION_DATA = {
    "professional_type": "self_employed",
    "legal_name": "Verificacion Automatica Profesional",
    "tax_id": "12345678Z",
    "address": "Calle de la Verificacion 1, Madrid",
}
DOCUMENT_BYTES = b"%PDF-1.4\n% documento de prueba de verify_purchase_flow\n"
DESCRIPTION = (
    "Lead creado por scripts/verify_purchase_flow.py para comprobar el flujo "
    "de compra de punta a punta. Se borra al terminar."
)

GREEN, RED, YELLOW, DIM, RESET = "\033[32m", "\033[31m", "\033[33m", "\033[2m", "\033[0m"


class VerificationError(AssertionError):
    """Un paso de la verificacion no cumplio lo que se espera del sistema."""


# --------------------------------------------------------------------------
# Utilidades de salida
# --------------------------------------------------------------------------


@dataclass
class Report:
    passed: list[str] = field(default_factory=list)
    skipped: list[str] = field(default_factory=list)

    def ok(self, message: str) -> None:
        self.passed.append(message)
        print(f"  {GREEN}OK{RESET}   {message}")

    def skip(self, message: str, reason: str) -> None:
        self.skipped.append(f"{message} ({reason})")
        print(f"  {YELLOW}SKIP{RESET} {message}{DIM} — {reason}{RESET}")

    def step(self, title: str) -> None:
        print(f"\n{title}")

    def detail(self, message: str) -> None:
        print(f"       {DIM}{message}{RESET}")


def require(condition: bool, message: str) -> None:
    if not condition:
        raise VerificationError(message)


def load_env(path: Path) -> dict[str, str]:
    """Lee el .env del backend para no duplicar configuracion en este script."""
    if not path.exists():
        raise VerificationError(f"No existe {path}. Crealo con: cp .env.example apps/api/.env")
    values: dict[str, str] = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, raw = line.partition("=")
        values[key.strip()] = raw.strip().strip('"').strip("'")
    return values


def upload_base(env: dict[str, str]) -> str:
    """URL sin firma del bucket privado: tiene que responder 403."""
    endpoint = env.get("S3_ENDPOINT_URL", "http://localhost:9000").rstrip("/")
    return f"{endpoint}/{env.get('S3_PRIVATE_BUCKET', 'reforma-hub-private')}"


def delete_private_objects(env: dict[str, str], keys: list[str]) -> None:
    """Borra del bucket privado los documentos que subio este run."""
    if not keys:
        return
    import boto3

    client = boto3.client(
        "s3",
        endpoint_url=env.get("S3_ENDPOINT_URL", "http://localhost:9000"),
        aws_access_key_id=env.get("S3_ACCESS_KEY_ID", ""),
        aws_secret_access_key=env.get("S3_SECRET_ACCESS_KEY", ""),
        region_name=env.get("S3_REGION", "auto"),
    )
    bucket = env.get("S3_PRIVATE_BUCKET", "reforma-hub-private")
    for key in keys:
        client.delete_object(Bucket=bucket, Key=key)


# --------------------------------------------------------------------------
# Clientes
# --------------------------------------------------------------------------


class Emulator:
    """Cliente del emulador de Firebase Auth (no necesita service account)."""

    def __init__(self, client: httpx.AsyncClient, host: str, api_key: str) -> None:
        # El host llega como "127.0.0.1:9099" o "http://127.0.0.1:9099".
        base = host if host.startswith("http") else f"http://{host}"
        self._url = f"{base.rstrip('/')}/identitytoolkit.googleapis.com/v1"
        self._client = client
        self._key = api_key

    async def is_up(self) -> bool:
        try:
            await self._client.get(self._url, timeout=2.0)
        except httpx.HTTPError:
            return False
        return True

    async def sign_up(self, email: str, password: str = "verificacion123") -> str:
        response = await self._client.post(
            f"{self._url}/accounts:signUp?key={self._key}",
            json={"email": email, "password": password, "returnSecureToken": True},
        )
        require(
            response.status_code == 200,
            f"El emulador rechazo el registro de {email}: {response.text}",
        )
        return str(response.json()["idToken"])

    async def sign_up_admin(self, email: str, password: str = "verificacion123") -> str:
        """Registra un usuario con el custom claim `admin`.

        El rol de admin no vive en nuestra BD: lo decide un custom claim de
        Firebase. El emulador permite fijarlo con su API privilegiada, donde
        cualquier bearer vale porque no valida el token.
        """
        created = await self._client.post(
            f"{self._url}/accounts:signUp?key={self._key}",
            json={"email": email, "password": password, "returnSecureToken": True},
        )
        require(
            created.status_code == 200,
            f"El emulador rechazo el registro de {email}: {created.text}",
        )
        uid = created.json()["localId"]

        updated = await self._client.post(
            f"{self._url}/accounts:update",
            json={"localId": uid, "customAttributes": json.dumps({"admin": True})},
            headers={"Authorization": "Bearer owner"},
        )
        require(
            updated.status_code == 200,
            f"No se pudo fijar el claim de admin: {updated.text}",
        )

        # El token del registro se emitio antes del claim: hay que reautenticar.
        signed_in = await self._client.post(
            f"{self._url}/accounts:signInWithPassword?key={self._key}",
            json={"email": email, "password": password, "returnSecureToken": True},
        )
        require(
            signed_in.status_code == 200,
            f"No se pudo reautenticar al admin: {signed_in.text}",
        )
        return str(signed_in.json()["idToken"])


class Api:
    """Cliente del API con salida legible para diagnosticar fallos."""

    def __init__(self, client: httpx.AsyncClient, base_url: str, verbose: bool) -> None:
        self._client = client
        self._base = f"{base_url.rstrip('/')}/api/v1"
        self._verbose = verbose

    async def request(
        self,
        method: str,
        path: str,
        *,
        token: str | None = None,
        json_body: Any | None = None,
        content: bytes | None = None,
        headers: dict[str, str] | None = None,
        expect: int | tuple[int, ...] | None = None,
    ) -> httpx.Response:
        request_headers = dict(headers or {})
        if token:
            request_headers["Authorization"] = f"Bearer {token}"

        response = await self._client.request(
            method,
            f"{self._base}{path}",
            json=json_body,
            content=content,
            headers=request_headers,
        )
        if self._verbose:
            print(
                f"       {DIM}{method} {path} -> {response.status_code} "
                f"{response.text[:300]}{RESET}"
            )
        if expect is not None:
            allowed = (expect,) if isinstance(expect, int) else expect
            require(
                response.status_code in allowed,
                f"{method} {path} devolvio {response.status_code}, se esperaba "
                f"{allowed}. Cuerpo: {response.text[:400]}",
            )
        return response


# --------------------------------------------------------------------------
# Pasos de la verificacion
# --------------------------------------------------------------------------


def sign_stripe_event(payload: str, secret: str) -> str:
    """Construye la cabecera Stripe-Signature igual que la firma Stripe.

    Es solo un HMAC-SHA256 de "timestamp.payload", asi que podemos emitir
    eventos autenticos sin cuenta de Stripe y ejercitar el adaptador real.
    """
    timestamp = int(time.time())
    signature = hmac.new(
        secret.encode(), f"{timestamp}.{payload}".encode(), hashlib.sha256
    ).hexdigest()
    return f"t={timestamp},v1={signature}"


def checkout_completed_event(purchase_id: str, session_id: str, event_id: str) -> str:
    return json.dumps(
        {
            "id": event_id,
            "object": "event",
            "type": "checkout.session.completed",
            "data": {
                "object": {
                    "id": session_id,
                    "object": "checkout.session",
                    # Stripe siempre los envia; sin `payment_status=paid` el adaptador
                    # no desbloquea (issue #64).
                    "mode": "payment",
                    "payment_status": "paid",
                    "payment_intent": f"pi_verify_{uuid.uuid4().hex[:12]}",
                    "amount_total": 500,
                    "currency": "eur",
                    "metadata": {"purchase_id": purchase_id},
                }
            },
        },
        separators=(",", ":"),
    )


def invoice_paid_event(customer_id: str, invoice_id: str, amount_cents: int, event_id: str) -> str:
    """`invoice.paid` de la recarga con la forma de las versiones recientes de la API."""
    now = int(time.time())
    return json.dumps(
        {
            "id": event_id,
            "object": "event",
            "type": "invoice.paid",
            "created": now,
            "data": {
                "object": {
                    "id": invoice_id,
                    "object": "invoice",
                    "customer": customer_id,
                    "amount_paid": amount_cents,
                    "currency": "eur",
                    "parent": {
                        "type": "subscription_details",
                        "subscription_details": {"subscription": f"sub_{customer_id}"},
                    },
                    "lines": {"data": [{"period": {"start": now, "end": now + 30 * 86400}}]},
                }
            },
        },
        separators=(",", ":"),
    )


async def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base-url", default="http://localhost:8010")
    parser.add_argument("--api-key", default="demo-api-key", help="apiKey del emulador")
    parser.add_argument("--keep", action="store_true", help="no borrar los datos de prueba")
    parser.add_argument("--verbose", action="store_true")
    args = parser.parse_args()

    env = load_env(ENV_FILE)
    report = Report()
    run_id = uuid.uuid4().hex[:8]
    created_lead_ids: list[str] = []
    created_emails: list[str] = []
    uploaded_keys: list[str] = []
    role_user_ids: list[uuid.UUID] = []

    dsn = env.get("DATABASE_URL", "").replace("+asyncpg", "")
    require(bool(dsn), "Falta DATABASE_URL en apps/api/.env")
    webhook_secret = env.get("STRIPE_WEBHOOK_SECRET", "")
    require(bool(webhook_secret), "Falta STRIPE_WEBHOOK_SECRET en apps/api/.env")
    stripe_key = env.get("STRIPE_SECRET_KEY", "")
    # Una clave de plantilla no sirve para hablar con Stripe de verdad.
    stripe_configured = bool(re.fullmatch(r"sk_(test|live)_[A-Za-z0-9]{10,}", stripe_key))

    print(f"{DIM}run {run_id} · API {args.base_url}{RESET}")

    async with httpx.AsyncClient(timeout=20.0) as client:
        api = Api(client, args.base_url, args.verbose)
        emulator = Emulator(
            client, env.get("FIREBASE_AUTH_EMULATOR_HOST", "127.0.0.1:9099"), args.api_key
        )
        db = await asyncpg.connect(dsn)

        try:
            # ---------------- 0. Requisitos previos ----------------------
            report.step("0 · Requisitos previos")
            health = await api._client.get(f"{args.base_url}/health", timeout=5.0)
            require(
                health.status_code == 200 and health.json().get("database") is True,
                f"El API no responde o no ve la BD en {args.base_url}/health. "
                "Arrancalo con: pnpm api:dev",
            )
            report.ok("API arriba y conectada a Postgres")

            require(
                await emulator.is_up(),
                "El emulador de Firebase Auth no responde. Arrancalo con:\n"
                "  npx -y firebase-tools emulators:start --only auth "
                "--project reforma-hub-dev --config infra/firebase.json",
            )
            report.ok("Emulador de Firebase Auth arriba")

            categories = (await api.request("GET", "/categories", expect=200)).json()
            require(
                len(categories) > 0,
                "No hay categorias. Carga las semillas con: pnpm api:seed",
            )
            category = next((c for c in categories if c["slug"] == CATEGORY_SLUG), None)
            require(
                category is not None and len(category["services"]) > 0,
                f"Falta la categoria {CATEGORY_SLUG!r} con sus servicios: pnpm api:seed",
            )
            assert category is not None
            service = category["services"][0]
            report.ok(
                f"Catalogo cargado ({len(categories)} categorias; "
                f"{category['name']}: {len(category['services'])} servicios)"
            )

            # ---------------- 1. El cliente publica ----------------------
            report.step("1 · El cliente publica una solicitud (sin cuenta)")
            created = (
                await api.request(
                    "POST",
                    "/leads",
                    json_body={
                        "category_id": category["id"],
                        "title": f"[verify {run_id}] Reparar armario de cocina",
                        "description": DESCRIPTION,
                        "postal_code": POSTAL_CODE,
                        "client_name": CLIENT_NAME,
                        "client_phone": CLIENT_PHONE,
                        "client_email": CLIENT_EMAIL,
                        "photo_keys": [],
                        "service_ids": [service["id"]],
                        **PROJECT_DATA,
                        "consent": {"accepted": True},
                    },
                    expect=201,
                )
            ).json()
            lead_id = created["id"]
            created_lead_ids.append(lead_id)
            require(created["status"] == "published", "El lead no quedo publicado")
            require(created["city"] == "Madrid", f"CP {POSTAL_CODE} no resolvio a Madrid")
            report.ok(f"Lead publicado y geolocalizado en {created['city']}")

            rejected = await api.request(
                "POST",
                "/leads",
                json_body={
                    "category_id": category["id"],
                    "title": f"[verify {run_id}] sin consentimiento",
                    "description": DESCRIPTION,
                    "postal_code": POSTAL_CODE,
                    "client_name": CLIENT_NAME,
                    "client_phone": CLIENT_PHONE,
                    "client_email": CLIENT_EMAIL,
                    "photo_keys": [],
                    **PROJECT_DATA,
                    "consent": {"accepted": False},
                },
                expect=422,
            )
            require(
                rejected.json()["code"] == "CONSENT_REQUIRED",
                f"Sin consentimiento se esperaba CONSENT_REQUIRED, llego "
                f"{rejected.json().get('code')}",
            )
            report.ok("Publicar sin consentimiento se rechaza (CONSENT_REQUIRED)")

            outside = await api.request(
                "POST",
                "/leads",
                json_body={
                    "category_id": category["id"],
                    "title": f"[verify {run_id}] fuera de Madrid",
                    "description": DESCRIPTION,
                    "postal_code": "08001",
                    "client_name": CLIENT_NAME,
                    "client_phone": CLIENT_PHONE,
                    "client_email": CLIENT_EMAIL,
                    "photo_keys": [],
                    **PROJECT_DATA,
                    "consent": {"accepted": True},
                },
                expect=422,
            )
            require(
                outside.json()["code"] == "POSTAL_CODE_NOT_COVERED",
                f"Un CP de Barcelona se esperaba POSTAL_CODE_NOT_COVERED, llego "
                f"{outside.json().get('code')}",
            )
            report.ok("Fuera de la Comunidad de Madrid no se publica (POSTAL_CODE_NOT_COVERED)")

            # ---------------- 2. Consentimiento auditable ----------------
            report.step("2 · Registro auditable del consentimiento (RGPD)")
            consent = await db.fetchrow(
                "SELECT policy_version, ip_address, user_agent, max_recipients "
                "FROM lead_consents WHERE lead_id = $1",
                uuid.UUID(lead_id),
            )
            assert consent is not None, "No se registro el consentimiento del cliente"
            require(
                bool(consent["ip_address"]),
                "El consentimiento no guardo la IP (debe venir del servidor)",
            )
            require(
                bool(consent["user_agent"]),
                "El consentimiento no guardo el user-agent",
            )
            report.ok(
                f"Consentimiento auditado: politica {consent['policy_version']}, "
                f"IP {consent['ip_address']}, {consent['max_recipients']} destinatarios"
            )

            # ---------------- 3. El profesional se registra --------------
            report.step("3 · El profesional se registra y completa su perfil")

            admin_email = f"verify-{run_id}-admin@example.test"
            created_emails.append(admin_email)
            admin_token = await emulator.sign_up_admin(admin_email)

            async def register_professional(
                label: str, *, approve: bool = True
            ) -> tuple[str, uuid.UUID]:
                """Crea cuenta en el emulador + perfil (aprobado por el admin), y devuelve
                token e id."""
                email = f"verify-{run_id}-{label}@example.test"
                created_emails.append(email)
                new_token = await emulator.sign_up(email)
                created_profile = (
                    await api.request(
                        "PUT",
                        "/me/professional",
                        token=new_token,
                        json_body={
                            "business_name": f"{label} Verify {run_id}",
                            "phone": "+34600111222",
                            "postal_code": POSTAL_CODE,
                            "service_radius_km": 25,
                            "category_ids": [category["id"]],
                            **REGISTRATION_DATA,
                        },
                        expect=200,
                    )
                ).json()
                professional_id = uuid.UUID(created_profile["id"])
                if approve:
                    await submit_registration(new_token)
                    await admin_decides(professional_id, "approve")
                return new_token, professional_id

            async def submit_registration(professional_token: str) -> str:
                """Sube el documento DE VERDAD al bucket privado, lo adjunta y envia el alta."""
                upload = (
                    await api.request(
                        "POST",
                        "/me/professional/uploads",
                        token=professional_token,
                        json_body={
                            "purpose": "document",
                            "filename": "036.pdf",
                            "content_type": "application/pdf",
                        },
                        expect=200,
                    )
                ).json()
                put = await api._client.put(
                    upload["upload_url"], content=DOCUMENT_BYTES, headers=upload["headers"]
                )
                require(
                    put.status_code in (200, 204),
                    f"No se pudo subir el documento al bucket privado ({put.status_code}). "
                    "Levanta MinIO con: pnpm infra:up",
                )
                uploaded_keys.append(upload["storage_key"])
                await api.request(
                    "POST",
                    "/me/professional/documents",
                    token=professional_token,
                    json_body={
                        "kind": "tax_registration",
                        "storage_key": upload["storage_key"],
                        "filename": "036.pdf",
                    },
                    expect=201,
                )
                await api.request(
                    "POST", "/me/professional/submit", token=professional_token, expect=200
                )
                return str(upload["storage_key"])

            async def admin_decides(
                professional_id: uuid.UUID, action: str, body: dict[str, Any] | None = None
            ) -> dict[str, Any]:
                response = await api.request(
                    "POST",
                    f"/admin/professionals/{professional_id}/{action}",
                    token=admin_token,
                    json_body=body,
                    expect=200,
                )
                return dict(response.json())

            async def send_signed(payload: str) -> dict[str, Any]:
                response = await api.request(
                    "POST",
                    "/webhooks/stripe",
                    content=payload.encode(),
                    headers={
                        "Stripe-Signature": sign_stripe_event(payload, webhook_secret),
                        "Content-Type": "application/json",
                    },
                    expect=200,
                )
                return dict(response.json())

            async def activate_subscription(
                professional_token: str, professional_id: uuid.UUID, *, topup_cents: int = 0
            ) -> str:
                """Inicia la recarga por el API y la confirma con un `invoice.paid` firmado.

                Sin clave de Stripe la pasarela no puede crear el cliente (503): en ese
                caso se crea la cuenta directamente para poder seguir con el webhook.
                """
                await api.request(
                    "POST",
                    "/me/subscription/checkout",
                    token=professional_token,
                    expect=(200, 503),
                )
                customer_id = await db.fetchval(
                    "SELECT stripe_customer_id FROM professional_accounts "
                    "WHERE professional_id = $1",
                    professional_id,
                )
                if customer_id is None:
                    customer_id = f"cus_verify_{run_id}_{professional_id.hex[:8]}"
                    await db.execute(
                        """
                        INSERT INTO professional_accounts (
                            professional_id, subscription_status, stripe_customer_id,
                            balance_cents, currency, created_at, updated_at
                        ) VALUES ($1, 'none', $2, 0, 'EUR', now(), now())
                        """,
                        professional_id,
                        customer_id,
                    )
                outcome = await send_signed(
                    invoice_paid_event(
                        customer_id,
                        f"in_verify_{run_id}_{uuid.uuid4().hex[:8]}",
                        topup_cents,
                        f"evt_verify_{run_id}_inv_{uuid.uuid4().hex[:8]}",
                    )
                )
                require(outcome["handled"] is True, f"El invoice.paid no se proceso: {outcome}")
                return str(customer_id)

            first_email = f"verify-{run_id}-comprador@example.test"
            created_emails.append(first_email)
            token = await emulator.sign_up(first_email)

            me = (await api.request("GET", "/me", token=token, expect=200)).json()
            require(
                me["email"] == first_email,
                f"El backend no verifico el ID token de Firebase: {me}",
            )
            require(
                me["professional"] is None,
                "Una cuenta nueva no deberia tener perfil profesional",
            )
            report.ok("ID token de Firebase verificado por el backend")

            profile = (
                await api.request(
                    "PUT",
                    "/me/professional",
                    token=token,
                    json_body={
                        "business_name": f"comprador Verify {run_id}",
                        "phone": "+34600111222",
                        "postal_code": POSTAL_CODE,
                        "service_radius_km": 25,
                        "category_ids": [category["id"]],
                        **REGISTRATION_DATA,
                    },
                    expect=200,
                )
            ).json()
            report.ok(
                f"Perfil creado en {profile['city']} con radio {profile['service_radius_km']} km"
            )

            # ---------------- 3a. Validacion del alta ---------------------
            report.step("3a · El alta la valida el admin antes de poder comprar")
            buyer_id = uuid.UUID(profile["id"])
            require(
                profile["verification"]["status"] == "incomplete",
                f"Un perfil nuevo deberia estar incompleto: {profile['verification']}",
            )
            unapproved = await api.request(
                "POST", f"/leads/{lead_id}/purchase", token=token, expect=403
            )
            require(
                unapproved.json()["code"] == "PROFESSIONAL_NOT_APPROVED",
                f"Sin validar se esperaba PROFESSIONAL_NOT_APPROVED, llego "
                f"{unapproved.json().get('code')}",
            )
            report.ok("Sin alta aprobada no se compra (403 PROFESSIONAL_NOT_APPROVED)")

            document_key = await submit_registration(token)
            anonymous = await api._client.get(upload_base(env) + "/" + document_key)
            require(
                anonymous.status_code in (401, 403),
                f"FUGA: el documento de alta se lee sin firma ({anonymous.status_code})",
            )
            report.ok("Documento subido al bucket privado; sin firma responde 403")

            dossier = (
                await api.request(
                    "GET",
                    f"/admin/professionals/{buyer_id}/verification",
                    token=admin_token,
                    expect=200,
                )
            ).json()
            signed = await api._client.get(dossier["documents"][0]["download_url"])
            require(
                signed.status_code == 200 and signed.content == DOCUMENT_BYTES,
                f"La descarga firmada del admin no devolvio el documento ({signed.status_code})",
            )
            report.ok("El admin descarga el documento con la URL firmada del expediente")

            approved = await admin_decides(buyer_id, "approve")
            require(
                approved["verification"]["status"] == "approved",
                f"El alta no quedo aprobada: {approved['verification']}",
            )
            report.ok("Alta aprobada por el admin; queda en la auditoria")

            rejected_token, rejected_id = await register_professional("rechazado", approve=False)
            await submit_registration(rejected_token)
            outcome = await admin_decides(
                rejected_id, "reject", {"reason": "Documento de prueba, no valido"}
            )
            require(
                outcome["professional"]["verification"]["status"] == "rejected"
                and outcome["refunded"] is None,
                f"El rechazo sin cobro no se aplico como se esperaba: {outcome}",
            )
            locked_out = await api.request("GET", "/leads", token=rejected_token, expect=403)
            require(
                locked_out.json()["code"] == "PROFESSIONAL_REJECTED",
                f"Un rechazado no deberia ver solicitudes: {locked_out.json()}",
            )
            report.ok("Rechazado sin cobro previo: nada que reembolsar y deja de ver solicitudes")

            # ---------------- 3b. Recarga mensual -------------------------
            report.step("3b · Sin recarga mensual se ve pero no se compra")
            await api.request("GET", "/leads", token=token, expect=200)
            await api.request("GET", f"/leads/{lead_id}", token=token, expect=200)
            report.ok("Sin recarga el listado y el detalle se ven (sin datos de contacto)")
            gated = await api.request("POST", f"/leads/{lead_id}/purchase", token=token, expect=402)
            require(
                gated.json()["code"] == "SUBSCRIPTION_REQUIRED",
                f"Sin recarga se esperaba SUBSCRIPTION_REQUIRED, llego {gated.json().get('code')}",
            )
            report.ok("Comprar sin recarga devuelve 402 SUBSCRIPTION_REQUIRED")

            started = await api.request(
                "POST", "/me/subscription/checkout", token=token, expect=(200, 409, 503)
            )
            if started.status_code == 200:
                require(
                    started.json()["checkout_url"].startswith("https://"),
                    "Stripe no devolvio una URL de checkout de la recarga",
                )
                report.ok("Checkout de la recarga creado en Stripe (modo suscripcion)")
            else:
                report.skip(
                    "Checkout de la recarga en Stripe",
                    "sin STRIPE_SECRET_KEY de test o sin mensualidad fijada por el admin",
                )
            account = (await api.request("GET", "/me/account", token=token, expect=200)).json()
            require(
                account["is_active"] is False,
                "Iniciar el checkout no debe activar la cuenta: solo el webhook",
            )
            report.ok("Volver del checkout no activa la cuenta")

            customer_id = await activate_subscription(token, buyer_id, topup_cents=0)
            account = (await api.request("GET", "/me/account", token=token, expect=200)).json()
            require(
                account["is_active"] is True and account["status"] == "active",
                f"El invoice.paid firmado no activo la cuenta: {account}",
            )
            report.ok("invoice.paid firmado activa la recarga (adaptador real de Stripe)")

            # ---------------- 4. El explorador oculta la PII -------------
            report.step("4 · El explorador muestra el lead SIN datos de contacto")
            listing = await api.request("GET", "/leads", token=token, expect=200)
            body = listing.text
            for pii in (CLIENT_NAME, CLIENT_PHONE, CLIENT_EMAIL):
                require(
                    pii not in body,
                    f"FUGA DE PII: el explorador expuso {pii!r}",
                )
            item = next((i for i in listing.json()["items"] if i["id"] == lead_id), None)
            assert item is not None, "El lead publicado no aparece en el explorador"
            require(
                item["remaining_slots"] == 5,
                f"Se esperaban 5 plazas libres, hay {item['remaining_slots']}",
            )
            report.ok("Sin nombre completo, telefono ni email en el listado")
            first_name, surname = CLIENT_NAME.split()[0], CLIENT_NAME.split()[-1]
            require(
                item["client_first_name"] == first_name and surname not in body,
                f"Se esperaba solo el nombre de pila {first_name!r}, llego "
                f"{item['client_first_name']!r}",
            )
            require(
                item["postal_code"] == POSTAL_CODE,
                f"Se esperaba el CP completo {POSTAL_CODE}, llego {item['postal_code']!r}",
            )
            breakdown = item["price_breakdown"]
            require(
                breakdown["net"]["amount_cents"] + breakdown["vat"]["amount_cents"]
                == item["price"]["amount_cents"]
                and breakdown["rate_percent"] == 21,
                f"El desglose del IVA no cuadra con el precio: {breakdown}",
            )
            report.ok("Nombre de pila, CP completo y precio con IVA desglosado antes de pagar")
            require(
                [s["id"] for s in item["services"]] == [service["id"]]
                and item["property_type"] == PROJECT_DATA["property_type"]
                and item["schedule"] == PROJECT_DATA["schedule"],
                f"El explorador no muestra servicio, inmueble y programacion: {item}",
            )
            report.ok(
                f"Servicio ({item['services'][0]['name']}), tipo de inmueble y programacion "
                "visibles antes de pagar"
            )
            report.ok(
                f"Datos visibles: {item['client_first_name']}, {item['postal_code']} "
                f"{item['city']}, {item['distance_km']} km, "
                f"{item['price']['formatted']}, {item['remaining_slots']} plazas"
            )

            detail = (await api.request("GET", f"/leads/{lead_id}", token=token, expect=200)).json()
            require(detail["is_unlocked"] is False, "El detalle llego desbloqueado")
            require(detail["contact"] is None, "FUGA DE PII: el detalle trajo contacto")
            report.ok("El detalle mantiene el contacto bloqueado antes de pagar")

            # ---------------- 5. Reserva de plaza ------------------------
            report.step("5 · Reserva de plaza antes de cobrar")
            if stripe_configured:
                purchase = (
                    await api.request(
                        "POST",
                        f"/leads/{lead_id}/purchase",
                        token=token,
                        expect=201,
                    )
                ).json()
                purchase_id = purchase["purchase_id"]
                require(
                    purchase["checkout_url"].startswith("https://"),
                    "Stripe no devolvio una URL de checkout valida",
                )
                report.ok("Sesion de checkout creada en Stripe (clave de test real)")
                session_id = (
                    await db.fetchval(
                        "SELECT stripe_checkout_session_id FROM lead_purchases WHERE id = $1",
                        uuid.UUID(purchase_id),
                    )
                    or f"cs_verify_{run_id}"
                )
            else:
                # Sin clave real, POST /purchase devuelve 503 y libera la plaza (eso
                # tambien se verifica). Para poder seguir con el webhook se inserta
                # la reserva que habria creado el checkout.
                failed = await api.request(
                    "POST", f"/leads/{lead_id}/purchase", token=token, expect=503
                )
                require(
                    failed.json()["code"] == "PAYMENT_GATEWAY_ERROR",
                    f"Sin clave de Stripe se esperaba PAYMENT_GATEWAY_ERROR, llego "
                    f"{failed.json().get('code')}",
                )
                freed = await db.fetchval(
                    "SELECT count(*) FROM lead_purchases WHERE lead_id = $1 "
                    "AND status IN ('reserved','paid','refunded')",
                    uuid.UUID(lead_id),
                )
                require(
                    freed == 0,
                    "Tras fallar la pasarela la plaza siguio ocupada: un fallo de "
                    "infraestructura no debe consumir una de las 3 plazas",
                )
                report.ok("Fallo de pasarela devuelve 503 y libera la plaza al instante")
                report.skip(
                    "Creacion de la sesion de Stripe Checkout",
                    "sin STRIPE_SECRET_KEY de test",
                )

                purchase_id = str(uuid.uuid4())
                session_id = f"cs_verify_{run_id}"
                professional_id = uuid.UUID(profile["id"])
                await db.execute(
                    """
                    INSERT INTO lead_purchases (
                        id, lead_id, professional_id, amount_cents, currency, status,
                        reserved_until, stripe_checkout_session_id, created_at, updated_at
                    ) VALUES ($1, $2, $3, 500, 'EUR', 'reserved',
                              now() + interval '30 minutes', $4, now(), now())
                    """,
                    uuid.UUID(purchase_id),
                    uuid.UUID(lead_id),
                    professional_id,
                    session_id,
                )
                report.detail("reserva insertada directamente para seguir con el webhook")

            # ---------------- 6. El webhook desbloquea -------------------
            report.step("6 · Solo el webhook firmado desbloquea el contacto")
            still_locked = (
                await api.request("GET", f"/leads/{lead_id}", token=token, expect=200)
            ).json()
            require(
                still_locked["is_unlocked"] is False,
                "El contacto se desbloqueo sin confirmacion de pago",
            )
            report.ok("Con la reserva creada, el contacto sigue bloqueado")

            forged = await api.request(
                "POST",
                "/webhooks/stripe",
                content=b'{"id":"evt_forjado","type":"checkout.session.completed"}',
                headers={
                    "Stripe-Signature": "t=1,v1=deadbeef",
                    "Content-Type": "application/json",
                },
                expect=401,
            )
            require(
                forged.json()["code"] == "UNAUTHENTICATED",
                "Una firma forjada deberia dar UNAUTHENTICATED",
            )
            report.ok("Webhook con firma forjada rechazado (401)")

            event_id = f"evt_verify_{run_id}"
            payload = checkout_completed_event(purchase_id, session_id, event_id)
            signature = sign_stripe_event(payload, webhook_secret)
            first = (
                await api.request(
                    "POST",
                    "/webhooks/stripe",
                    content=payload.encode(),
                    headers={
                        "Stripe-Signature": signature,
                        "Content-Type": "application/json",
                    },
                    expect=200,
                )
            ).json()
            require(
                first["handled"] is True,
                f"El webhook firmado no se proceso: {first}",
            )
            report.ok("Webhook firmado procesado (adaptador real de Stripe)")

            # ---------------- 7. Idempotencia ---------------------------
            report.step("7 · Idempotencia ante reenvio de Stripe")
            replay = (
                await api.request(
                    "POST",
                    "/webhooks/stripe",
                    content=payload.encode(),
                    headers={
                        "Stripe-Signature": signature,
                        "Content-Type": "application/json",
                    },
                    expect=200,
                )
            ).json()
            require(
                replay["duplicate"] is True and replay["handled"] is False,
                f"El reenvio deberia marcarse como duplicado: {replay}",
            )
            count = await db.fetchval(
                "SELECT purchases_count FROM leads WHERE id = $1", uuid.UUID(lead_id)
            )
            require(
                count == 1,
                f"El contador del lead se incremento {count} veces con un solo pago",
            )
            report.ok("Reenvio marcado como duplicado y contador incrementado una vez")

            # ---------------- 8. Contacto desbloqueado ------------------
            report.step("8 · El contacto queda desbloqueado para quien pago")
            unlocked = (
                await api.request("GET", f"/leads/{lead_id}", token=token, expect=200)
            ).json()
            require(unlocked["is_unlocked"] is True, "El pago no desbloqueo el contacto")
            require(
                unlocked["contact"]["phone"] == CLIENT_PHONE,
                f"El telefono desbloqueado no coincide: {unlocked['contact']}",
            )
            require(
                unlocked["lead"]["remaining_slots"] == 4,
                f"Tras una venta deberian quedar 4 plazas, quedan "
                f"{unlocked['lead']['remaining_slots']}",
            )
            report.ok("Contacto completo visible y una plaza consumida")

            history = (await api.request("GET", "/me/purchases", token=token, expect=200)).json()
            entry = next((e for e in history if e["lead_id"] == lead_id), None)
            assert entry is not None, "La compra no aparece en el historial"
            require(
                entry["purchase"]["status"] == "paid" and entry["is_unlocked"],
                f"La entrada del historial no refleja el pago: {entry['purchase']}",
            )
            report.ok("La compra aparece como pagada en 'Mis contactos'")

            # ---------------- 9. Otro profesional no ve la PII ----------
            report.step("9 · La compra de uno no desbloquea para otro")
            other_token, other_professional_id = await register_professional("segundo")
            await activate_subscription(other_token, other_professional_id)
            other_detail = (
                await api.request("GET", f"/leads/{lead_id}", token=other_token, expect=200)
            ).json()
            require(
                other_detail["is_unlocked"] is False and other_detail["contact"] is None,
                "FUGA DE PII: otro profesional vio el contacto sin pagarlo",
            )
            report.ok("El segundo profesional sigue viendo el contacto bloqueado")

            # ---------------- 10. Lead capping --------------------------
            report.step("10 · El lead se agota a las 5 compras")
            # Ya hay 1 venta pagada (la del webhook). Se rellenan las 4 restantes con
            # profesionales distintos: el indice unico parcial impide que un mismo
            # profesional ocupe dos plazas del mismo lead.
            fillers = [other_professional_id]
            for name in ("tercero", "cuarto", "quinto"):
                fillers.append((await register_professional(name))[1])
            for index, professional in enumerate(fillers, start=2):
                await db.execute(
                    """
                    INSERT INTO lead_purchases (
                        id, lead_id, professional_id, amount_cents, currency, status,
                        paid_at, stripe_checkout_session_id, created_at, updated_at
                    ) VALUES ($1, $2, $3, 500, 'EUR', 'paid', now(), $4, now(), now())
                    """,
                    uuid.uuid4(),
                    uuid.UUID(lead_id),
                    professional,
                    f"cs_verify_{run_id}_{index}",
                )
            await db.execute(
                """
                UPDATE leads
                SET purchases_count = (
                        SELECT count(*) FROM lead_purchases
                        WHERE lead_id = $1 AND status IN ('paid','refunded')
                    )
                WHERE id = $1
                """,
                uuid.UUID(lead_id),
            )
            await db.execute(
                "UPDATE leads SET status = 'exhausted' "
                "WHERE id = $1 AND purchases_count >= max_purchases",
                uuid.UUID(lead_id),
            )
            sold = await db.fetchval(
                "SELECT purchases_count FROM leads WHERE id = $1", uuid.UUID(lead_id)
            )
            require(
                sold == 5,
                f"El escenario del cap necesita 5 ventas registradas, hay {sold}",
            )
            report.ok("Cinco plazas vendidas: el lead queda agotado")

            fourth_token, fourth_professional_id = await register_professional("sobrante")
            await activate_subscription(fourth_token, fourth_professional_id)
            capped = await api.request(
                "POST", f"/leads/{lead_id}/purchase", token=fourth_token, expect=409
            )
            require(
                capped.json()["code"] == "LEAD_CAP_REACHED",
                f"Se esperaba LEAD_CAP_REACHED, llego {capped.json().get('code')}",
            )
            report.ok("El profesional que sobra recibe 409 LEAD_CAP_REACHED")

            exhausted_listing = (
                await api.request("GET", "/leads", token=fourth_token, expect=200)
            ).json()
            closed = next((i for i in exhausted_listing["items"] if i["id"] == lead_id), None)
            require(
                closed is not None and closed["is_closed"] and closed["remaining_slots"] == 0,
                f"El lead agotado deberia verse como cerrado en el explorador: {closed}",
            )
            report.ok("El lead agotado sigue en el explorador, marcado como cerrado")

            # ---------------- 11. Precio por lead (solo admin) ----------
            report.step("11 · El admin fija el precio de un contacto")
            priced = (
                await api.request(
                    "POST",
                    "/leads",
                    json_body={
                        "category_id": category["id"],
                        "title": f"[verify {run_id}] Lead con precio propio",
                        "description": DESCRIPTION,
                        "postal_code": POSTAL_CODE,
                        "client_name": CLIENT_NAME,
                        "client_phone": CLIENT_PHONE,
                        "client_email": CLIENT_EMAIL,
                        "photo_keys": [],
                        **PROJECT_DATA,
                        "consent": {"accepted": True},
                    },
                    expect=201,
                )
            ).json()
            created_lead_ids.append(priced["id"])

            # Un profesional no puede tocar precios aunque conozca la ruta.
            forbidden = await api.request(
                "GET", f"/admin/leads/{priced['id']}/price", token=token, expect=403
            )
            require(
                forbidden.json()["code"] == "PERMISSION_DENIED",
                f"Sin rol admin se esperaba PERMISSION_DENIED, llego "
                f"{forbidden.json().get('code')}",
            )
            report.ok("Un profesional recibe 403 en los endpoints de precio")

            initial = (
                await api.request(
                    "GET",
                    f"/admin/leads/{priced['id']}/price",
                    token=admin_token,
                    expect=200,
                )
            ).json()
            require(
                initial["is_custom"] is False,
                "Un lead nuevo no deberia tener precio propio",
            )
            require(
                initial["sale_price"]["amount_cents"] == initial["suggested_price"]["amount_cents"],
                f"Sin precio propio se cobra el sugerido: {initial}",
            )
            report.ok(
                f"Sin precio propio se cobra el sugerido del oficio "
                f"({initial['suggested_price']['formatted']})"
            )

            overridden = (
                await api.request(
                    "PUT",
                    f"/admin/leads/{priced['id']}/price",
                    token=admin_token,
                    json_body={"amount_cents": 1500, "currency": "EUR"},
                    expect=200,
                )
            ).json()
            require(
                overridden["is_custom"] is True
                and overridden["sale_price"]["amount_cents"] == 1500,
                f"El precio propio no se aplico: {overridden}",
            )
            require(
                overridden["suggested_price"]["amount_cents"]
                == initial["suggested_price"]["amount_cents"],
                "Fijar el precio de un lead no debe cambiar el sugerido del oficio",
            )
            report.ok("El admin fija 15.00 € sin tocar el sugerido del oficio")

            # Lo que ve el profesional debe ser el precio de venta, no el sugerido.
            seen = (
                await api.request("GET", f"/leads/{priced['id']}", token=token, expect=200)
            ).json()
            require(
                seen["lead"]["price"]["amount_cents"] == 1500,
                f"El explorador sigue mostrando el precio viejo: {seen['lead']['price']}",
            )
            report.ok("El profesional ve el precio fijado por el admin")

            cleared = (
                await api.request(
                    "PUT",
                    f"/admin/leads/{priced['id']}/price",
                    token=admin_token,
                    json_body={"amount_cents": None, "currency": None},
                    expect=200,
                )
            ).json()
            require(
                cleared["is_custom"] is False
                and cleared["sale_price"]["amount_cents"]
                == initial["suggested_price"]["amount_cents"],
                f"Borrar el precio propio no devolvio al sugerido: {cleared}",
            )
            report.ok("Borrar el precio propio devuelve el lead al sugerido")

            rejected_price = await api.request(
                "PUT",
                f"/admin/leads/{priced['id']}/price",
                token=admin_token,
                json_body={"amount_cents": 10_000_000, "currency": "EUR"},
                expect=(422, 400),
            )
            report.detail(f"tope de precio respetado ({rejected_price.json().get('code')})")
            report.ok("Un precio absurdo se rechaza (red contra el error de tecleo)")

            # ---------------- 12. Compra con saldo de la recarga --------
            report.step("12 · La recarga abona saldo y el saldo paga contactos")
            topup_invoice = f"in_verify_{run_id}_topup"
            topup = invoice_paid_event(
                customer_id, topup_invoice, 1800, f"evt_verify_{run_id}_topup_1"
            )
            await send_signed(topup)
            # El mismo cobro reenviado con otro event_id no debe abonarse dos veces.
            await send_signed(
                invoice_paid_event(customer_id, topup_invoice, 1800, f"evt_verify_{run_id}_topup_2")
            )
            account = (await api.request("GET", "/me/account", token=token, expect=200)).json()
            require(
                account["balance"]["amount_cents"] == 1800,
                f"La recarga reenviada se abono dos veces o no se abono: {account['balance']}",
            )
            report.ok("Recarga de 18,00 € abonada una sola vez pese al reenvio")

            # Tras borrar el precio propio, el lead vuelve al sugerido del oficio.
            price_cents = cleared["sale_price"]["amount_cents"]
            paid = (
                await api.request(
                    "POST", f"/leads/{priced['id']}/purchase", token=token, expect=201
                )
            ).json()
            require(
                paid["paid_with_credit"] is True and paid["checkout_url"] is None,
                f"Con saldo suficiente no deberia abrirse checkout: {paid}",
            )
            unlocked_with_credit = (
                await api.request("GET", f"/leads/{priced['id']}", token=token, expect=200)
            ).json()
            require(
                unlocked_with_credit["is_unlocked"] is True,
                "Pagar con saldo no desbloqueo el contacto",
            )
            account = (await api.request("GET", "/me/account", token=token, expect=200)).json()
            require(
                account["balance"]["amount_cents"] == 1800 - price_cents,
                f"El saldo no se desconto bien: {account['balance']}",
            )
            report.ok(
                f"Contacto pagado con saldo sin pasar por Stripe; queda "
                f"{account['balance']['formatted']}"
            )

            # ---------------- 13. Roles desde el panel -------------------
            report.step("13 · El admin da y quita el rol desde el panel")
            role_email = f"verify-{run_id}-rol@example.test"
            created_emails.append(role_email)
            role_token = await emulator.sign_up(role_email)
            role_user_id = (await api.request("GET", "/me", token=role_token, expect=200)).json()[
                "user_id"
            ]
            role_user_ids.append(uuid.UUID(role_user_id))
            await api.request("GET", "/admin/metrics", token=role_token, expect=403)

            await api.request(
                "PUT",
                f"/admin/users/{role_user_id}/role",
                token=admin_token,
                json_body={"role": "admin", "note": f"verify {run_id}"},
                expect=200,
            )
            # El mismo ID token, sin claim de admin: el rol se lee de la BD.
            await api.request("GET", "/admin/metrics", token=role_token, expect=200)
            report.ok("Promovido desde el panel: es admin sin renovar su token de Firebase")

            await api.request(
                "PUT",
                f"/admin/users/{role_user_id}/role",
                token=admin_token,
                json_body={"role": "professional"},
                expect=200,
            )
            await api.request("GET", "/admin/metrics", token=role_token, expect=403)
            report.ok("Degradado: pierde el acceso en su siguiente peticion")

            admin_user_id = (await api.request("GET", "/me", token=admin_token, expect=200)).json()[
                "user_id"
            ]
            own = await api.request(
                "PUT",
                f"/admin/users/{admin_user_id}/role",
                token=admin_token,
                json_body={"role": "professional"},
                expect=409,
            )
            require(
                own.json()["code"] == "CANNOT_CHANGE_OWN_ROLE",
                f"Se esperaba CANNOT_CHANGE_OWN_ROLE, llego {own.json().get('code')}",
            )
            events = (
                await api.request(
                    "GET",
                    f"/admin/users/{role_user_id}/role-events",
                    token=admin_token,
                    expect=200,
                )
            ).json()
            require(
                len(events) == 2 and all(e["actor_user_id"] == admin_user_id for e in events),
                f"Se esperaban 2 cambios de rol hechos por el admin, llego {events}",
            )
            report.ok("Nadie se cambia su propio rol; cada cambio queda auditado con su autor")

        except VerificationError as error:
            print(f"\n  {RED}FALLO{RESET} {error}")
            print(
                f"\n{RED}Verificacion interrumpida.{RESET} "
                f"{len(report.passed)} comprobaciones pasaron antes del fallo."
            )
            return 1
        except (httpx.HTTPError, asyncpg.PostgresError) as error:
            print(f"\n  {RED}ERROR{RESET} {type(error).__name__}: {error}")
            return 1
        finally:
            if args.keep:
                print(f"\n{DIM}--keep: se conservan los datos del run {run_id}{RESET}")
            else:
                await cleanup(db, created_lead_ids, run_id, role_user_ids)
                delete_private_objects(env, uploaded_keys)
                print(f"\n{DIM}datos de prueba del run {run_id} eliminados{RESET}")
            await db.close()

    print(
        f"\n{GREEN}Flujo de compra verificado.{RESET} "
        f"{len(report.passed)} comprobaciones OK, {len(report.skipped)} omitidas."
    )
    if report.skipped:
        print(f"\n{YELLOW}No verificado contra el servicio real:{RESET}")
        for item in report.skipped:
            print(f"  · {item}")
        print(
            f"{DIM}Configura STRIPE_SECRET_KEY (clave de test) en apps/api/.env "
            f"para cubrirlo.{RESET}"
        )
    return 0


async def cleanup(
    db: asyncpg.Connection, lead_ids: list[str], run_id: str, user_ids: list[uuid.UUID]
) -> None:
    """Borra lo que creo este run. Los usuarios del emulador se van al pararlo."""
    for user_id in user_ids:
        # Sus `user_role_events` caen en cascada.
        await db.execute("DELETE FROM users WHERE id = $1", user_id)
    run_professionals = "SELECT id FROM professionals WHERE business_name LIKE $1"
    for table in ("invoices", "credit_entries", "professional_accounts"):
        await db.execute(
            f"DELETE FROM {table} WHERE professional_id IN ({run_professionals})",
            f"%Verify {run_id}%",
        )
    for lead_id in lead_ids:
        await db.execute("DELETE FROM lead_purchases WHERE lead_id = $1", uuid.UUID(lead_id))
        await db.execute("DELETE FROM leads WHERE id = $1", uuid.UUID(lead_id))
    await db.execute(
        "DELETE FROM processed_payment_events WHERE event_id LIKE $1",
        f"evt_verify_{run_id}%",
    )
    await db.execute(
        """
        DELETE FROM users WHERE id IN (
            SELECT user_id FROM professionals WHERE business_name LIKE $1
        )
        """,
        f"%Verify {run_id}%",
    )


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
