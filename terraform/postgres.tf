# ====================================================================================
# POSTGRESQL DATABASE
# ====================================================================================
# Deploys a single shared PostgreSQL instance for all environments
# Applications create their own databases within this instance
# Uses Bitnami PostgreSQL Helm chart with persistent storage
# ====================================================================================

# Shared PostgreSQL instance for all environments
# Applications connect and create their own databases (staging_*, production_*)
resource "helm_release" "postgres" {
  name             = "postgres"
  namespace        = kubernetes_namespace.infra_production.metadata[0].name
  repository       = "oci://registry-1.docker.io/bitnamicharts"
  chart            = "postgresql"
  version          = "18.12.32"
  create_namespace = false

  depends_on = [kubernetes_namespace.infra_production]

  set_sensitive = [
    # Database authentication - single admin password for all access
    {
      name  = "auth.postgresPassword"
      value = var.pg_password
    },
  ]

  set = [
    {
      name  = "auth.username"
      value = "postgres"
    },
    {
      name  = "auth.database"
      value = "postgres"
    },
    # Persistent storage configuration
    {
      name  = "primary.persistence.size"
      value = var.pg_storage_size
    },
    {
      name  = "primary.persistence.storageClass"
      value = var.pg_storage_class
    },
    {
      name  = "fullnameOverride"
      value = "postgres"
    },
    # Enable metrics for monitoring
    {
      name  = "metrics.enabled"
      value = "true"
    },
    # Resource limits — shared instance for all environments
    {
      name  = "primary.resources.requests.memory"
      value = "256Mi"
    },
    {
      name  = "primary.resources.requests.cpu"
      value = "250m"
    },
    {
      name  = "primary.resources.limits.memory"
      value = "1Gi"
    },
    {
      name  = "primary.resources.limits.cpu"
      value = "1000m"
    },
  ]
}

