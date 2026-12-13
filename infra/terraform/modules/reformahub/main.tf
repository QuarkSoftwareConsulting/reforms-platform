locals {
  # Nombres: coinciden con los que ya tiene el proyecto de dev creado a mano, para poder
  # adoptarlo con `import` sin recrear nada.
  api_name          = "${var.name_prefix}-api-${var.env}"
  db_instance_name  = "${var.name_prefix}-db-${var.env}"
  db_name           = var.name_prefix
  db_user           = "${var.name_prefix}_app"
  media_bucket      = "${var.project_id}-media"
  private_bucket    = "${var.project_id}-private"
  deployer_sa_id    = "github-${var.name_prefix}-deployer"
  wif_pool_id       = "github-${var.name_prefix}"
  firebase_project  = var.firebase_project_id != "" ? var.firebase_project_id : var.project_id
  uses_sendgrid     = var.email_backend == "sendgrid"
  uses_twilio       = var.phone_verification_backend == "twilio"
  internal_jobs_url = "/api/v1/internal/jobs"

  # Endpoints que llama Cloud Scheduler (contrato en README.md, "Programar ...").
  cron_jobs = {
    send-notifications   = "${local.internal_jobs_url}/send-notifications"
    release-reservations = "${local.internal_jobs_url}/release-reservations"
  }
}

# Sin la API activada, crear cualquier recurso de ese servicio falla.
resource "google_project_service" "apis" {
  for_each = toset([
    "artifactregistry.googleapis.com",
    "cloudresourcemanager.googleapis.com",
    "cloudscheduler.googleapis.com",
    "iam.googleapis.com",
    "iamcredentials.googleapis.com",
    "identitytoolkit.googleapis.com",
    "run.googleapis.com",
    "secretmanager.googleapis.com",
    "serviceusage.googleapis.com",
    "sqladmin.googleapis.com",
    "storage.googleapis.com",
    "sts.googleapis.com",
  ])

  project = var.project_id
  service = each.value
  # Desactivar una API al destruir romperia cosas que no gestiona Terraform.
  disable_on_destroy = false
}
