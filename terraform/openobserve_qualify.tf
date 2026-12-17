# ====================================================================================
# OPENOBSERVE QUALIFICATION (platform-foundation/T7)
# ====================================================================================
# Every resource is disabled by default. Enable one flag per reviewed commit in
# variables.tf. The qualification Alloy is a second release; the live grafana-alloy
# release is not touched. Only platform-scoped signals reach OpenObserve.
# ====================================================================================

resource "helm_release" "alloy_qualify" {
  count = var.openobserve_qualify_enabled ? 1 : 0

  name       = "grafana-alloy-qualify"
  namespace  = "monitoring"
  repository = "https://grafana.github.io/helm-charts"
  chart      = "alloy"
  version    = "1.16.0"

  values = [templatefile("${path.module}/values/alloy-qualify-values.yaml", {
    fanout_config = indent(6, templatefile("${path.module}/values/alloy-fanout.alloy.tftpl", {
      openobserve_url       = "http://openobserve.monitoring.svc.cluster.local:5080"
      openobserve_org       = "default"
      candidate_scope_regex = "^(platform)$"
      retry_max_elapsed     = "60s"
      queue_size            = 1000
      otlp_encoding         = "proto"
    }))
  })]

  depends_on = [kubernetes_secret_v1.openobserve_root]

  lifecycle {
    precondition {
      condition     = var.openobserve_enabled
      error_message = "openobserve_qualify_enabled requires openobserve_enabled to be true: the qualification Alloy needs OpenObserve and its openobserve-root Secret, otherwise the release waits until the 600 s timeout."
    }
  }

  wait          = true
  wait_for_jobs = true
  timeout       = 600
}

resource "kubernetes_deployment_v1" "qualify_heartbeat" {
  count = var.openobserve_qualify_enabled ? 1 : 0

  metadata {
    name      = "qualify-heartbeat"
    namespace = "monitoring"
    labels = {
      app = "qualify-heartbeat"
    }
  }

  spec {
    replicas = 1

    selector {
      match_labels = {
        app = "qualify-heartbeat"
      }
    }

    template {
      metadata {
        labels = {
          app = "qualify-heartbeat"
        }
      }

      spec {
        container {
          name    = "heartbeat"
          image   = "curlimages/curl:8.11.1"
          command = ["/bin/sh", "-c"]
          args    = ["while true; do\n  T=$(date +%s)000000000\n  curl -fsS --max-time 5 -X POST -H 'Content-Type: application/json' http://grafana-alloy-qualify.monitoring.svc.cluster.local:4318/v1/metrics -d \"$(printf '{\"resourceMetrics\":[{\"resource\":{\"attributes\":[{\"key\":\"service.name\",\"value\":{\"stringValue\":\"qualify-heartbeat\"}},{\"key\":\"olympus.scope\",\"value\":{\"stringValue\":\"platform\"}}]},\"scopeMetrics\":[{\"scope\":{\"name\":\"qualify\"},\"metrics\":[{\"name\":\"olympus_qualify_heartbeat\",\"gauge\":{\"dataPoints\":[{\"asInt\":\"1\",\"timeUnixNano\":\"%s\"}]}}]}]}]}' \"$T\")\" || true\n  sleep 15\ndone"]

          resources {
            requests = {
              cpu    = "10m"
              memory = "16Mi"
            }
            limits = {
              cpu    = "50m"
              memory = "32Mi"
            }
          }
        }
      }
    }
  }
}

resource "kubernetes_secret_v1" "openobserve_heartbeat" {
  count = var.openobserve_heartbeat_enabled ? 1 : 0

  metadata {
    name      = "openobserve-heartbeat"
    namespace = "monitoring"
  }

  type = "Opaque"

  data = {
    url = var.openobserve_heartbeat_url
  }

  lifecycle {
    precondition {
      condition     = var.openobserve_heartbeat_url != "" && startswith(var.openobserve_heartbeat_url, "https://")
      error_message = "openobserve_heartbeat_url must be a non-empty https:// URL when openobserve_heartbeat_enabled is true."
    }
  }
}

resource "kubernetes_cron_job_v1" "openobserve_heartbeat" {
  count = var.openobserve_heartbeat_enabled ? 1 : 0

  metadata {
    name      = "openobserve-heartbeat"
    namespace = "monitoring"
  }

  spec {
    schedule                      = "* * * * *"
    concurrency_policy            = "Forbid"
    failed_jobs_history_limit     = 1
    successful_jobs_history_limit = 1

    job_template {
      metadata {}

      spec {
        backoff_limit = 0

        template {
          metadata {}

          spec {
            restart_policy = "Never"

            container {
              # Retries: the NetworkPolicy does not know the new pod IP in the first seconds, so early requests can fail.
              name    = "heartbeat"
              image   = "curlimages/curl:8.11.1"
              command = ["/bin/sh", "-c"]
              args    = ["curl -fsS --max-time 10 --retry 5 --retry-delay 3 --retry-connrefused http://openobserve.monitoring.svc.cluster.local:5080/healthz && curl -fsS --max-time 10 --retry 3 --retry-delay 3 \"$HEARTBEAT_URL\""]

              env {
                name = "HEARTBEAT_URL"
                value_from {
                  secret_key_ref {
                    name = "openobserve-heartbeat"
                    key  = "url"
                  }
                }
              }
            }
          }
        }
      }
    }
  }

  depends_on = [kubernetes_secret_v1.openobserve_heartbeat]
}
