variable "project_id" {
  description = "ID del proyecto en Google Cloud Platform."
  type        = string
}

variable "environment" {
  description = "Nombre del entorno (dev o prod) — reutilización modular Semana 5."
  type        = string
  validation {
    condition     = contains(["dev", "prod"], var.environment)
    error_message = "environment debe ser 'dev' o 'prod'."
  }
}

variable "region" {
  description = "Región GCP (us-central1 tiene las tarifas más bajas de Compute/GKE)."
  type        = string
  default     = "us-central1"
}

variable "zone" {
  description = "Zona única para GKE Standard Zonal (cubierto al 100% por GKE Free Tier $74.40/mes)."
  type        = string
  default     = "us-central1-a"
}

variable "machine_type" {
  description = "Tipo de máquina del worker GKE (4 vCPU, 16 GB RAM para Neo4j GDS + Qdrant + bge-m3)."
  type        = string
  default     = "e2-standard-4"
}

variable "use_spot_nodes" {
  description = "Usar Spot VMs (~40-60% de ahorro FinOps para mantener gasto << $20 USD)."
  type        = bool
  default     = true
}

variable "node_count" {
  description = "Número fijo/máximo de nodos del pool principal."
  type        = number
  default     = 1
}

variable "github_repository" {
  description = "Repositorio GitHub autorizado por OIDC en formato owner/repo."
  type        = string
  default     = "faiber1986/RAG-Riesgos"
}

variable "enable_oidc" {
  description = "Crear Workload Identity Pool/Provider para GitHub Actions (true en prod, false en entornos secundarios que lo compartan)."
  type        = bool
  default     = true
}
