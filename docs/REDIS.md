# Redis

One shared Redis instance in `infra-production`. Apps isolate their data with **key prefixes**, not DB numbers.

- Chart, storage and resource settings: `terraform/redis.tf` (`redis_storage_size`, `redis_storage_class`, `redis_password`).
- Redis Insight UI: `https://redisinsight.<base_domain>` (`redis_insight_enabled`).

## Connection

| | |
|---|---|
| Host | `redis.infra-production.svc.cluster.local` |
| Port | `6379` |
| DB | `0` (always; use key prefixes) |
| Auth | `redis_password` in `terraform.secret.tfvars` |

---

## Key Naming Convention

```
<environment>:<app>:<purpose>:<optional-id>
```

| Good | Bad |
|------|-----|
| `staging:overflow:session:abc123` | `session:abc123` |
| `production:overflow:cache:user:42` | `user_cache_42` |
| `staging:overflow:lock:job:export` | `lock:export` |

**Rules:**
- Always start with `$REDIS_KEY_PREFIX` — never hardcode `staging:` in code
- Use `:` as separator
- Keep IDs at the end so prefix scans work
- Never use `KEYS *` — always use `SCAN`

---

## App Environment Variables

| Variable | Example | Source |
|----------|---------|--------|
| `REDIS_HOST` | `redis.infra-production.svc.cluster.local` | ConfigMap |
| `REDIS_PORT` | `6379` | ConfigMap |
| `REDIS_PASSWORD` | `<secret>` | Kubernetes Secret |
| `REDIS_KEY_PREFIX` | `staging:myapp:` | ConfigMap |

---

## TTL Reference

| Use case | TTL | Strategy |
|----------|-----|---------|
| Session | 1–24 h | Sliding (reset on access) |
| Response cache | 5–60 min | Fixed |
| Distributed lock | 10–60 s | Fixed |
| Rate limit | Match window | Fixed |
| OTP / verification | 5–15 min | Fixed |
| Idempotency key | 24 h | Fixed |

> Always set a TTL. Never store keys without expiry.

---

## Client Setup

Every client reads `REDIS_HOST`, `REDIS_PORT`, `REDIS_PASSWORD` and `REDIS_KEY_PREFIX`, passes the first three to its connection options, and prepends the prefix to every key (most client libraries have a key-prefix option for this). Application-level examples belong in the application repositories.

---

## Clearing Staging Data

Never `FLUSHALL` / `FLUSHDB`; that wipes every app. Delete one app's keys:

```bash
kubectl port-forward -n infra-production svc/redis 6379:6379
redis-cli --scan --pattern "staging:myapp:*" | xargs --no-run-if-empty redis-cli DEL
```

Pass the Redis password with `-a` or `REDISCLI_AUTH`, taken from your local secret store.

## Observability

- Metrics: `redis-exporter` sidecar on port `9121` (service `redis-metrics`), scraped by Alloy every minute. See [OBSERVABILITY.md](OBSERVABILITY.md).
- Dashboards: Grafana Cloud is no longer used; query the `redis_*` metric streams in OpenObserve and filter on `job=redis`.

Useful PromQL:
```promql
# Hit rate %
rate(redis_keyspace_hits_total[5m]) / (rate(redis_keyspace_hits_total[5m]) + rate(redis_keyspace_misses_total[5m])) * 100

# Evictions (should be 0)
rate(redis_evicted_keys_total[5m])
```

## Troubleshooting

| Symptom | Fix |
|---------|-----|
| `WRONGPASS` | `redis_password` must match the pod secret; re-apply Terraform if they differ |
| `Connection refused` | `kubectl get pods -n infra-production -l app.kubernetes.io/name=redis` |
| Keys from another app visible | Build all keys from `REDIS_KEY_PREFIX` |
| High memory or evictions | Find keys without TTL: `redis-cli --scan \| xargs -L1 redis-cli TTL` (`-1` means no expiry) |
| `KEYS` slow | Replace with `SCAN` |
| PVC pending | `kubectl get storageclass`; the default is `local-path` |
