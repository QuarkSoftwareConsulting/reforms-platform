"""Validaciones de `Settings` que protegen reglas de negocio al arrancar."""

import pytest

from app.config import Settings


def test_current_privacy_policy_covers_public_preview() -> None:
    assert Settings().privacy_policy_version == "2026-09-v2"


def test_undeclared_privacy_policy_version_is_refused() -> None:
    # Subir la version sin declararla en el dominio apagaria en silencio la vista
    # previa de todos los leads nuevos.
    with pytest.raises(ValueError, match="PUBLIC_PREVIEW_POLICY_VERSIONS"):
        Settings(privacy_policy_version="2027-01-v3")


class TestPaymentSecrets:
    """Los valores de `.env.example` no cuentan como configurados (4 de octubre)."""

    def production(self, **overrides: str) -> Settings:
        values = {
            "environment": "production",
            "public_web_url": "https://voyareformar.example",
            "email_backend": "sendgrid",
            "sendgrid_api_key": "SG.test-key-not-real",
            "email_from_address": "avisos@example.com",
            "stripe_secret_key": "sk_live_realkey123456",
            "stripe_webhook_secret": "whsec_realsecret123456",
            "firebase_project_id": "reforma-hub",
            "storage_backend": "gcs",
            "gcs_bucket": "reforma-hub-public",
            "gcs_private_bucket": "reforma-hub-private",
            "firebase_auth_emulator_host": "",
            **overrides,
        }
        # Sin `.env`: en CI no existe, y en local completaba lo que el test no decia.
        return Settings(_env_file=None, **values)  # type: ignore[arg-type]

    def test_real_secrets_pass(self) -> None:
        settings = self.production()
        assert settings.unconfigured_payment_secrets() == []
        settings.assert_production_ready()

    @pytest.mark.parametrize(
        ("field", "value", "variable"),
        [
            ("stripe_webhook_secret", "whsec_xxx", "STRIPE_WEBHOOK_SECRET"),
            ("stripe_webhook_secret", "", "STRIPE_WEBHOOK_SECRET"),
            ("stripe_secret_key", "sk_test_xxx", "STRIPE_SECRET_KEY"),
        ],
    )
    def test_production_refuses_to_start_with_a_placeholder(
        self, field: str, value: str, variable: str
    ) -> None:
        settings = self.production(**{field: value})
        assert settings.unconfigured_payment_secrets() == [variable]
        with pytest.raises(RuntimeError, match=variable):
            settings.assert_production_ready()

    def test_development_reports_the_placeholder_without_refusing(self) -> None:
        settings = Settings(
            _env_file=None,
            environment="development",
            stripe_secret_key="sk_test_realkey123456",
            stripe_webhook_secret="whsec_xxx",
        )
        assert settings.unconfigured_payment_secrets() == ["STRIPE_WEBHOOK_SECRET"]
        settings.assert_production_ready()


class TestCronToken:
    def test_surrounding_whitespace_is_trimmed(self) -> None:
        settings = Settings(_env_file=None, cron_token="  " + "a" * 32 + "\n")
        assert settings.cron_token == "a" * 32

    def test_empty_token_keeps_the_endpoint_off(self) -> None:
        assert Settings(_env_file=None, cron_token=" \n").cron_token == ""

    def test_short_token_is_refused(self) -> None:
        with pytest.raises(ValueError, match="CRON_TOKEN"):
            Settings(_env_file=None, cron_token="a" * 31)


class TestMcpStaticToken:
    """Un token compartido no identifica a ningun admin: solo vale en local."""

    def test_empty_token_keeps_the_route_off(self) -> None:
        assert Settings(_env_file=None, mcp_static_token=" \n").mcp_static_token == ""

    def test_short_token_is_refused(self) -> None:
        with pytest.raises(ValueError, match="MCP_STATIC_TOKEN"):
            Settings(_env_file=None, mcp_static_token="a" * 31)

    @pytest.mark.parametrize("environment", ["development", "test"])
    def test_is_allowed_locally(self, environment: str) -> None:
        settings = Settings(_env_file=None, environment=environment, mcp_static_token="a" * 32)
        assert settings.mcp_static_token == "a" * 32

    @pytest.mark.parametrize("environment", ["staging", "production"])
    def test_is_refused_outside_local(self, environment: str) -> None:
        with pytest.raises(ValueError, match="OAuth"):
            Settings(_env_file=None, environment=environment, mcp_static_token="a" * 32)


class TestPublicWebUrl:
    """Los enlaces de los correos salen de `PUBLIC_WEB_URL`: en cada entorno, su dominio."""

    @pytest.mark.parametrize("environment", ["staging", "production"])
    @pytest.mark.parametrize(
        "url",
        [
            "http://localhost:3010",  # el valor por defecto: se olvido definirla
            "http://127.0.0.1:3010",
            "http://voyareformar.example",  # sin https
            "voyareformar.example",  # sin esquema
            "",
        ],
    )
    def test_a_local_or_insecure_url_is_refused(self, environment: str, url: str) -> None:
        settings = Settings(environment=environment, public_web_url=url)
        with pytest.raises(RuntimeError, match="PUBLIC_WEB_URL"):
            settings.assert_production_ready()

    def test_staging_accepts_its_own_https_domain(self) -> None:
        Settings(
            environment="staging",
            public_web_url="https://staging.voyareformar.example",
            email_backend="sendgrid",
            sendgrid_api_key="SG.test-key-not-real",
            email_from_address="avisos@example.com",
        ).assert_production_ready()

    @pytest.mark.parametrize("environment", ["development", "test"])
    def test_local_environments_keep_localhost(self, environment: str) -> None:
        Settings(environment=environment).assert_production_ready()


class TestEmailBackend:
    """Sin correo activo, restablecer la contrasena dice "enviado" y no llega nada."""

    @pytest.mark.parametrize("environment", ["staging", "production"])
    def test_disabled_is_refused_in_staging_and_production(self, environment: str) -> None:
        # Explicito: un `.env` local con SendGrid no puede cambiar lo que prueba este test.
        settings = Settings(
            environment=environment,
            public_web_url="https://voyareformar.example",
            email_backend="disabled",
        )
        with pytest.raises(RuntimeError, match="EMAIL_BACKEND"):
            settings.assert_production_ready()

    def test_staging_accepts_sendgrid(self) -> None:
        Settings(
            environment="staging",
            public_web_url="https://staging.voyareformar.example",
            email_backend="sendgrid",
            sendgrid_api_key="SG.test-key-not-real",
            email_from_address="avisos@example.com",
        ).assert_production_ready()

    @pytest.mark.parametrize("environment", ["development", "test"])
    def test_local_environments_may_leave_it_disabled(self, environment: str) -> None:
        Settings(environment=environment, email_backend="disabled").assert_production_ready()
