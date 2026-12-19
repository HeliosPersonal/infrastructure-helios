# Observability

Grafana Alloy in the `monitoring` namespace is the single collection point. It receives OTLP pushes from apps, scrapes Prometheus endpoints in the cluster, and tails pod logs of the platform and application namespaces. All telemetry (scrapes, pod logs and OTLP) goes to OpenObserve (see [OpenObserve route](#openobserve-route)). Grafana Cloud is no longer used.

Alloy config: `terraform/values/alloy-values.yaml` (`alloy.configMap.content`). Apply Terraform after editing. Helm rolls the ConfigMap, so no manual restart is needed.

## Signal Routing

| Signal | Source | Method | Destination |
|--------|--------|--------|-------------|
| App metrics | OTLP exporter | Push | Alloy → OpenObserve |
| Infra metrics | cAdvisor, kube-state-metrics, node-exporter, ingress-nginx, Redis, Postgres, Keycloak (:9000), RabbitMQ (:15692), cloudflared, CoreDNS, OpenObserve | Scrape | Alloy → OpenObserve |
| Traces | OTLP exporter | Push | Alloy → OpenObserve |
| .NET logs | OpenTelemetry log exporter | Push (OTLP) | Alloy → OpenObserve |
| Pod logs (apps and platform) | stdout | Pod log tail | Alloy → OpenObserve |
| Kubernetes events | Kubernetes API | Event source | Alloy → OpenObserve |

Pod log tailing covers these namespaces (one explicit keep rule in `discovery.relabel "pod_logs"`, no wildcard): `apps-staging`, `apps-production`, `infra-production`, `ingress`, `monitoring` and `kube-system`. Pods that are Pending, Succeeded, Failed or Unknown are skipped. There is no app-label allowlist any more. The `app` stream label is the pod label `app`, else `app.kubernetes.io/name`, else `k8s-app`, else the pod controller name. Kubernetes events of the cluster are collected too and stored as platform logs. .NET services write their logs to stdout, which Alloy tails, while their traces and metrics come from OTLP (they do not push OTLP logs, verified in OpenObserve), so tailing them is intended and not a duplicate. OpenObserve's own INFO access-log lines for ingestion (`/v1/metrics|traces|logs`, Prometheus write, Loki push), `GET /metrics` and `GET /healthz` are dropped before shipping, because Alloy's own ingestion would otherwise feed a loop; Also dropped are INFO lines of the modules `promql_service::search` and `service::search` and access-log lines with HTTP status 200 (search noise); UI, WARN, ERROR, non-200 and other INFO lines are kept. Also dropped are OpenObserve INFO lines of `search::datafusion::`, `openobserve_jobs::job::files::pack` and `search_service::cluster::flight` (internal search and pack noise), RabbitMQ `[info]` connection lifecycle lines (accepting and closing AMQP connection, authenticated successfully, authenticated and granted access) and the .NET Polly success lines in `overflow-apps` (`info: Polly[2]`/`[3]`, `Handled: 'False'` attempts and executed pipelines; warn, fail and `Handled: 'True'` are kept). The `app` label of Deployment pods has the ReplicaSet hash stripped and that of CronJob pods the numeric run suffix of 6 or more digits (for example `openobserve-heartbeat-29961397` becomes `openobserve-heartbeat`) (priority: `app`, `app.kubernetes.io/name`, `k8s-app`, controller name).

Scrapes. Besides the earlier jobs, Alloy scrapes Postgres (`infra-production`, `app.kubernetes.io/name=postgresql`, port 9187), Keycloak (`infra-production`, `app.kubernetes.io/name=keycloak`, port 9000), RabbitMQ (`infra-production`, `app.kubernetes.io/name=rabbitmq`, port 15692), cloudflared (`ingress`, `app=cloudflared`, port 2000), CoreDNS (`kube-system`, `k8s-app=kube-dns`, port 9153) and OpenObserve itself (`monitoring`, `app.kubernetes.io/name=openobserve-standalone`, port 5080, basic auth from `OPENOBSERVE_USER` and `OPENOBSERVE_PASSWORD`). These jobs, ingress-nginx and Redis run every minute; cAdvisor, kube-state-metrics and node-exporter stay at 5 minutes.

Log delivery. `loki.write` retries a failed push for about 25 minutes (`max_backoff_retries = 20`, `max_backoff_period = "2m"`), so an OpenObserve restart or a short overload does not drop the batches. A 4xx answer is never retried; blank lines are dropped before the write because OpenObserve rejects a whole push with HTTP 400 when one entry is empty.

Retention. OpenObserve keeps streams for 7 days by default (global `ZO_COMPACT_DATA_RETENTION_DAYS`, `criteria.openobserve.retentionDays`, allowed range 7 to 30). Stream-level settings override it and are managed in `terraform/openobserve-config` (`streams.tf`): the `default` logs stream is kept for 30 days and the `default` traces stream for 7. The `storage_size` in the stream list is the raw size; the stored (compressed) size is far smaller (about 30 times for traces). The PVC size of 20Gi is nominal on `local-path`; the limit is not enforced, so watch the node disk (the `node-disk-low` alert).

Self-metrics of Alloy. The fan-out candidate relabel `candidate_scrape` drops the series of the Alloy self scrape that nobody reads: `go_*`, `process_*`, `promhttp_*`, `prometheus_*`, `otelcol_*`, `loki_*` and the `alloy_component|fanout|labelstore|prometheus|resources|runtime|tcp` families. `alloy_build_info` and `alloy_config_*` stay, and so do `loki_write_dropped_entries_total` and `otelcol_exporter_send_failed_*`, the export-failure counters read by the `alloy-dropping-data` alert. The drop is limited to job `integrations/self`, so the Go and process series of the other exporters are kept. Alloy's own endpoint (`:12345/metrics`) is unchanged, so the ingest-rate counters of the capacity check still read from there.

## Alerts and notification text

The Telegram template, the destination and the ten alerts are code in [`terraform/openobserve-config`](../terraform/openobserve-config/README.md): a separate Terraform module with its own state, run by hand with `./tf.sh` (not part of the deploy workflow). Four of them watch the pipeline itself: OpenObserve ingestion errors, Postgres down, Alloy export failures (from the Alloy log lines) and Alloy dropped log entries (from the counter `loki_write_dropped_entries_total`, which still arrives when the log lines are lost). Its secrets, the Telegram bot token and chat id and the OpenObserve login, come from Infisical (`infra-production`, `prod`); nothing is typed or kept on disk. All notification text is English. The notification link is `{alert_url}` with the public host prepended, because OpenObserve returns a relative path. The three dashboards (`dashboards/*.json`) and the per-stream retention are in the same module; a dashboard edited only in the UI is overwritten by the next apply.

## OpenObserve route

Alloy sends every signal to OpenObserve and nothing else; the Grafana Cloud export was retired and its credentials are revoked by the owner after the apply. OpenObserve holds data only from the moment each signal was switched; older Grafana data was never copied.

| Signal | Scope | Alloy entry point | OpenObserve destination |
|--------|-------|-------------------|-------------------------|
| Infra metrics (twelve scrapes: `alloy`, `cadvisor`, `kube_state_metrics`, `node_exporter`, `nginx_ingress`, `redis`, `postgres`, `keycloak`, `rabbitmq`, `cloudflared`, `coredns`, `openobserve`) | `platform` | `prometheus.relabel.candidate_scrape` | `prometheus.remote_write "openobserve"` |
| Pod logs of the six namespaces | `overflow-apps` for `apps-staging` and `apps-production`, `platform` for the others | `loki.process.candidate_pod_logs` | `loki.write "openobserve"` |
| Kubernetes events | `platform` | `loki.process.candidate_pod_logs` | `loki.write "openobserve"` |
| OTLP metrics, traces and logs from apps | all producers (not gated by `olympus.scope`) | `otelcol.processor.batch.candidate` | `otelcol.exporter.otlphttp "openobserve"` |

Scope list. The variable admits only `platform` and `overflow-apps`; `constant-learning` is not a scope id and Terraform rejects it. `openobserve_enabled` must be true and the list non-empty, because every signal now depends on the OpenObserve components and Alloy reads the credentials from Secret `openobserve-root` (environment variables `OPENOBSERVE_USER` and `OPENOBSERVE_PASSWORD`). OTLP signals, including Constant Learning, are no longer gated by `olympus.scope`.

Label contract (`olympus.scope`):

- OTLP signals: no gate; all signals reach OpenObserve. Producers may still set `olympus.scope` through `OTEL_RESOURCE_ATTRIBUTES`.
- Scrape metrics: Alloy stamps `olympus_scope="platform"` itself and keeps only matches.
- Pod logs: pod discovery sets `olympus_scope` (`overflow-apps` for the app namespaces, `platform` otherwise) and events are stamped `platform`; the Helios template defaults a missing scope to `overflow-apps` and never overwrites an existing one.

Rollback. The retirement is one merge commit; to roll it back run `git revert -m 1 <merge sha>` while the old Grafana token still exists. Once the token is revoked the rollback no longer restores the Grafana export (ARCH-36 ruling 6). The evidence of each cutover is in [OPENOBSERVE_CUTOVER.md](OPENOBSERVE_CUTOVER.md).

## Endpoints

OTLP gRPC and HTTP addresses: [QUICK_REFERENCE.md](QUICK_REFERENCE.md#internal-endpoints). They are also available as `terraform output otlp_grpc_endpoint` and `terraform output otlp_http_endpoint`.

Apps need only `OTEL_EXPORTER_OTLP_ENDPOINT`, `OTEL_SERVICE_NAME` and `OTEL_RESOURCE_ATTRIBUTES` (for example `deployment.environment.name=production`). Instrumentation code lives in the application repositories.

## Application telemetry standard

What an application emits (resource attributes, JSON log fields, span names, metric names and units, label rules) is defined once for every Olympus solution in the [Olympus observability standard](https://github.com/HeliosPersonal/olympus/blob/main/docs/foundation/observability-standard.md) (decision ARCH-38). Helios only transports it; this guide does not repeat it. Alloy applies no filter on these attributes, so a service that follows the standard needs no Helios change.

What a standard-compliant service looks like at the Helios edge:

| Standard | Seen here |
|---|---|
| `service.name`, `service.namespace`, `service.version`, `deployment.environment.name` | OTLP resource attributes, passed through by Alloy; set by the app from `OTEL_SERVICE_NAME` and `OTEL_RESOURCE_ATTRIBUTES` |
| Logs: JSON on stdout or stderr with `timestamp`, `level` (lower case), `message`, `service.name`, `trace_id`, `span_id` | Tailed from the pod. `stage.json` in `loki.process "pod_logs"` already promotes `level` to a label for these lines. The event time comes from `time` (pino) or, when absent, `timestamp`. `trace_id` and `span_id` are promoted to labels (stored as fields), which links a log line to its trace |
| Metrics: durations in seconds, unit `s` | Arrive over OTLP. OpenObserve stores the series without a unit suffix (`trainer_today_ready_bucket`, not `..._seconds_bucket`); the unit is in the metric metadata |

Event time: `stage.template` falls back from `time` to `timestamp` before `stage.timestamp`, so a contract log line is stored with its own event time. `time` wins when both exist; lines with neither (plain text) keep the collection time.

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

To drop a noisy metric family, add a `rule` with `action = "drop"` to the scrape's relabel rules. To tail logs of another namespace, add it to the namespace keep regex of the `pod_logs` relabel rule and give it a scope.

Memory. OpenObserve runs with a 4Gi limit and `ZO_MEM_TABLE_MAX_SIZE` of 2048 (MiB, 50% of the limit), because 1160+ metric streams overflowed the memtables at 1536Mi.
