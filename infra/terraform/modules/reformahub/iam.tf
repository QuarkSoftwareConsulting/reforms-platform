# ------------------------------------------------------------------ Cuenta del API
# Identidad con la que corre Cloud Run. Solo los permisos que usa el codigo.

resource "google_service_account" "api" {
  project      = var.project_id
  account_id   = local.api_name
  display_name = "API Reforma Hub (${var.env})"

  depends_on = [google_project_service.apis]
}

resource "google_project_iam_member" "api" {
  for_each = toset([
    # Conector de Cloud SQL (socket /cloudsql).
    "roles/cloudsql.client",
    # Generar enlaces de restablecer contrasena y verificar email (firebase_action_links.py).
    # Sin este rol, el correo de restablecer falla con InsufficientPermissionError.
    "roles/firebaseauth.admin",
  ])

  project = var.project_id
  role    = each.value
  member  = google_service_account.api.member
}

# Las URLs firmadas de GCS se firman con signBlob sobre la propia cuenta: Cloud Run no
# tiene clave privada (gcs_adapter.py).
resource "google_service_account_iam_member" "api_sign_blob" {
  service_account_id = google_service_account.api.name
  role               = "roles/iam.serviceAccountTokenCreator"
  member             = google_service_account.api.member
}

# ------------------------------------------------------------------ Cuenta de despliegue
# La usa GitHub Actions (deploy-api-*.yml) para subir la imagen y actualizar Cloud Run.

resource "google_service_account" "deployer" {
  project      = var.project_id
  account_id   = local.deployer_sa_id
  display_name = "Despliegue desde GitHub (${var.env})"

  depends_on = [google_project_service.apis]
}

resource "google_project_iam_member" "deployer_run" {
  project = var.project_id
  role    = "roles/run.developer"
  member  = google_service_account.deployer.member
}

# Para desplegar una revision que corre como la cuenta del API.
resource "google_service_account_iam_member" "deployer_act_as_api" {
  service_account_id = google_service_account.api.name
  role               = "roles/iam.serviceAccountUser"
  member             = google_service_account.deployer.member
}

resource "google_artifact_registry_repository_iam_member" "deployer_push" {
  project    = var.project_id
  location   = var.region
  repository = google_artifact_registry_repository.api.name
  role       = "roles/artifactregistry.writer"
  member     = google_service_account.deployer.member
}
