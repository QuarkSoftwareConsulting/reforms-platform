# Secretos del API. Hay dos clases:
#
# - Generados por Terraform (contrasena de la BD, CRON_TOKEN): Terraform crea el valor y
#   lo guarda. Quedan en el estado, por eso el bucket de estado es privado.
# - Externos (Stripe, SendGrid, Twilio): Terraform crea el secreto VACIO y el valor se
#   sube a mano con scripts/set-secrets.sh. Nunca pasan por el repo ni por el estado.
#
# Cada secreto se monta en Cloud Run como la variable de entorno de la clave del mapa.

locals {
  generated_secrets = {
    PGPASSWORD = "${var.name_prefix}-db-password-${var.env}"
    CRON_TOKEN = "${var.name_prefix}-cron-token-${var.env}"
  }

  # Solo los que usa la configuracion elegida: con email_backend = "disabled" no se
  # pide la clave de SendGrid.
  manual_secrets = merge(
    {
      STRIPE_SECRET_KEY     = "${var.name_prefix}-stripe-secret-key-${var.env}"
      STRIPE_WEBHOOK_SECRET = "${var.name_prefix}-stripe-webhook-secret-${var.env}"
    },
    local.uses_sendgrid ? {
      SENDGRID_API_KEY = "${var.name_prefix}-sendgrid-api-key-${var.env}"
    } : {},
    local.uses_twilio ? {
      TWILIO_API_KEY_SID    = "${var.name_prefix}-twilio-api-key-sid-${var.env}"
      TWILIO_API_KEY_SECRET = "${var.name_prefix}-twilio-api-key-secret-${var.env}"
    } : {},
  )

  all_secrets = merge(local.generated_secrets, local.manual_secrets)
}

resource "google_secret_manager_secret" "api" {
  for_each = local.all_secrets

  project   = var.project_id
  secret_id = each.value

  replication {
    auto {}
  }

  depends_on = [google_project_service.apis]
}

resource "google_secret_manager_secret_iam_member" "api" {
  for_each = local.all_secrets

  project   = var.project_id
  secret_id = google_secret_manager_secret.api[each.key].secret_id
  role      = "roles/secretmanager.secretAccessor"
  member    = google_service_account.api.member
}

# 64 caracteres alfanumericos: el API exige al menos 32 (settings.py) y sin espacios.
resource "random_password" "cron_token" {
  length  = 64
  special = false
}

resource "google_secret_manager_secret_version" "db_password" {
  secret      = google_secret_manager_secret.api["PGPASSWORD"].id
  secret_data = random_password.db.result
}

resource "google_secret_manager_secret_version" "cron_token" {
  secret      = google_secret_manager_secret.api["CRON_TOKEN"].id
  secret_data = random_password.cron_token.result
}
