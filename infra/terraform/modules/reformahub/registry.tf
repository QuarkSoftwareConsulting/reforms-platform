resource "google_artifact_registry_repository" "api" {
  project       = var.project_id
  location      = var.region
  repository_id = local.api_name
  format        = "DOCKER"
  description   = "Imagenes del API (${var.env})"

  depends_on = [google_project_service.apis]
}
