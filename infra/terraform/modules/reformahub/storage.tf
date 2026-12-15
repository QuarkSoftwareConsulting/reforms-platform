# Los dos buckets son privados: el API sirve los archivos con URLs firmadas
# (gcs_adapter.py). El de documentos de alta (DNI, Hacienda) nunca puede ser el publico
# de media (AGENTS.md 4.13).
locals {
  buckets = {
    media   = local.media_bucket
    private = local.private_bucket
  }
}

resource "google_storage_bucket" "app" {
  for_each = local.buckets

  project                     = var.project_id
  name                        = each.value
  location                    = upper(var.region)
  uniform_bucket_level_access = true
  public_access_prevention    = "enforced"
  # Un destroy nunca borra archivos de usuarios: hay que vaciar el bucket a mano.
  force_destroy = false

  # El navegador sube directo al bucket con una URL firmada (PUT).
  cors {
    origin          = var.cors_origins
    method          = ["PUT"]
    response_header = ["Content-Type"]
    max_age_seconds = 3600
  }

  depends_on = [google_project_service.apis]
}

resource "google_storage_bucket_iam_member" "api" {
  for_each = local.buckets

  bucket = google_storage_bucket.app[each.key].name
  role   = "roles/storage.objectUser"
  member = google_service_account.api.member
}
