#!/usr/bin/env bash
# Prepara un proyecto de GCP para Terraform. Se ejecuta UNA vez por proyecto, antes del
# primer `terraform init`: Terraform no puede crear el bucket donde guarda su estado.
#
#   infra/terraform/scripts/bootstrap-state.sh <env> <project_id> [region]
#   infra/terraform/scripts/bootstrap-state.sh dev quark-reformahub-dev us-east1
#
# Requisitos: el proyecto existe, tiene facturacion vinculada y tu cuenta es Owner
# (gcloud auth login && gcloud auth application-default login).
set -euo pipefail

env_name="${1:?Uso: bootstrap-state.sh <env> <project_id> [region]}"
project="${2:?Uso: bootstrap-state.sh <env> <project_id> [region]}"
region="${3:-us-east1}"
bucket="${project}-tfstate"
env_dir="$(cd "$(dirname "$0")/../envs/${env_name}" && pwd)"

echo "Activando las APIs minimas en ${project}..."
gcloud services enable serviceusage.googleapis.com cloudresourcemanager.googleapis.com \
  storage.googleapis.com --project="${project}"

if gcloud storage buckets describe "gs://${bucket}" --project="${project}" >/dev/null 2>&1; then
  echo "El bucket gs://${bucket} ya existe."
else
  echo "Creando gs://${bucket}..."
  gcloud storage buckets create "gs://${bucket}" --project="${project}" --location="${region}" \
    --uniform-bucket-level-access --public-access-prevention
fi
# Versionado: si un apply corrompe el estado, se recupera la version anterior.
gcloud storage buckets update "gs://${bucket}" --versioning

printf 'bucket = "%s"\n' "${bucket}" > "${env_dir}/backend.hcl"
echo "Escrito ${env_dir}/backend.hcl"
echo
echo "Siguiente paso:"
echo "  cd ${env_dir}"
echo "  cp terraform.tfvars.example terraform.tfvars   # y ajusta los valores"
echo "  terraform init -backend-config=backend.hcl"
