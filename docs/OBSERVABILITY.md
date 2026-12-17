# Observability

Grafana Alloy in the `monitoring` namespace is the single collection point. It receives OTLP pushes from apps, scrapes Prometheus endpoints in the cluster, and tails selected pod logs. Everything is forwarded to Grafana Cloud.

Alloy config: `terraform/values/alloy-values.yaml` (`alloy.configMap.content`). Apply Terraform after editing. Helm rolls the ConfigMap, so no manual restart is needed.

## Signal Routing

| Signal | Source | Method | Destination |
|--------|--------|--------|-------------|
| App metrics | OTLP exporter | Push | Alloy → Prometheus remote write |
| Infra metrics | cAdvisor, kube-state-metrics, node-exporter, ingress-nginx, Redis | Scrape | Alloy → Prometheus remote write |
| Traces | OTLP exporter | Push | Alloy → Tempo |
| .NET logs | OpenTelemetry log exporter | Push (OTLP) | Alloy → Loki |
| Next.js (`overflow-webapp`) logs | stdout | Pod log tail | Alloy → Loki |

Pod log tailing is limited to the `apps-staging` and `apps-production` namespaces and to the `overflow-webapp` app label (`discovery.relabel "pod_logs"`). Do not enable tailing for .NET services; they already send logs over OTLP and tailing would duplicate them.

## Endpoints

OTLP gRPC and HTTP addresses: [QUICK_REFERENCE.md](QUICK_REFERENCE.md#internal-endpoints). They are also available as `terraform output otlp_grpc_endpoint` and `terraform output otlp_http_endpoint`.

Apps need only `OTEL_EXPORTER_OTLP_ENDPOINT`, `OTEL_SERVICE_NAME` and `OTEL_RESOURCE_ATTRIBUTES` (for example `deployment.environment=production`). Instrumentation code lives in the application repositories.

## OpenObserve UI

The OpenObserve UI is at `https://observe.devoverflow.org`, through the Cloudflare Tunnel and `ingress-nginx`. It is off until `openobserve_ingress_enabled` is true. The ingress needs `headlamp_enabled`, because the `cloudflare-origin` secret in `monitoring` comes from Headlamp.

Two logins are required, in this order:

1. Cloudflare Access (Zero Trust application `OpenObserve`, one Allow policy for the owner).
2. The OpenObserve root account (credentials in the `openobserve-root` Secret; never paste them in chat or the repository).

Only port 5080 is reachable from `ingress-nginx`. gRPC ingestion (5081) stays inside `monitoring`.

Rollback: set `openobserve_ingress_enabled` back to `false` and apply (removes the ingress and the NetworkPolicy rule), then delete the public hostname row `observe` in the tunnel and the Access application in Cloudflare Zero Trust. Without a tunnel row, `kubectl -n monitoring port-forward svc/openobserve 5080:5080` still reaches the UI.

## Log Labels (pino JSON)

Next.js logs are JSON from pino. `loki.process "pod_logs"` parses them and adds these labels:

| Label | Source |
|-------|--------|
| `level` | pino level (`info`, `warn`, `error`, `debug`, `fatal`) |
| `module` | logger name set in the app (`createLogger("auth")`) |

Non-JSON lines (such as the Next.js startup banner) are kept, without labels.

Example query:
```logql
{app="overflow-webapp", namespace="apps-production", level="error"}
```

## Adding a Scrape Target

Add a discovery block and a scrape block to `alloy-values.yaml`. Example for a pod labelled `app.kubernetes.io/name=my-service` in `infra-production`, exposing metrics on port 9090:

```alloy
discovery.relabel "my_service" {
  targets = discovery.kubernetes.pods.targets

  rule {
    source_labels = ["__meta_kubernetes_namespace"]
    regex         = "infra-production"
    action        = "keep"
  }
  rule {
    source_labels = ["__meta_kubernetes_pod_label_app_kubernetes_io_name"]
    regex         = "my-service"
    action        = "keep"
  }
  rule {
    source_labels = ["__address__"]
    regex         = "([^:]+)(?::\\d+)?"
    replacement   = "$1:9090"
    target_label  = "__address__"
  }
}

prometheus.scrape "my_service" {
  targets         = discovery.relabel.my_service.output
  job_name        = "my-service"
  scrape_interval = "1m"
  forward_to      = [prometheus.remote_write.grafanacloud.receiver]
}
```

To drop a noisy metric family, add a `rule` with `action = "drop"` to the scrape's relabel rules. To tail logs for another app, extend the `regex` of the `pod_logs` relabel rule (`overflow-webapp|my-app`).
