# Observability

Grafana Alloy in the `monitoring` namespace is the single collection point. It receives OTLP pushes from apps, scrapes Prometheus endpoints in the cluster, and tails selected pod logs. All telemetry (scrapes, pod logs and OTLP) goes to OpenObserve (see [OpenObserve route](#openobserve-route)). Grafana Cloud is no longer used.

Alloy config: `terraform/values/alloy-values.yaml` (`alloy.configMap.content`). Apply Terraform after editing. Helm rolls the ConfigMap, so no manual restart is needed.

## Signal Routing

| Signal | Source | Method | Destination |
|--------|--------|--------|-------------|
| App metrics | OTLP exporter | Push | Alloy → OpenObserve |
| Infra metrics | cAdvisor, kube-state-metrics, node-exporter, ingress-nginx, Redis | Scrape | Alloy → OpenObserve |
| Traces | OTLP exporter | Push | Alloy → OpenObserve |
| .NET logs | OpenTelemetry log exporter | Push (OTLP) | Alloy → OpenObserve |
| Next.js (`overflow-webapp`) logs | stdout | Pod log tail | Alloy → OpenObserve |

Pod log tailing is limited to the `apps-staging` and `apps-production` namespaces and to the `overflow-webapp` and `constant-learning` app labels (`discovery.relabel "pod_logs"`). Do not enable tailing for .NET services; they already send logs over OTLP and tailing would duplicate them.

## OpenObserve route

Alloy sends every signal to OpenObserve and nothing else; the Grafana Cloud export was retired and its credentials are revoked by the owner after the apply. OpenObserve holds data only from the moment each signal was switched; older Grafana data was never copied.

| Signal | Scope | Alloy entry point | OpenObserve destination |
|--------|-------|-------------------|-------------------------|
| Infra metrics (six scrapes: `alloy`, `cadvisor`, `kube_state_metrics`, `node_exporter`, `nginx_ingress`, `redis`) | `platform` | `prometheus.relabel.candidate_scrape` | `prometheus.remote_write "openobserve"` |
| Pod logs of `overflow-webapp` (and, after the allowlist change, `constant-learning`) | `overflow-apps` | `loki.process.candidate_pod_logs` | `loki.write "openobserve"` |
| OTLP metrics, traces and logs from apps | all producers (not gated by `olympus.scope`) | `otelcol.processor.batch.candidate` | `otelcol.exporter.otlphttp "openobserve"` |

Scope list. The variable admits only `platform` and `overflow-apps`; `constant-learning` is not a scope id and Terraform rejects it. `openobserve_enabled` must be true and the list non-empty, because every signal now depends on the OpenObserve components and Alloy reads the credentials from Secret `openobserve-root` (environment variables `OPENOBSERVE_USER` and `OPENOBSERVE_PASSWORD`). OTLP signals, including Constant Learning, are no longer gated by `olympus.scope`.

Label contract (`olympus.scope`):

- OTLP signals: no gate; all signals reach OpenObserve. Producers may still set `olympus.scope` through `OTEL_RESOURCE_ATTRIBUTES`.
- Scrape metrics: Alloy stamps `olympus_scope="platform"` itself and keeps only matches.
- Pod logs: the Helios template stamps `olympus_scope="overflow-apps"` on every pod-log record.

Rollback. The retirement is one merge commit; to roll it back run `git revert -m 1 <merge sha>` while the old Grafana token still exists. Once the token is revoked the rollback no longer restores the Grafana export (ARCH-36 ruling 6). The evidence of each cutover is in [OPENOBSERVE_CUTOVER.md](OPENOBSERVE_CUTOVER.md).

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
  forward_to      = [prometheus.relabel.candidate_scrape.receiver]
}
```

To drop a noisy metric family, add a `rule` with `action = "drop"` to the scrape's relabel rules. To tail logs for another app, extend the `regex` of the `pod_logs` relabel rule (`overflow-webapp|my-app`).
