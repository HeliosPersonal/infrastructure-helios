# OpenObserve cutover record

Evidence skeleton for platform-foundation/T8. The owner approves each live step; sections are filled with UTC timestamps and counts only. No secret, token or credential appears here.

## Cutoff

`CUTOFF` is the apply completion time of the first scope switch: 2026-12-17T16:33:48Z (PR 25, `Apply complete! Resources: 2 added, 1 changed, 0 destroyed.`). OpenObserve holds only data from this instant for scope `platform`; nothing from Grafana was copied. Earlier steps: PR 23 wiring (apply 2026-12-17T16:18:27Z, `2 added` generated files only, Alloy unchanged) and L1, the pod-log allowlist (PR 24, apply 2026-12-17T16:26:20Z, `2 added, 1 changed`, Alloy tails `constant-learning`).

## Scopes

| Scope | Pull request and apply (UTC) | Plan | Coverage check (S3) |
|---|---|---|---|
| `platform` | PR 25, apply 2026-12-17T16:33:48Z | `Plan: 2 to add, 1 to change, 0 to destroy.` only `helm_release.grafana_alloy` plus the two generated `local_file` | At 2026-12-17T16:45Z over 660 s with `olympus_scope = 'platform'`: S01 `alloy_build_info` 11, S02 `container_cpu_usage_seconds_total` 260, S03 `kube_pod_info` 534, S04 `node_load1` 13, S06 `redis_up` 11, S05 nginx-ingress job `go_gc_duration_seconds` 10 (the controller exports no `nginx_ingress_controller_*` metrics at all, 0 lines on `:10254/metrics`, so S05 delivers only process metrics; this is how the source behaves, not a routing fault) |
| `overflow-apps` | PR 26, apply 2026-12-17T17:11:41Z | `Plan: 2 to add, 1 to change, 0 to destroy.` only `helm_release.grafana_alloy` plus the two generated `local_file` | At 2026-12-17T17:14Z over 300 s: stream `default`, `app = overflow-webapp`, `olympus_scope = overflow-apps`, 12 records. `constant-learning`: 0 records in the window because the pod last wrote a log line at 2026-12-17T14:00Z; see Holds |
| `constant-learning` (S07 to S09) | not switched | n/a | Held, incumbent-only |

## Routes

One authoritative production route per scope: OpenObserve destination `telegram-olympus` (role `prod-owner`), the same Telegram chat as the T7 alerts. The incumbent Grafana route is not used for paging.

| Scope | OpenObserve rules (enabled) | Probe (S5) |
|---|---|---|
| `platform` | `platform-metrics-missing`, `node-disk-low`, `node-memory-low`, `pod-restart-loop` (T7), destination `telegram-olympus` | `cutover-probe-platform`: fired at 2026-12-17T16:57:37Z (Telegram message 1) and again at 2026-12-17T17:07:07Z, 9 min 30 s later, 30 s before the end of the 10-minute window (Telegram message 2); then deleted |
| `overflow-apps` | `overflow-webapp-logs-missing`: SQL `SELECT count(*) AS c FROM "default" WHERE app = 'overflow-webapp' HAVING count(*) < 1`, period 15 min, every 1 min, silence 60 min, destination `telegram-olympus`; the SQL returns a row only when no record matches (tested with `app = 'no-such-app'` returning `c = 0` and with `overflow-webapp` returning nothing) | `cutover-probe-overflow-apps` (silence 15 min): fired once at 2026-12-17T17:17:37Z, one Telegram message, no further send until deletion at 2026-12-17T17:30Z |

Probe settings note: an alert created through the v2 API takes its condition from the field `query_condition`; a body with `condition` is accepted and stored without conditions, and the alert then never fires. The first `cutover-probe-platform` attempts failed for that reason.

## Heartbeat

Not repeated in T8. The owner decided on 2026-12-17 to skip step H1: the external heartbeat was validated in T7 (R11, see `docs/OPENOBSERVE_QUALIFICATION.md`, TF about 307 s, recovery within 4 s) and still notifies the same chat.

## Capacity

Readings of 2026-12-17T17:20Z, about 47 minutes after `CUTOFF`:

| Check | Reading | Bound |
|---|---|---|
| `kubectl top node` CPU, memory | 171m (2%), 7722 Mi (16%) | `memoryWorkingSetP95RatioMax` 0.8 |
| Node requests, CPU and memory | 56 percent and 29 percent | `cpuRequestRatioMax`, `memoryRequestRatioMax` 0.8 |
| OpenObserve working set | 317 Mi of the 1536 Mi limit, 21 percent | at most 80 percent |
| Alloy | 222 Mi, 11m CPU | none |
| Node filesystem | 34.7 percent | `diskUsedRatioMax` 0.8 |
| PVC `data-openobserve-0` | the kubelet reports the whole node volume (34.7 percent used); local-path gives no 20 Gi quota, and the size of the OpenObserve directory was not measured | `pvcUsedRatioMax` 0.7 |
| Ingest rate (Alloy counters) | not measured | `criteria.ingest.*` |

## Rollback drill

Dropped by the owner (ARCH-36 ruling 5(f)): the migration from Grafana Cloud is irreversible. The recorded fallback is `FALLBACK_SHA` 346b7bd895770d01f7a49220b538a15ac4797bf2 (`tests/delivery/fixtures/alloy-values.base.sha`); reverting a scope pull request restores the previous Alloy configuration, and `test_empty_scopes_render_identical_to_base` proves that an empty scope list renders the base values. The revert pull request plan was not opened for this run.

## Holds

- Held scope `constant-learning` (signals S07 traces, S08 metrics, S09 logs): incumbent-only. They still went to Grafana until T9. Superseded on 2026-12-18 by platform-foundation/T9 (Helios PR 28): the Grafana export was removed and all OTLP goes to OpenObserve without the `olympus.scope` gate, so this hold no longer applies. `openobserve_fanout_scopes` still does not admit this scope. Constant Learning pod logs are not held: they join scope `overflow-apps`.
- Dedicated OpenObserve ingest user: later hardening. Alloy keeps the OpenObserve root credential (Secret `openobserve-root`) for now (owner decision of 2026-12-17).
- Probe `cutover-probe-platform` sent two notifications in its 10-minute window (the second 30 s before the window ended). The silence setting of 10 minutes is applied with a small offset by OpenObserve v1.1.2; the probe for `overflow-apps` used a 15-minute silence and sent one. Accepted by the owner on 2026-12-17 (one authoritative route, so the intent of S5 holds).
- Step H1 (heartbeat) skipped by the owner on 2026-12-17; T7 evidence stands.
- `constant-learning` pod logs: 0 records reached OpenObserve in the 300 s window because the pod writes rarely (last line 2026-12-17T14:00Z). The path is wired and the tailer runs (Alloy log 2026-12-17T16:26:36Z); the first new `constant-learning` log line must be seen in OpenObserve to complete the check.
- Capacity: Alloy ingest rates and the size of the OpenObserve directory were not measured.
- Nginx-ingress metrics: the controller exports no request metrics; enabling them in the ingress-nginx chart is separate work.
- Revert-plan check for a scope pull request was not run (rollback drill dropped).
