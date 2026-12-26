# Todo lo que cambia entre entornos. Los valores por defecto son los de dev; prod
# sobrescribe los que necesite en su terraform.tfvars.
#
# Las variables son `nullable = false`: si el entorno pasa null (no la definio en su
# tfvars), se usa el valor por defecto de aqui. Asi los defaults viven en un solo sitio.

# ------------------------------------------------------------------ Proyecto

variable "project_id" {
  description = "Proyecto de GCP donde se crea todo (uno por entorno)."
  type        = string
}

variable "region" {
  description = "Region de Cloud Run, Cloud SQL, buckets, Artifact Registry y Scheduler."
  type        = string
  default     = "us-east1"
  nullable    = false
}

variable "env" {
  description = "Sufijo corto del entorno en los nombres de recursos (dev, prod)."
  type        = string

  validation {
    condition     = can(regex("^[a-z][a-z0-9]{1,9}$", var.env))
    error_message = "env: minusculas y digitos, 2-10 caracteres (p. ej. dev, prod)."
  }
}

variable "name_prefix" {
  description = "Prefijo de los nombres de recursos."
  type        = string
  default     = "reformahub"
  nullable    = false
}

variable "deletion_protection" {
  description = "Protege la BD y el servicio de Cloud Run contra un destroy. true en prod."
  type        = bool
  default     = false
  nullable    = false
}

# ------------------------------------------------------------------ GitHub (despliegue)

variable "github_repository" {
  description = "Repositorio (owner/nombre) que puede desplegar con Workload Identity."
  type        = string
  default     = "QuarkSoftwareConsulting/reforms-platform"
  nullable    = false
}

variable "github_branch" {
  description = "Unica rama que puede desplegar en este entorno (develop en dev, main en prod)."
  type        = string
  default     = "develop"
  nullable    = false
}

# ------------------------------------------------------------------ Base de datos

variable "db_tier" {
  description = "Maquina de Cloud SQL (db-f1-micro en dev; db-custom-1-3840 o mayor en prod)."
  type        = string
  default     = "db-f1-micro"
  nullable    = false
}

variable "db_availability_type" {
  description = "ZONAL (una zona) o REGIONAL (replica en otra zona, alta disponibilidad)."
  type        = string
  default     = "ZONAL"
  nullable    = false

  validation {
    condition     = contains(["ZONAL", "REGIONAL"], var.db_availability_type)
    error_message = "db_availability_type debe ser ZONAL o REGIONAL."
  }
}

variable "db_disk_size_gb" {
  description = "Disco inicial de la BD en GB (crece solo)."
  type        = number
  default     = 10
  nullable    = false
}

variable "db_backups_enabled" {
  description = "Copias diarias y recuperacion a un punto en el tiempo. true en prod."
  type        = bool
  default     = false
  nullable    = false
}

variable "db_authorized_networks" {
  description = "IPs que pueden conectarse directo a la BD (nombre => CIDR). Vacio = ninguna."
  type        = map(string)
  default     = {}
  nullable    = false
}

# ------------------------------------------------------------------ Cloud Run (API)

variable "deploy_api" {
  description = <<-EOT
    Crea el servicio de Cloud Run y los jobs de Scheduler. En un proyecto nuevo, el
    primer apply va con false: Cloud Run no arranca si los secretos que usa no tienen
    valor, y esos valores se suben despues (scripts/set-secrets.sh).
  EOT
  type        = bool
  default     = true
  nullable    = false
}

variable "api_image" {
  description = <<-EOT
    Imagen del primer despliegue. Despues la cambia GitHub Actions y Terraform la ignora
    (lifecycle.ignore_changes), asi que un apply nunca deshace un despliegue.
  EOT
  type        = string
  default     = "us-docker.pkg.dev/cloudrun/container/hello"
  nullable    = false
}

variable "api_min_instances" {
  description = "Instancias siempre encendidas (1 = sin arranque en frio)."
  type        = number
  default     = 1
  nullable    = false
}

variable "api_max_instances" {
  description = "Tope de instancias."
  type        = number
  default     = 2
  nullable    = false
}

variable "api_cpu" {
  description = "vCPU por instancia."
  type        = string
  default     = "1"
  nullable    = false
}

variable "api_memory" {
  description = "Memoria por instancia."
  type        = string
  default     = "512Mi"
  nullable    = false
}

variable "api_concurrency" {
  description = "Peticiones simultaneas por instancia."
  type        = number
  default     = 20
  nullable    = false
}

variable "api_timeout_seconds" {
  description = "Tiempo maximo de una peticion."
  type        = number
  default     = 300
  nullable    = false
}

variable "db_pool_size" {
  description = "DB_POOL_SIZE del API. Pequeno: db-f1-micro admite pocas conexiones."
  type        = number
  default     = 2
  nullable    = false
}

variable "db_max_overflow" {
  description = "DB_MAX_OVERFLOW del API."
  type        = number
  default     = 1
  nullable    = false
}

# ------------------------------------------------------------------ Configuracion de la app
# Mismos nombres que apps/api/app/config/settings.py, en minusculas.

variable "environment" {
  description = "ENVIRONMENT del API: development, staging o production."
  type        = string
  default     = "development"
  nullable    = false

  validation {
    condition     = contains(["development", "staging", "production"], var.environment)
    error_message = "environment debe ser development, staging o production."
  }
}

variable "log_level" {
  type     = string
  default  = "INFO"
  nullable = false
}

variable "public_web_url" {
  description = "PUBLIC_WEB_URL: dominio del frontend (enlaces de correos, retorno de Stripe)."
  type        = string
}

variable "cors_origins" {
  description = "Origenes que pueden llamar al API y subir archivos a los buckets."
  type        = list(string)
}

variable "firebase_project_id" {
  description = "Proyecto de Firebase Auth. Vacio = el mismo project_id."
  type        = string
  default     = ""
  nullable    = false
}

variable "privacy_policy_version" {
  type     = string
  default  = "2026-09-v2"
  nullable = false
}

variable "lead_max_purchases" {
  type     = number
  default  = 5
  nullable = false
}

variable "default_lead_price_cents" {
  type     = number
  default  = 500
  nullable = false
}

variable "covered_postal_prefixes" {
  type     = string
  default  = "28"
  nullable = false
}

variable "trusted_proxy_hops" {
  description = "1 en Cloud Run sin balanceador; 2 con un balanceador delante (AGENTS.md 4.5)."
  type        = number
  default     = 1
  nullable    = false
}

variable "gcs_signed_url_expires_seconds" {
  type     = number
  default  = 900
  nullable = false
}

variable "phone_verification_backend" {
  description = "disabled o twilio (console no se permite en la nube)."
  type        = string
  default     = "disabled"
  nullable    = false

  validation {
    condition     = contains(["disabled", "twilio"], var.phone_verification_backend)
    error_message = "phone_verification_backend debe ser disabled o twilio."
  }
}

variable "twilio_verify_service_sid" {
  description = "Servicio de Twilio Verify (VA...). No es secreto: solo identifica el servicio."
  type        = string
  default     = ""
  nullable    = false
}

variable "email_backend" {
  description = "disabled o sendgrid. En staging y production el API no arranca con disabled."
  type        = string
  default     = "disabled"
  nullable    = false

  validation {
    condition     = contains(["disabled", "sendgrid"], var.email_backend)
    error_message = "email_backend debe ser disabled o sendgrid."
  }
}

variable "email_from_address" {
  type     = string
  default  = ""
  nullable = false
}

variable "email_from_name" {
  type     = string
  default  = "Voy a Reformar"
  nullable = false
}

variable "email_reply_to" {
  type     = string
  default  = ""
  nullable = false
}

variable "extra_env" {
  description = "Variables de entorno adicionales del API, no secretas (nombre => valor)."
  type        = map(string)
  default     = {}
  nullable    = false
}

# ------------------------------------------------------------------ Jobs programados

variable "cron_schedule" {
  description = "Frecuencia (cron) de los jobs internos: entrega de correos y liberacion de reservas."
  type        = string
  default     = "*/10 * * * *"
  nullable    = false
}

variable "cron_time_zone" {
  type     = string
  default  = "Europe/Madrid"
  nullable = false
}
