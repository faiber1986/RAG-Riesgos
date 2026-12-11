# Cuenta de servicio de mínimo privilegio para los nodos GKE (nunca usar la default Compute SA con Editor).
resource "google_service_account" "gke_nodes" {
  project      = var.project_id
  account_id   = "${local.name_prefix}-nodes-sa"
  display_name = "GKE Nodes Least-Privilege SA (${var.environment})"
}

resource "google_project_iam_member" "gke_nodes_roles" {
  for_each = toset([
    "roles/artifactregistry.reader",
    "roles/storage.objectViewer",
    "roles/logging.logWriter",
    "roles/monitoring.metricWriter",
    "roles/monitoring.viewer",
  ])

  project = var.project_id
  role    = each.value
  member  = "serviceAccount:${google_service_account.gke_nodes.email}"
}

# Clúster GKE Standard ZONAL:
# 1 zona (us-central1-a) => la tarifa de control plane ($0.10/h) queda 100% cubierta
# por el crédito permanente GKE Free Tier ($74.40/mes).
resource "google_container_cluster" "primary" {
  project  = var.project_id
  name     = "${local.name_prefix}-gke"
  location = var.zone

  network    = google_compute_network.vpc.id
  subnetwork = google_compute_subnetwork.gke_subnet.id

  remove_default_node_pool = true
  initial_node_count       = 1

  # Permite ejecutar `terraform destroy` al terminar cada sesión FinOps sin bloqueo manual.
  deletion_protection = false

  resource_labels = local.common_labels

  ip_allocation_policy {
    cluster_secondary_range_name  = "pods-range"
    services_secondary_range_name = "services-range"
  }

  logging_config {
    enable_components = ["SYSTEM_COMPONENTS", "WORKLOADS"]
  }

  monitoring_config {
    enable_components = ["SYSTEM_COMPONENTS"]
    managed_prometheus {
      # Usamos nuestro propio Prometheus + Grafana vía Helm en namespace `monitoring`
      # (requisito explícito de Estud-IA Semana 4 · Sesión 8). Desactivar GMP ahorra RAM y costos.
      enabled = false
    }
  }
}

resource "google_container_node_pool" "primary_nodes" {
  project    = var.project_id
  name       = "${local.name_prefix}-spot-pool"
  location   = var.zone
  cluster    = google_container_cluster.primary.name
  node_count = var.node_count

  management {
    auto_repair  = true
    auto_upgrade = true
  }

  node_config {
    machine_type    = var.machine_type
    spot            = var.use_spot_nodes
    disk_size_gb    = 45
    disk_type       = "pd-balanced"
    service_account = google_service_account.gke_nodes.email

    oauth_scopes = [
      "https://www.googleapis.com/auth/cloud-platform"
    ]

    labels = local.common_labels
    tags   = ["${local.name_prefix}-gke-node"]
  }

  depends_on = [google_project_iam_member.gke_nodes_roles]
}
