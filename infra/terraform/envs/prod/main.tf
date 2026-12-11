terraform {
  # Estado remoto en GCS con bloqueo nativo (.tflock) — Evidencia Semana 5.
  # Inicializar con: terraform init -backend-config="bucket=<TU_PROJECT_ID>-tfstate"
  backend "gcs" {
    prefix = "riskrag/envs/prod"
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

variable "github_repository" {
  type    = string
  default = "faiber1986/RAG-Riesgos"
}

module "riskrag_prod" {
  source = "../../modules/riskrag_gcp"

  project_id        = var.project_id
  environment       = "prod"
  region            = var.region
  zone              = "us-central1-a"
  machine_type      = "e2-standard-4" # 4 vCPU, 16 GB RAM (Neo4j GDS + Qdrant + bge-m3 + Observabilidad)
  use_spot_nodes    = true            # FinOps: ~$0.08/h, < $20 USD garantizado ($0 con Free Trial)
  node_count        = 1
  github_repository = var.github_repository
  enable_oidc       = true
}

output "cluster_name" {
  value = module.riskrag_prod.cluster_name
}

output "cluster_zone" {
  value = module.riskrag_prod.cluster_zone
}

output "artifact_registry_url" {
  value = module.riskrag_prod.artifact_registry_url
}

output "seed_bucket_name" {
  value = module.riskrag_prod.seed_bucket_name
}

output "workload_identity_provider" {
  value = module.riskrag_prod.workload_identity_provider
}

output "github_actions_service_account" {
  value = module.riskrag_prod.github_actions_service_account
}
