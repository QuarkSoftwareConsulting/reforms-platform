# Entorno prod. Igual en todos los entornos salvo `local.env` (y el prefix del
# backend en versions.tf); lo que cambia entre ellos va en terraform.tfvars (no
# versionado; ver terraform.tfvars.example).

locals {
  env = "prod"
}

provider "google" {
  project = var.project_id
  region  = var.region
}

module "reformahub" {
  source = "../../modules/reformahub"

  env = local.env

  project_id                      = var.project_id
  region                          = var.region
  name_prefix                     = var.name_prefix
  deletion_protection             = var.deletion_protection
  github_repository               = var.github_repository
  github_branch                   = var.github_branch
  db_tier                         = var.db_tier
  db_availability_type            = var.db_availability_type
  db_disk_size_gb                 = var.db_disk_size_gb
  db_backups_enabled              = var.db_backups_enabled
  db_authorized_networks          = var.db_authorized_networks
  deploy_api                      = var.deploy_api
  api_image                       = var.api_image
  api_min_instances               = var.api_min_instances
  api_max_instances               = var.api_max_instances
  api_cpu                         = var.api_cpu
  api_memory                      = var.api_memory
  api_concurrency                 = var.api_concurrency
  api_timeout_seconds             = var.api_timeout_seconds
  db_pool_size                    = var.db_pool_size
  db_max_overflow                 = var.db_max_overflow
  environment                     = var.environment
  log_level                       = var.log_level
  public_web_url                  = var.public_web_url
  cors_origins                    = var.cors_origins
  firebase_project_id             = var.firebase_project_id
  privacy_policy_version          = var.privacy_policy_version
  lead_max_purchases              = var.lead_max_purchases
  default_lead_price_cents        = var.default_lead_price_cents
  covered_postal_prefixes         = var.covered_postal_prefixes
  trusted_proxy_hops              = var.trusted_proxy_hops
  gcs_signed_url_expires_seconds  = var.gcs_signed_url_expires_seconds
  phone_verification_backend      = var.phone_verification_backend
  twilio_verify_service_sid       = var.twilio_verify_service_sid
  email_backend                   = var.email_backend
  email_from_address              = var.email_from_address
  email_from_name                 = var.email_from_name
  email_reply_to                  = var.email_reply_to
  extra_env                       = var.extra_env
  cron_schedule                   = var.cron_schedule
  cron_time_zone                  = var.cron_time_zone
}

output "summary" {
  description = "Valores para GitHub, el frontend y scripts/set-secrets.sh."
  value = {
    project_id                    = module.reformahub.project_id
    api_url                       = module.reformahub.api_url
    api_service_account           = module.reformahub.api_service_account
    artifact_registry             = module.reformahub.artifact_registry
    github_deploy_service_account = module.reformahub.github_deploy_service_account
    github_wif_provider           = module.reformahub.github_wif_provider
    sql_connection_name           = module.reformahub.sql_connection_name
    sql_public_ip                 = module.reformahub.sql_public_ip
    buckets                       = module.reformahub.buckets
    scheduler_jobs                = module.reformahub.scheduler_jobs
  }
}

# Una linea por secreto: la lee scripts/set-secrets.sh.
output "manual_secrets" {
  value = join("\n", module.reformahub.manual_secrets)
}
