# Jobs internos del API (README.md, "Programar la entrega de correos" y "Programar la
# liberacion de reservas"). Cada job solo hace un POST con la cabecera X-Cron-Token; el
# trabajo lo hace el API.
#
# No se usa OIDC de Google: el API es publico y valida X-Cron-Token, no un token de
# Google. El token queda escrito en la definicion del job (y en el estado).
#
# Dos ejecuciones a la vez no duplican nada (FOR UPDATE SKIP LOCKED en los dos casos),
# asi que un reintento es seguro. Si falla, la siguiente ejecucion llega en 10 min.

resource "google_cloud_scheduler_job" "internal" {
  for_each = var.deploy_api ? local.cron_jobs : {}

  project          = var.project_id
  region           = var.region
  name             = "${var.name_prefix}-${each.key}-${var.env}"
  description      = "POST ${each.value}"
  schedule         = var.cron_schedule
  time_zone        = var.cron_time_zone
  attempt_deadline = "180s"

  retry_config {
    retry_count          = 1
    min_backoff_duration = "30s"
  }

  http_target {
    http_method = "POST"
    uri         = "${google_cloud_run_v2_service.api[0].uri}${each.value}"
    headers = {
      "X-Cron-Token" = random_password.cron_token.result
    }
  }

  depends_on = [google_project_service.apis]
}
