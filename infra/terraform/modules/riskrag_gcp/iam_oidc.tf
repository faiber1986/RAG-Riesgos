# Autenticación Zero-Key (Workload Identity Federation - OIDC) para GitHub Actions (FRO-7).
# Evita crear y guardar llaves JSON estáticas de Service Account en GitHub Secrets.

resource "google_service_account" "github_ci" {
  count        = var.enable_oidc ? 1 : 0
  project      = var.project_id
  account_id   = "${local.name_prefix}-gh-actions"
  display_name = "GitHub Actions CI/CD SA (${var.environment})"
}

resource "google_project_iam_member" "github_ci_roles" {
  for_each = var.enable_oidc ? toset([
    "roles/artifactregistry.writer",
    "roles/container.developer",
    "roles/storage.objectAdmin",
  ]) : toset([])

  project = var.project_id
  role    = each.value
  member  = "serviceAccount:${google_service_account.github_ci[0].email}"
}

resource "google_iam_workload_identity_pool" "github_pool" {
  count                     = var.enable_oidc ? 1 : 0
  project                   = var.project_id
  workload_identity_pool_id = "${local.name_prefix}-gh-pool"
  display_name              = "GitHub Actions Pool (${var.environment})"
}

resource "google_iam_workload_identity_pool_provider" "github_provider" {
  count                              = var.enable_oidc ? 1 : 0
  project                            = var.project_id
  workload_identity_pool_id          = google_iam_workload_identity_pool.github_pool[0].workload_identity_pool_id
  workload_identity_pool_provider_id = "github-oidc"
  display_name                       = "GitHub OIDC Provider"

  attribute_mapping = {
    "google.subject"       = "assertion.sub"
    "attribute.actor"      = "assertion.actor"
    "attribute.repository" = "assertion.repository"
  }

  # Bloquea tokens OIDC de cualquier otro repositorio de GitHub que no sea el nuestro.
  attribute_condition = "assertion.repository == '${var.github_repository}'"

  oidc {
    issuer_uri = "https://token.actions.githubusercontent.com"
  }
}

resource "google_service_account_iam_member" "github_oidc_binding" {
  count              = var.enable_oidc ? 1 : 0
  service_account_id = google_service_account.github_ci[0].name
  role               = "roles/iam.workloadIdentityUser"
  member             = "principalSet://iam.googleapis.com/${google_iam_workload_identity_pool.github_pool[0].name}/attribute.repository/${var.github_repository}"
}
