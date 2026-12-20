# ====================================================================================
# KEYCLOAK - Identity and Access Management
# ====================================================================================
# Deploys Keycloak authentication server for user management and SSO
# Includes embedded PostgreSQL database for Keycloak data storage
# ====================================================================================
# Keycloak authentication server for production environment
# Provides OAuth2/OIDC authentication, user management, and SSO capabilities
resource "helm_release" "keycloak" {
  name             = "keycloak"
  namespace        = kubernetes_namespace_v1.infra_production.metadata[0].name
  repository       = "oci://registry-1.docker.io/cloudpirates"
  chart            = "keycloak"
  version          = "0.23.0"
  create_namespace = false

  depends_on = [kubernetes_namespace_v1.infra_production]

  set = [
    # Admin user configuration
    {
      name  = "keycloak.adminUser"
      value = var.keycloak_admin_user
    },
    # Embedded PostgreSQL database for Keycloak data persistence
    {
      name  = "postgres.enabled"
      value = "true"
    },
    {
      name  = "postgres.auth.database"
      value = "keycloak"
    },
    {
      name  = "postgres.auth.username"
      value = "postgres"
    },
    # Pin the embedded PostgreSQL image. The subchart default is "18.0@sha256:..." and
    # image.tag carries the digest too, so the tag must be overridden together with it.
    # Same-major (18.x) bumps only; a major upgrade needs a dump/restore.
    {
      name  = "postgres.image.tag"
      value = "18.7@sha256:64c8b0d31e4ab6ea665e8426ea406a94bf52de3c05b3a4a8bf713704eefa9328"
    },
    # Enable Prometheus metrics endpoint (management port 9000); chart 0.23.0 reads the top-level key
    {
      name  = "metrics.enabled"
      value = "true"
    },
    # Production mode configuration
    {
      name  = "keycloak.production"
      value = "true"
    },
    # Public hostname configuration
    {
      name  = "keycloak.hostname"
      value = local.keycloak_host
    },
    # Disable strict hostname checking for flexible resolution
    {
      name  = "keycloak.hostnameStrict"
      value = "false"
    },
    # Trust X-Forwarded-* headers from nginx ingress controller
    {
      name  = "keycloak.proxyHeaders"
      value = "xforwarded"
    },
    # Resource limits — Keycloak is a JVM app; give it enough heap headroom
    {
      name  = "resources.requests.memory"
      value = "1Gi"
    },
    {
      name  = "resources.requests.cpu"
      value = "250m"
    },
    {
      name  = "resources.limits.memory"
      value = "2Gi"
    },
    {
      name  = "resources.limits.cpu"
      value = "1000m"
    },
    {
      name  = "postgres.resources.requests.cpu"
      value = "100m"
    },
    {
      name  = "postgres.resources.requests.memory"
      value = "128Mi"
    },
    {
      name  = "postgres.resources.limits.cpu"
      value = "500m"
    },
    {
      name  = "postgres.resources.limits.memory"
      value = "512Mi"
    },
  ]

  set_sensitive = [
    {
      name  = "keycloak.adminPassword"
      value = var.keycloak_admin_password
    },
    {
      name  = "postgres.auth.password"
      value = var.keycloak_postgres_password
    },
  ]
}
