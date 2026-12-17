# OpenObserve UI at observe.<base_domain>, behind Cloudflare Access and the OpenObserve login.
# Disabled by default (platform-foundation/T10). Only the UI port is routed.

locals {
  openobserve_host = "observe.${var.base_domain}"
}

resource "kubernetes_ingress_v1" "openobserve" {
  count = var.openobserve_ingress_enabled && var.openobserve_enabled ? 1 : 0

  metadata {
    name      = "openobserve"
    namespace = "monitoring"
    annotations = {
      "nginx.ingress.kubernetes.io/proxy-body-size"    = "8m"
      "nginx.ingress.kubernetes.io/proxy-read-timeout" = "300"
      "nginx.ingress.kubernetes.io/proxy-send-timeout" = "300"
      "nginx.ingress.kubernetes.io/backend-protocol"   = "HTTP"
    }
  }

  spec {
    ingress_class_name = "nginx"

    tls {
      secret_name = "cloudflare-origin"
      hosts       = [local.openobserve_host]
    }

    rule {
      host = local.openobserve_host

      http {
        path {
          path      = "/"
          path_type = "Prefix"

          backend {
            service {
              name = "openobserve"
              port {
                number = 5080
              }
            }
          }
        }
      }
    }
  }

  depends_on = [helm_release.ingress_nginx, kubernetes_secret_v1.cloudflare_origin_monitoring]

  lifecycle {
    precondition {
      condition     = var.headlamp_enabled
      error_message = "openobserve_ingress_enabled requires headlamp_enabled = true, because the cloudflare-origin secret in the monitoring namespace is created only while headlamp_enabled is true."
    }
  }
}
