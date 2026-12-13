# Mismas variables que modules/reformahub/variables.tf (alli estan la documentacion,
# los valores por defecto y las validaciones). Aqui van a null: lo que no se defina en
# terraform.tfvars toma el valor por defecto del modulo.
#
# Al anadir una variable al modulo, anadela tambien aqui, en main.tf y en el otro entorno.

variable "project_id" {
  type = string
}

variable "region" {
  type    = string
  default = null
}

variable "name_prefix" {
  type    = string
  default = null
}

variable "deletion_protection" {
  type    = bool
  default = null
}

variable "github_repository" {
  type    = string
  default = null
}

variable "github_branch" {
  type    = string
  default = null
}

variable "db_tier" {
  type    = string
  default = null
}

variable "db_availability_type" {
  type    = string
  default = null
}

variable "db_disk_size_gb" {
  type    = number
  default = null
}

variable "db_backups_enabled" {
  type    = bool
  default = null
}

variable "db_authorized_networks" {
  type    = map(string)
  default = null
}

variable "deploy_api" {
  type    = bool
  default = null
}

variable "api_image" {
  type    = string
  default = null
}

variable "api_min_instances" {
  type    = number
  default = null
}

variable "api_max_instances" {
  type    = number
  default = null
}

variable "api_cpu" {
  type    = string
  default = null
}

variable "api_memory" {
  type    = string
  default = null
}

variable "api_concurrency" {
  type    = number
  default = null
}

variable "api_timeout_seconds" {
  type    = number
  default = null
}

variable "db_pool_size" {
  type    = number
  default = null
}

variable "db_max_overflow" {
  type    = number
  default = null
}

variable "environment" {
  type    = string
  default = null
}

variable "log_level" {
  type    = string
  default = null
}

variable "public_web_url" {
  type = string
}

variable "cors_origins" {
  type = list(string)
}

variable "firebase_project_id" {
  type    = string
  default = null
}

variable "privacy_policy_version" {
  type    = string
  default = null
}

variable "lead_max_purchases" {
  type    = number
  default = null
}

variable "default_lead_price_cents" {
  type    = number
  default = null
}

variable "covered_postal_prefixes" {
  type    = string
  default = null
}

variable "trusted_proxy_hops" {
  type    = number
  default = null
}

variable "gcs_signed_url_expires_seconds" {
  type    = number
  default = null
}

variable "phone_verification_backend" {
  type    = string
  default = null
}

variable "twilio_verify_service_sid" {
  type    = string
  default = null
}

variable "email_backend" {
  type    = string
  default = null
}

variable "email_from_address" {
  type    = string
  default = null
}

variable "email_from_name" {
  type    = string
  default = null
}

variable "email_reply_to" {
  type    = string
  default = null
}

variable "extra_env" {
  type    = map(string)
  default = null
}

variable "cron_schedule" {
  type    = string
  default = null
}

variable "cron_time_zone" {
  type    = string
  default = null
}
