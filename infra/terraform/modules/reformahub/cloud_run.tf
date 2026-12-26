locals {
  # DATABASE_URL sin contrasena: asyncpg la toma de PGPASSWORD (secreto). La conexion va
  # por el socket del conector de Cloud SQL montado en /cloudsql.
  database_url = join("", [
    "postgresql+asyncpg://${local.db_user}@/${local.db_name}",
    "?host=/cloudsql/${google_sql_database_instance.main.connection_name}&port=5432",
  ])

  api_env = merge(
    {
      ENVIRONMENT                    = var.environment
      LOG_LEVEL                      = var.log_level
      DATABASE_URL                   = local.database_url
      DB_POOL_SIZE                   = tostring(var.db_pool_size)
      DB_MAX_OVERFLOW                = tostring(var.db_max_overflow)
      DB_ECHO                        = "false"
      PUBLIC_WEB_URL                 = var.public_web_url
      CORS_ORIGINS                   = join(",", var.cors_origins)
      FIREBASE_PROJECT_ID            = local.firebase_project
      STORAGE_BACKEND                = "gcs"
      GCS_BUCKET                     = google_storage_bucket.app["media"].name
      GCS_PRIVATE_BUCKET             = google_storage_bucket.app["private"].name
      GCS_SIGNED_URL_EXPIRES_SECONDS = tostring(var.gcs_signed_url_expires_seconds)
      PRIVACY_POLICY_VERSION         = var.privacy_policy_version
      LEAD_MAX_PURCHASES             = tostring(var.lead_max_purchases)
      DEFAULT_LEAD_PRICE_CENTS       = tostring(var.default_lead_price_cents)
      COVERED_POSTAL_PREFIXES        = var.covered_postal_prefixes
      TRUSTED_PROXY_HOPS             = tostring(var.trusted_proxy_hops)
      PHONE_VERIFICATION_BACKEND     = var.phone_verification_backend
      EMAIL_BACKEND                  = var.email_backend
      EMAIL_FROM_NAME                = var.email_from_name
    },
    local.uses_twilio ? { TWILIO_VERIFY_SERVICE_SID = var.twilio_verify_service_sid } : {},
    local.uses_sendgrid ? {
      EMAIL_FROM_ADDRESS = var.email_from_address
      EMAIL_REPLY_TO     = var.email_reply_to
    } : {},
    var.extra_env,
  )
}

resource "google_cloud_run_v2_service" "api" {
  count = var.deploy_api ? 1 : 0

  project             = var.project_id
  name                = local.api_name
  location            = var.region
  ingress             = "INGRESS_TRAFFIC_ALL"
  deletion_protection = var.deletion_protection

  template {
    service_account                  = google_service_account.api.email
    timeout                          = "${var.api_timeout_seconds}s"
    max_instance_request_concurrency = var.api_concurrency

    # Equivalente a un servicio de ECS con desired=1 y max=2: siempre hay una encendida.
    scaling {
      min_instance_count = var.api_min_instances
      max_instance_count = var.api_max_instances
    }

    volumes {
      name = "cloudsql"
      cloud_sql_instance {
        instances = [google_sql_database_instance.main.connection_name]
      }
    }

    containers {
      image = var.api_image

      ports {
        container_port = 8080
      }

      resources {
        limits = {
          cpu    = var.api_cpu
          memory = var.api_memory
        }
        # CPU siempre asignada: el correo de restablecer contrasena se envia en segundo
        # plano DESPUES de responder (auth.py). Con la CPU solo durante la peticion, esa
        # tarea se queda casi parada (se vio tardar 48 s en dev).
        cpu_idle          = false
        startup_cpu_boost = true
      }

      volume_mounts {
        name       = "cloudsql"
        mount_path = "/cloudsql"
      }

      dynamic "env" {
        for_each = local.api_env
        content {
          name  = env.key
          value = env.value
        }
      }

      dynamic "env" {
        for_each = local.all_secrets
        content {
          name = env.key
          value_source {
            secret_key_ref {
              secret  = google_secret_manager_secret.api[env.key].secret_id
              version = "latest"
            }
          }
        }
      }
    }
  }

  lifecycle {
    # La imagen la cambia GitHub Actions en cada despliegue: si Terraform la vigilara,
    # cada apply volveria a la imagen inicial.
    ignore_changes = [
      template[0].containers[0].image,
      client,
      client_version,
    ]

    # Las mismas reglas con las que el API se niega a arrancar (settings.py), pero en el
    # plan: mejor fallar aqui que con una revision que no arranca.
    precondition {
      condition     = !local.uses_sendgrid || strcontains(var.email_from_address, "@")
      error_message = "email_backend = \"sendgrid\" necesita email_from_address."
    }
    precondition {
      condition     = !local.uses_twilio || startswith(var.twilio_verify_service_sid, "VA")
      error_message = "phone_verification_backend = \"twilio\" necesita twilio_verify_service_sid (VA...)."
    }
    precondition {
      condition     = var.environment == "development" || var.email_backend != "disabled"
      error_message = "En staging y production el correo no puede estar disabled."
    }
    precondition {
      condition     = var.environment == "development" || startswith(var.public_web_url, "https://")
      error_message = "En staging y production public_web_url debe ser https."
    }
  }

  depends_on = [
    google_project_service.apis,
    google_secret_manager_secret_iam_member.api,
    google_secret_manager_secret_version.db_password,
    google_secret_manager_secret_version.cron_token,
    google_project_iam_member.api,
  ]
}

# API publico: lo llama el navegador desde el frontend (Vercel). La autorizacion la hace
# el propio API (token de Firebase), no Cloud Run.
resource "google_cloud_run_v2_service_iam_member" "public" {
  count = var.deploy_api ? 1 : 0

  project  = var.project_id
  location = var.region
  name     = google_cloud_run_v2_service.api[0].name
  role     = "roles/run.invoker"
  member   = "allUsers"
}
