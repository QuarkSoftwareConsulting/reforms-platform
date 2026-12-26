#!/usr/bin/env bash
# Sube los valores de los secretos externos (Stripe, SendGrid, Twilio) de un entorno a
# Secret Manager. Terraform los crea vacios; este script les pone valor sin que pasen por
# el repo, el estado de Terraform ni el historial de la terminal.
#
#   infra/terraform/scripts/set-secrets.sh <env>
#
# Pide cada valor sin mostrarlo. Enter en blanco = deja ese secreto como esta.
set -euo pipefail

env_name="${1:?Uso: set-secrets.sh <env>}"
env_dir="$(cd "$(dirname "$0")/../envs/${env_name}" && pwd)"
cd "${env_dir}"

project="$(terraform output -json summary | python3 -c 'import json,sys; print(json.load(sys.stdin)["project_id"])')"
secrets="$(terraform output -raw manual_secrets)"

echo "Proyecto: ${project}"
while IFS= read -r secret; do
  [ -z "${secret}" ] && continue
  versions="$(gcloud secrets versions list "${secret}" --project="${project}" \
    --filter='state=ENABLED' --format='value(name)' | wc -l | tr -d ' ')"
  read -r -s -p "${secret} (versiones activas: ${versions}; Enter = no cambiar): " value </dev/tty
  echo
  if [ -z "${value}" ]; then
    continue
  fi
  # printf y no echo: un salto de linea final romperia la clave.
  printf '%s' "${value}" | gcloud secrets versions add "${secret}" --project="${project}" \
    --data-file=- >/dev/null
  echo "  -> nueva version de ${secret}"
done <<< "${secrets}"

echo
echo "Hecho. Si es la primera vez: pon deploy_api = true en terraform.tfvars y terraform apply."
echo "Si el API ya corre, despliega una revision nueva para que lea los valores nuevos."
