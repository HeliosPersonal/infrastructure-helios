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
  namespace        = kubernetes_namespace_v1.infra_production.metadata[0].name
  repository       = "oci://registry-1.docker.io/bitnamicharts"
  chart            = "postgresql"
  version          = "18.12.32"
  create_namespace = false

  depends_on = [kubernetes_namespace_v1.infra_production]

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
    # Pin images by digest. The free bitnami/* repos publish only the floating "latest"
    # tag (versioned tags moved to the paid Bitnami Secure Images / bitnamilegacy), so a
    # pod restart could silently pull a different PostgreSQL. These are the digests of
    # what runs today (PostgreSQL 18.3, postgres-exporter). Bump deliberately: pull the
    # new "latest", check `psql --version` is still 18.x, update both digests together.
    {
      name  = "image.digest"
      value = "sha256:c30c796dcf96a67a405b905bf6aaf8d6c957d5c2fe729db6e67e2760e21fd9f8"
    },
    {
      name  = "metrics.image.digest"
      value = "sha256:d16fe5e0dcb42b83cb4de1b214cf5d38941cab79f9ca455e191e8172b517147a"
    },
    # Enable metrics for monitoring
    {
      name  = "metrics.enabled"
      value = "true"
    },
    {
      name  = "metrics.resources.requests.cpu"
      value = "25m"
    },
    {
      name  = "metrics.resources.requests.memory"
      value = "64Mi"
    },
    {
      name  = "metrics.resources.limits.cpu"
      value = "200m"
    },
    {
      name  = "metrics.resources.limits.memory"
      value = "192Mi"
    },
    {
      name  = "metrics.resources.requests.ephemeral-storage"
      value = "50Mi"
    },
    {
      name  = "metrics.resources.limits.ephemeral-storage"
      value = "2Gi"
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

