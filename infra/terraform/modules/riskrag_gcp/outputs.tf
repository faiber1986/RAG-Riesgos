output "cluster_name" {
  description = "Nombre del clúster GKE Zonal."
  value       = google_container_cluster.primary.name
}

output "cluster_zone" {
  description = "Zona donde corre el clúster GKE."
  value       = google_container_cluster.primary.location
}

output "artifact_registry_url" {
  description = "URL base del repositorio Docker en Artifact Registry."
  value       = "${var.region}-docker.pkg.dev/${var.project_id}/${google_artifact_registry_repository.docker_repo.repository_id}"
}

output "seed_bucket_name" {
  description = "Bucket GCS que almacena los snapshots de Qdrant y Neo4j."
  value       = google_storage_bucket.seed_bucket.name
}

output "workload_identity_provider" {
  description = "Resource name del Workload Identity Provider para configurar en GitHub Actions."
  value       = var.enable_oidc ? google_iam_workload_identity_pool_provider.github_provider[0].name : null
}

output "github_actions_service_account" {
  description = "Email de la Service Account utilizada por GitHub Actions vía OIDC."
  value       = var.enable_oidc ? google_service_account.github_ci[0].email : null
}
