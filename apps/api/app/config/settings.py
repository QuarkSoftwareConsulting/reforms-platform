"""Configuracion de la aplicacion (12-factor: todo por variables de entorno)."""

from __future__ import annotations

from functools import lru_cache
from typing import Literal
from urllib.parse import urlparse

from pydantic import Field, computed_field, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from app.domain.models import policy_covers_public_preview


def _is_unset(value: str) -> bool:
    """Vacio o el valor de ejemplo de `.env.example` (`sk_test_xxx`, `whsec_xxx`...).

    Copiar `.env.example` deja esos valores: no estan vacios, pero con ellos Stripe
    rechaza la clave y cada webhook falla la firma. Contaban como configurados.
    """
    return not value.strip() or value.strip().endswith("_xxx")


CRON_TOKEN_MIN_LENGTH = 32
UNSUBSCRIBE_SECRET_MIN_LENGTH = 32


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env", env_file_encoding="utf-8", extra="ignore", case_sensitive=False
    )

    # ------------------------------- General -----------------------------
    environment: Literal["development", "test", "staging", "production"] = "development"
    log_level: str = "INFO"
    api_prefix: str = "/api/v1"

    # ------------------------------- Base de datos -----------------------
    database_url: str = "postgresql+asyncpg://reforma:reforma@localhost:5433/reforma_hub"
    test_database_url: str = "postgresql+asyncpg://reforma:reforma@localhost:5434/reforma_hub_test"
    db_pool_size: int = 10
    db_max_overflow: int = 5
    db_echo: bool = False

    # ------------------------------- Web / CORS --------------------------
    public_web_url: str = "http://localhost:3010"
    # URL publica del API: la cabecera `List-Unsubscribe` de los correos apunta aqui (la baja
    # de un clic es un POST del cliente de correo, no pasa por la web).
    public_api_url: str = "http://localhost:8010"
    cors_origins: str = "http://localhost:3010"

    # ------------------------------- Reglas de negocio -------------------
    lead_max_purchases: int = Field(default=5, ge=1, le=10)
    purchase_reservation_ttl_minutes: int = Field(default=30, ge=5, le=1440)
    default_lead_price_cents: int = Field(default=500, gt=0)
    default_currency: str = "EUR"
    privacy_policy_version: str = "2026-09-v2"
    # Prefijos de CP donde se pueden publicar solicitudes. Etapa 1: Comunidad de Madrid.
    covered_postal_prefixes: str = "28"
    # Verificacion del movil del cliente por SMS antes de publicar. "disabled" publica
    # sin codigo; "console" escribe el codigo en el log (solo desarrollo); "twilio"
    # envia el SMS con Twilio Verify.
    phone_verification_backend: Literal["disabled", "console", "twilio"] = "disabled"
    # Correo transaccional: "disabled" no envia nada; "console" lo escribe en el log (solo
    # desarrollo); "sendgrid" lo envia con SendGrid.
    email_backend: Literal["disabled", "console", "sendgrid"] = "disabled"
    # Tope de correos de cuenta (restablecer contrasena) por IP y hora.
    auth_email_per_ip_hourly: int = Field(default=10, ge=1, le=1000)
    # Y por destinatario: sin esto, quien rota de IP inunda el buzon de otra persona y daña
    # la reputacion del remitente. Al superarlo se responde igual (204), sin enviar.
    auth_email_per_recipient_hourly: int = Field(default=3, ge=1, le=100)
    # Tope de SMS por IP y hora, contra el "SMS pumping". Holgado para una oficina o
    # una red movil con NAT compartido; el proveedor limita ademas por telefono.
    phone_verification_per_ip_hourly: int = Field(default=10, ge=1, le=1000)
    # Proxies propios que anaden su IP a X-Forwarded-For. Cloud Run sin balanceador
    # anade uno; con un balanceador delante serian dos. La IP del cliente es la que
    # esta a esa distancia desde la derecha: las de la izquierda las escribe el cliente.
    trusted_proxy_hops: int = Field(default=1, ge=0, le=5)
    enforce_category_match: bool = True

    # ------------------------------- Stripe ------------------------------
    stripe_secret_key: str = ""
    stripe_webhook_secret: str = ""

    # ------------------------------- Jobs internos -----------------------
    # Secreto de `X-Cron-Token` para los endpoints /internal/jobs/*. Vacio = esos
    # endpoints responden 404 (apagados).
    cron_token: str = ""

    # ------------------------------- Avisos por correo -------------------
    # Clave con la que se firman los enlaces de baja del resumen diario. Vacia solo vale en
    # development y test (clave fija de desarrollo); en staging y produccion es obligatoria.
    unsubscribe_token_secret: str = ""

    # ------------------------------- Twilio ------------------------------
    # API Key (SID `SK...` + secreto) y el servicio de Verify (`VA...`).
    twilio_api_key_sid: str = ""
    twilio_api_key_secret: str = ""
    twilio_verify_service_sid: str = ""

    # ------------------------------- SendGrid ----------------------------
    # API key con permiso solo de Mail Send. En produccion viene de Secret Manager.
    sendgrid_api_key: str = ""
    # Remitente (dominio verificado en Sender Authentication) y direccion de respuesta.
    email_from_address: str = ""
    email_from_name: str = "Voy a Reformar"
    email_reply_to: str = ""

    # ------------------------------- Firebase ----------------------------
    firebase_project_id: str = ""
    firebase_credentials_json: str = ""
    google_application_credentials: str = ""
    firebase_auth_emulator_host: str = ""

    # ------------------------------- Almacenamiento ----------------------
    storage_backend: Literal["s3", "gcs"] = "s3"
    gcs_bucket: str = ""
    # Bucket PRIVADO de los documentos de alta del profesional (DNI, modelos de
    # Hacienda). Sin acceso publico: solo descargas firmadas para el admin.
    gcs_private_bucket: str = ""
    gcs_signed_url_expires_seconds: int = Field(default=900, ge=1, le=604800)
    s3_endpoint_url: str = "http://localhost:9000"
    s3_public_base_url: str = "http://localhost:9000/reforma-hub-dev"
    s3_bucket: str = "reforma-hub-dev"
    s3_private_bucket: str = "reforma-hub-private"
    s3_region: str = "auto"
    s3_access_key_id: str = ""
    s3_secret_access_key: str = ""
    s3_presign_expires_seconds: int = 900

    @model_validator(mode="after")
    def _validate_storage(self) -> Settings:
        if self.storage_backend == "gcs" and not self.gcs_bucket.strip():
            raise ValueError("GCS_BUCKET es obligatorio con STORAGE_BACKEND=gcs")
        if self.storage_backend == "gcs" and not self.gcs_private_bucket.strip():
            raise ValueError("GCS_PRIVATE_BUCKET es obligatorio con STORAGE_BACKEND=gcs")
        private = (
            self.gcs_private_bucket if self.storage_backend == "gcs" else self.s3_private_bucket
        )
        public = self.gcs_bucket if self.storage_backend == "gcs" else self.s3_bucket
        if private.strip() == public.strip():
            # Con el mismo bucket los documentos de identidad serian publicos.
            raise ValueError("El bucket privado de documentos no puede ser el publico")
        if self.storage_backend == "gcs" and self.google_application_credentials:
            raise ValueError("GCS requiere ADC del runtime, sin GOOGLE_APPLICATION_CREDENTIALS")
        return self

    @model_validator(mode="after")
    def _validate_privacy_policy(self) -> Settings:
        # Sin esto, subir la version y olvidar declararla en el dominio apagaria la
        # vista previa de todos los leads nuevos sin que nadie se entere.
        if not policy_covers_public_preview(self.privacy_policy_version):
            raise ValueError(
                f"PRIVACY_POLICY_VERSION={self.privacy_policy_version} no figura en "
                "PUBLIC_PREVIEW_POLICY_VERSIONS: declara si cubre la vista previa del lead"
            )
        return self

    @model_validator(mode="after")
    def _validate_phone_verification(self) -> Settings:
        if self.phone_verification_backend == "console" and self.environment not in {
            "development",
            "test",
        }:
            raise ValueError(
                "PHONE_VERIFICATION_BACKEND=console escribe los codigos en el log: "
                "solo se permite en development y test"
            )
        if self.phone_verification_backend == "twilio":
            # Mejor no arrancar que descubrirlo cuando el primer cliente pide su SMS.
            if not self.twilio_api_key_sid.strip().startswith("SK"):
                raise ValueError("TWILIO_API_KEY_SID (SK...) es obligatorio con Twilio")
            if _is_unset(self.twilio_api_key_secret):
                raise ValueError("TWILIO_API_KEY_SECRET es obligatorio con Twilio")
            if not self.twilio_verify_service_sid.strip().startswith("VA"):
                raise ValueError("TWILIO_VERIFY_SERVICE_SID (VA...) es obligatorio con Twilio")
        return self

    @field_validator("cron_token")
    @classmethod
    def _clean_cron_token(cls, value: str) -> str:
        # Un secreto creado con `echo` lleva salto de linea; el cliente HTTP lo recorta
        # y nunca coincidiria (401 permanente y silencioso).
        value = value.strip()
        if value and len(value) < CRON_TOKEN_MIN_LENGTH:
            raise ValueError(
                f"CRON_TOKEN debe tener al menos {CRON_TOKEN_MIN_LENGTH} caracteres "
                "(openssl rand -hex 32)"
            )
        return value

    @model_validator(mode="after")
    def _validate_email(self) -> Settings:
        if self.email_backend == "console" and self.environment not in {"development", "test"}:
            raise ValueError(
                "EMAIL_BACKEND=console no envia nada: solo se permite en development y test"
            )
        if self.email_backend == "sendgrid":
            # Mejor no arrancar que descubrirlo cuando falle el primer aviso.
            if _is_unset(self.sendgrid_api_key) or not self.sendgrid_api_key.strip().startswith(
                "SG."
            ):
                raise ValueError("SENDGRID_API_KEY (SG...) es obligatorio con SendGrid")
            if "@" not in self.email_from_address:
                raise ValueError("EMAIL_FROM_ADDRESS es obligatorio con SendGrid")
        return self

    @field_validator("log_level")
    @classmethod
    def _upper(cls, value: str) -> str:
        return value.upper()

    @computed_field  # type: ignore[prop-decorator]
    @property
    def cors_origin_list(self) -> list[str]:
        return [origin.strip() for origin in self.cors_origins.split(",") if origin.strip()]

    @computed_field  # type: ignore[prop-decorator]
    @property
    def is_production(self) -> bool:
        return self.environment == "production"

    @computed_field  # type: ignore[prop-decorator]
    @property
    def uses_auth_emulator(self) -> bool:
        return bool(self.firebase_auth_emulator_host)

    @property
    def sync_database_url(self) -> str:
        """Version sincrona (psycopg) que necesita Alembic para autogenerar."""
        return self.database_url.replace("+asyncpg", "")

    def unconfigured_payment_secrets(self) -> list[str]:
        """Secretos de Stripe sin valor real: sin ellos no se cobra ni se confirma nada."""
        return [
            name
            for name, value in (
                ("STRIPE_SECRET_KEY", self.stripe_secret_key),
                ("STRIPE_WEBHOOK_SECRET", self.stripe_webhook_secret),
            )
            if _is_unset(value)
        ]

    def _assert_public_web_url(self) -> None:
        """En staging y produccion, `PUBLIC_WEB_URL` es el dominio real y con https.

        De ella salen los enlaces de los correos (restablecer contrasena, verificar email),
        el logo y las URLs de retorno de Stripe. Su valor por defecto es `localhost`: si
        faltara, los usuarios recibirian enlaces que no abren nada, y nada lo avisaria.
        """
        if self.environment not in {"staging", "production"}:
            return
        url = urlparse(self.public_web_url.strip())
        if url.scheme != "https" or url.hostname in {None, "localhost", "127.0.0.1", "::1"}:
            raise RuntimeError(
                "PUBLIC_WEB_URL debe ser el dominio publico con https en "
                f"{self.environment} (ahora: {self.public_web_url!r})"
            )

    def _assert_unsubscribe_links(self) -> None:
        """En staging y produccion los enlaces de baja se firman con una clave propia.

        Con la clave de desarrollo cualquiera podria fabricar el enlace de baja de otro
        profesional; y con `PUBLIC_API_URL` en localhost la baja de un clic del cliente de
        correo no llegaria a ningun sitio.
        """
        if self.environment not in {"staging", "production"}:
            return
        if len(self.unsubscribe_token_secret.strip()) < UNSUBSCRIBE_SECRET_MIN_LENGTH:
            raise RuntimeError(
                f"UNSUBSCRIBE_TOKEN_SECRET debe tener al menos {UNSUBSCRIBE_SECRET_MIN_LENGTH} "
                f"caracteres en {self.environment} (openssl rand -hex 32)"
            )
        url = urlparse(self.public_api_url.strip())
        if url.scheme != "https" or url.hostname in {None, "localhost", "127.0.0.1", "::1"}:
            raise RuntimeError(
                "PUBLIC_API_URL debe ser el dominio publico del API con https en "
                f"{self.environment} (ahora: {self.public_api_url!r})"
            )

    def _assert_email_backend(self) -> None:
        """En staging y produccion el correo tiene que estar activo.

        Con `disabled`, restablecer la contrasena responde "enviado" y no llega nada: el
        usuario se queda sin poder entrar y sin pista de por que. Mejor no arrancar.
        """
        if self.environment in {"staging", "production"} and self.email_backend == "disabled":
            raise RuntimeError(
                f"EMAIL_BACKEND no puede ser 'disabled' en {self.environment}: "
                "usa 'sendgrid' (con SENDGRID_API_KEY y EMAIL_FROM_ADDRESS)"
            )

    def assert_production_ready(self) -> None:
        """Falla al arrancar si falta un secreto imprescindible en produccion.

        Es preferible no arrancar a arrancar aceptando pagos que no se pueden
        confirmar o tokens que no se pueden verificar.
        """
        self._assert_public_web_url()
        self._assert_email_backend()
        self._assert_unsubscribe_links()
        if not self.is_production:
            return
        missing = self.unconfigured_payment_secrets()
        if _is_unset(self.firebase_project_id):
            missing.append("FIREBASE_PROJECT_ID")
        if self.storage_backend == "s3":
            missing.extend(
                name
                for name, value in (
                    ("S3_ACCESS_KEY_ID", self.s3_access_key_id),
                    ("S3_SECRET_ACCESS_KEY", self.s3_secret_access_key),
                )
                if not value
            )
        if missing:
            raise RuntimeError(
                f"Faltan variables de entorno obligatorias en produccion: {', '.join(missing)}"
            )
        if self.uses_auth_emulator:
            raise RuntimeError("FIREBASE_AUTH_EMULATOR_HOST no puede estar definido en produccion")


@lru_cache
def get_settings() -> Settings:
    return Settings()
