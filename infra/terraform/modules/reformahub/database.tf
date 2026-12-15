resource "google_sql_database_instance" "main" {
  project             = var.project_id
  name                = local.db_instance_name
  region              = var.region
  database_version    = "POSTGRES_16"
  deletion_protection = var.deletion_protection

  settings {
    tier                        = var.db_tier
    edition                     = "ENTERPRISE"
    availability_type           = var.db_availability_type
    disk_size                   = var.db_disk_size_gb
    disk_autoresize             = true
    deletion_protection_enabled = var.deletion_protection

    backup_configuration {
      enabled                        = var.db_backups_enabled
      point_in_time_recovery_enabled = var.db_backups_enabled
    }

    # IP publica: Cloud Run entra por el conector de Cloud SQL (socket en /cloudsql), no
    # por esta IP. Solo las redes autorizadas pueden conectarse directo (migraciones).
    ip_configuration {
      ipv4_enabled = true

      dynamic "authorized_networks" {
        for_each = var.db_authorized_networks
        content {
          name  = authorized_networks.key
          value = authorized_networks.value
        }
      }
    }
  }

  depends_on = [google_project_service.apis]
}

resource "google_sql_database" "app" {
  project  = var.project_id
  instance = google_sql_database_instance.main.name
  name     = local.db_name
}

# Sin caracteres especiales: el valor tambien se usa en URLs de conexion a mano.
resource "random_password" "db" {
  length  = 32
  special = false
}

resource "google_sql_user" "app" {
  project  = var.project_id
  instance = google_sql_database_instance.main.name
  name     = local.db_user
  password = random_password.db.result
}
