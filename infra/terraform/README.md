# Infraestructura como código (Terraform)

Crea en un proyecto de GCP todo lo que necesita el API de Reforma Hub. Con un proyecto
nuevo, un `terraform apply` deja lista la base de datos, el backend, los buckets, los
secretos, las cuentas de servicio, el despliegue desde GitHub y los jobs programados.

```
infra/terraform/
├── modules/reformahub/   QUÉ se crea (igual para todos los entornos)
├── envs/
│   ├── dev/              CÓMO es dev   (rama develop)
│   └── prod/             CÓMO es prod  (rama main)
└── scripts/
    ├── bootstrap-state.sh   una vez por proyecto: bucket del estado
    └── set-secrets.sh       sube los valores de Stripe, SendGrid y Twilio
```

Cada entorno tiene **su proyecto de GCP, su estado y su `terraform.tfvars`**. Desde
`envs/dev` no se puede tocar prod.

## Qué crea

| Pieza | Recurso | Notas |
| --- | --- | --- |
| APIs del proyecto | `google_project_service` | Run, Cloud SQL, Secret Manager, Scheduler… |
| Base de datos | Cloud SQL Postgres 16 | BD `reformahub`, usuario `reformahub_app` con contraseña generada |
| Backend | Cloud Run `reformahub-api-<env>` | Mínimo 1 instancia, máximo 2, CPU siempre asignada |
| Imágenes | Artifact Registry `reformahub-api-<env>` | |
| Archivos | Buckets `<proyecto>-media` y `<proyecto>-private` | Privados; el API firma las URLs |
| Secretos | Secret Manager | Ver «Secretos» |
| Identidades | Cuenta del API y cuenta de despliegue | Con los roles mínimos, incluido `firebaseauth.admin` |
| Despliegue | Workload Identity Federation | Solo el repo y la rama del entorno |
| Jobs | Cloud Scheduler, cada 10 min | `send-notifications` y `release-reservations` |

**Fuera de Terraform:** Firebase Auth (activar el proveedor email/contraseña y los dominios
autorizados en la consola de Firebase), el frontend en Vercel, el DNS y las cuentas de
Stripe, SendGrid y Twilio.

## Variables y secretos

- **Configuración** (URLs, tamaños, frecuencia del cron…): va en `envs/<env>/terraform.tfvars`.
  **No se versiona.** El repo guarda `terraform.tfvars.example`; cópialo y ajústalo.
- **Secretos generados** (contraseña de la BD, `CRON_TOKEN`): los crea Terraform. Quedan en
  el estado, que vive en un bucket privado y versionado.
- **Secretos externos** (`STRIPE_SECRET_KEY`, `STRIPE_WEBHOOK_SECRET`, `SENDGRID_API_KEY`,
  `TWILIO_API_KEY_SID`, `TWILIO_API_KEY_SECRET`): Terraform crea el secreto vacío y tú subes
  el valor con `scripts/set-secrets.sh`. No pasan por el repo ni por el estado.

Terraform **no lee** `apps/api/.env`: ese archivo es solo para desarrollo local. Usa un
`CRON_TOKEN` distinto en cada entorno.

## Requisitos

- Terraform ≥ 1.6 (`brew install hashicorp/tap/terraform`).
- `gcloud`, con `gcloud auth login` y `gcloud auth application-default login`.
- Un proyecto de GCP con facturación vinculada, en el que tu cuenta sea Owner.

## Proyecto nuevo, paso a paso

```bash
# 1. Bucket del estado (una vez por proyecto)
infra/terraform/scripts/bootstrap-state.sh dev quark-reformahub-dev us-east1

# 2. Valores del entorno
cd infra/terraform/envs/dev
cp terraform.tfvars.example terraform.tfvars    # ajusta; pon deploy_api = false
terraform init -backend-config=backend.hcl

# 3. Primer apply: todo menos Cloud Run y Scheduler
terraform plan
terraform apply

# 4. Valores de los secretos externos
../../scripts/set-secrets.sh dev

# 5. Segundo apply: ahora sí Cloud Run y los jobs
#    (deploy_api = true en terraform.tfvars)
terraform apply
terraform output summary
```

¿Por qué hay dos `apply`? Cloud Run no arranca una revisión si un secreto que usa no tiene
valor, y los valores externos solo se pueden subir cuando el secreto ya existe.

Después:

1. **GitHub**: en el *environment* del repositorio, `GCP_WIF_PROVIDER` y
   `GCP_DEPLOY_SERVICE_ACCOUNT` con los valores de `terraform output summary`. El primer
   despliegue de GitHub Actions sustituye la imagen de ejemplo (`hello`) por la del API.
2. **Migraciones**: con tu IP en `db_authorized_networks`, desde `apps/api` y con la
   `DATABASE_URL` hacia `sql_public_ip`, ejecuta `uv run alembic upgrade head`. La imagen del
   API no incluye `alembic/`, así que no se pueden lanzar desde Cloud Run.
3. **Frontend**: `NEXT_PUBLIC_API_URL` en Vercel = `api_url`.

## Día a día

```bash
cd infra/terraform/envs/dev
terraform plan      # revisa SIEMPRE el plan antes de aplicar
terraform apply
```

- **Algo nuevo para los dos entornos**: va en `modules/reformahub/`. Se aplica primero en
  dev y, cuando funciona, en prod.
- **Mismo recurso, distinto valor**: crea una variable en el módulo, con su valor por
  defecto, y pon el valor de cada entorno en su `terraform.tfvars`.
- **Solo en un entorno**: si es pequeño, ponlo directo en `envs/<env>/main.tf`. Si podría
  llegar al otro entorno, ponlo en el módulo con `count = var.enable_x ? 1 : 0`.
- **Variable nueva en el módulo**: añádela también a `envs/dev/variables.tf`,
  `envs/prod/variables.tf` (iguales) y a la llamada del módulo en los dos `main.tf`.

La imagen del API la cambia GitHub Actions; Terraform la ignora (`ignore_changes`), así que
un `apply` nunca deshace un despliegue.

## Adoptar el proyecto de dev actual

El proyecto de dev se creó a mano. Los nombres del módulo coinciden con los existentes
(`reformahub-api-dev`, `reformahub-db-dev`, los buckets, los secretos de Stripe y de la BD,
el pool `github-reformahub`), así que se puede adoptar con bloques `import {}` sin recrear
nada. Tres diferencias que hay que tener en cuenta al hacerlo:

- El secreto de SendGrid se llama `senddrig_api_key`; el módulo crea
  `reformahub-sendgrid-api-key-dev`. Hay que subir el valor al secreto nuevo.
- `TWILIO_API_KEY_SID` y `TWILIO_API_KEY_SECRET` están hoy en texto plano en Cloud Run;
  pasan a Secret Manager.
- La contraseña de la BD la pasa a generar Terraform: el primer `apply` la rota en el
  usuario y en el secreto a la vez.

Hasta que `terraform plan` diga «No changes», no se aplica nada sobre dev.
