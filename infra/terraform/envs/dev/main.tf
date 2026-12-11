terraform {
  # Estado remoto en GCS con bloqueo nativo (.tflock) — Evidencia Semana 5 (Sesiones 9 y 10).
  # Inicializar con: terraform init -backend-config="bucket=<TU_PROJECT_ID>-tfstate"
  backend "gcs" {
    prefix = "riskrag/envs/dev"
  }
}

provider "google" {
  project = var.project_id
  region  = var.region
}

variable "project_id" {
  description = "ID del proyecto GCP."
  type        = string
}

variable "region" {
  type    = string
  default = "us-central1"
}

module "riskrag_dev" {
  source = "../../modules/riskrag_gcp"

  project_id     = var.project_id
  environment    = "dev"
  region         = var.region
  zone           = "us-central1-a"
  machine_type   = "e2-standard-2" # Dev usa nodo más pequeño para validación de plan
  use_spot_nodes = true
  node_count     = 1
  enable_oidc    = false # Reutiliza el pool OIDC creado en prod
}

output "dev_cluster_name" {
  value = module.riskrag_dev.cluster_name
}

output "dev_seed_bucket" {
  value = module.riskrag_dev.seed_bucket_name
}
