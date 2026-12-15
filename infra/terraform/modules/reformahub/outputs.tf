output "project_id" {
  value = var.project_id
}

output "api_url" {
  description = "URL del API en Cloud Run (NEXT_PUBLIC_API_URL del frontend)."
  value       = var.deploy_api ? google_cloud_run_v2_service.api[0].uri : null
}

output "api_service_account" {
  value = google_service_account.api.email
}

output "artifact_registry" {
  description = "Repositorio de imagenes (REPOSITORY del workflow de despliegue)."
  value       = "${var.region}-docker.pkg.dev/${var.project_id}/${google_artifact_registry_repository.api.repository_id}"
}

output "github_deploy_service_account" {
  description = "Variable GCP_DEPLOY_SERVICE_ACCOUNT del environment de GitHub."
  value       = google_service_account.deployer.email
}

output "github_wif_provider" {
  description = "Variable GCP_WIF_PROVIDER del environment de GitHub."
  value       = google_iam_workload_identity_pool_provider.github.name
}

output "sql_connection_name" {
  value = google_sql_database_instance.main.connection_name
}

output "sql_public_ip" {
  description = "IP para conectarse desde una red autorizada (migraciones)."
  value       = google_sql_database_instance.main.public_ip_address
}

output "buckets" {
  value = { for k, b in google_storage_bucket.app : k => b.name }
}

output "manual_secrets" {
  description = "Secretos cuyo valor se sube a mano (scripts/set-secrets.sh)."
  value       = sort(values(local.manual_secrets))
}

output "scheduler_jobs" {
  value = { for k, j in google_cloud_scheduler_job.internal : k => j.name }
}
