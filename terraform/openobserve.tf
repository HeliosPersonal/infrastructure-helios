# ====================================================================================
# OPENOBSERVE (single node, private)
# ====================================================================================
# Disabled by default. Reachable only from pods in the monitoring namespace, plus
# the ingress-nginx pods on port 5080 when openobserve_ingress_enabled is true
# (see openobserve_ingress.tf). No output.
# ====================================================================================

resource "kubernetes_secret_v1" "openobserve_root" {
  count = var.openobserve_enabled ? 1 : 0

  metadata {
    name      = "openobserve-root"
    namespace = kubernetes_namespace_v1.monitoring.metadata[0].name
  }

  type = "Opaque"

  data = {
    ZO_ROOT_USER_EMAIL    = var.openobserve_root_user_email
    ZO_ROOT_USER_PASSWORD = var.openobserve_root_user_password
  }

  lifecycle {
    precondition {
      condition     = var.openobserve_root_user_email != "" && length(var.openobserve_root_user_password) >= 16 && length(var.openobserve_root_user_password) <= 128 && can(regex("[a-z]", var.openobserve_root_user_password)) && can(regex("[A-Z]", var.openobserve_root_user_password)) && can(regex("[0-9]", var.openobserve_root_user_password)) && can(regex("[^A-Za-z0-9]", var.openobserve_root_user_password))
      error_message = "openobserve_root_user_email must be non-empty and openobserve_root_user_password must be 16 to 128 characters with at least one upper case letter, one lower case letter, one digit and one special character when openobserve_enabled is true (OpenObserve refuses to start with a weaker password)."
    }
  }
}

resource "helm_release" "openobserve" {
  count = var.openobserve_enabled ? 1 : 0

  name       = "openobserve"
  namespace  = "monitoring"
  repository = "https://charts.openobserve.ai"
  chart      = "openobserve-standalone"
  version    = "1.1.11"

  values     = [file("${path.module}/values/openobserve-values.yaml")]
  depends_on = [kubernetes_secret_v1.openobserve_root]

  wait    = true
  timeout = 600
}

resource "kubernetes_network_policy_v1" "openobserve" {
  count = var.openobserve_enabled ? 1 : 0

  metadata {
    name      = "openobserve-ingress"
    namespace = "monitoring"
  }

  spec {
    pod_selector {
      match_labels = {
        "app.kubernetes.io/name" = "openobserve-standalone"
      }
    }

    policy_types = ["Ingress"]

    ingress {
      from {
        namespace_selector {
          match_labels = {
            "kubernetes.io/metadata.name" = "monitoring"
          }
        }
      }

      ports {
        port     = "5080"
        protocol = "TCP"
      }

      ports {
        port     = "5081"
        protocol = "TCP"
      }
    }

    # UI only, from the ingress controller; gRPC (5081) stays private
    dynamic "ingress" {
      for_each = var.openobserve_ingress_enabled ? [1] : []

      content {
        from {
          namespace_selector {
            match_labels = {
              "kubernetes.io/metadata.name" = "ingress"
            }
          }

          pod_selector {
            match_labels = {
              "app.kubernetes.io/name" = "ingress-nginx"
            }
          }
        }

        ports {
          port     = "5080"
          protocol = "TCP"
        }
      }
    }
  }
}
