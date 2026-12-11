locals {
  name_prefix = "riskrag-${var.environment}"
  common_labels = {
    project     = "riskrag"
    environment = var.environment
    managed_by  = "terraform"
    course      = "estud-ia-cloud"
  }
}

resource "google_compute_network" "vpc" {
  project                 = var.project_id
  name                    = "${local.name_prefix}-vpc"
  auto_create_subnetworks = false
  description             = "VPC dedicada para RiskRAG (${var.environment})"
}

resource "google_compute_subnetwork" "gke_subnet" {
  project                  = var.project_id
  name                     = "${local.name_prefix}-subnet"
  ip_cidr_range            = var.environment == "prod" ? "10.10.0.0/20" : "10.11.0.0/20"
  region                   = var.region
  network                  = google_compute_network.vpc.id
  private_ip_google_access = true

  secondary_ip_range {
    range_name    = "pods-range"
    ip_cidr_range = var.environment == "prod" ? "10.20.0.0/16" : "10.21.0.0/16"
  }

  secondary_ip_range {
    range_name    = "services-range"
    ip_cidr_range = var.environment == "prod" ? "10.30.0.0/20" : "10.31.0.0/20"
  }
}
