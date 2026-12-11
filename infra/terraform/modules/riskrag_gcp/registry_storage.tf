resource "google_artifact_registry_repository" "docker_repo" {
  project       = var.project_id
  location      = var.region
  repository_id = "${local.name_prefix}-repo"
  description   = "Registro Docker para imágenes CPU-only de RiskRAG (${var.environment})"
  format        = "DOCKER"
  labels        = local.common_labels

  cleanup_policies {
    id     = "keep-most-recent-5"
    action = "KEEP"
    most_recent_versions {
      keep_count = 5
    }
  }
}

resource "google_storage_bucket" "seed_bucket" {
  project                     = var.project_id
  name                        = "${var.project_id}-${local.name_prefix}-seed"
  location                    = var.region
  uniform_bucket_level_access = true
  force_destroy               = false
  labels                      = local.common_labels

  versioning {
    enabled = true
  }
}
