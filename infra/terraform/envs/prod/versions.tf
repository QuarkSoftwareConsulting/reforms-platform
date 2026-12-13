terraform {
  required_version = ">= 1.6"

  required_providers {
    google = {
      source  = "hashicorp/google"
      version = "~> 6.0"
    }
    random = {
      source  = "hashicorp/random"
      version = "~> 3.6"
    }
  }

  # El bucket va en backend.hcl (no versionado; lo crea scripts/bootstrap-state.sh):
  #   terraform init -backend-config=backend.hcl
  backend "gcs" {
    prefix = "reformahub/prod"
  }
}
