# Infrastructure Helios

Terraform-managed shared services for the `helios` home-lab K3s cluster (single node).

Traffic: Internet → Cloudflare (DNS, WAF, TLS) → cloudflared (outbound tunnel, in cluster) → NGINX Ingress → services. No router port forwarding is needed.

Each shared service runs as a single instance. Applications create their own databases, vhosts, Redis key prefixes and Typesense collections for `staging` / `production` isolation (naming rules: [docs/QUICK_REFERENCE.md](docs/QUICK_REFERENCE.md)).

## Components

| Component | Namespace | Notes |
|-----------|-----------|-------|
| PostgreSQL | `infra-production` | Bitnami chart |
| RabbitMQ | `infra-production` | CloudPirates chart |
| Redis + Redis Insight | `infra-production` | CloudPirates chart, see [docs/REDIS.md](docs/REDIS.md) |
| Typesense + dashboard | `infra-production` | StatefulSet |
| Keycloak (embedded Postgres) | `infra-production` | CloudPirates chart |
| Ollama | `infra-production` | Local LLM inference (CPU) |
| NGINX Ingress | `ingress` | Cluster-wide HTTP routing |
| cloudflared | `ingress` | Cloudflare Tunnel connector |
| Grafana Alloy, kube-state-metrics, node-exporter | `monitoring` | Ships to Grafana Cloud, see [docs/OBSERVABILITY.md](docs/OBSERVABILITY.md) |
| Headlamp | `monitoring` | Kubernetes dashboard with Keycloak OIDC |

Chart and image versions are pinned in `terraform/*.tf` and are intentionally not listed here.

## Setup

### 1. Prerequisites

- Terraform `>= 1.10` (see `terraform/provider.tf`)
- `kubectl` access to the K3s cluster
- Azure credentials for the state backend (`ARM_*`), see [docs/AZURE_TFSTATE_BACKEND.md](docs/AZURE_TFSTATE_BACKEND.md)
- Cloudflare zone and tunnel token, see [docs/CLOUDFLARE_TUNNEL.md](docs/CLOUDFLARE_TUNNEL.md)
- Grafana Cloud stack (free tier is enough)

### 2. Configure

```bash
cd terraform
cp terraform.tfvars.example terraform.tfvars      # non-secret config (gitignored)
touch terraform.secret.tfvars && chmod 600 terraform.secret.tfvars   # secrets (gitignored)
```

All variables and their defaults are in `terraform/variables.tf`. Passwords, API keys and Grafana Cloud settings go in `terraform.secret.tfvars`. CI equivalents are listed in [docs/GITHUB_SECRETS.md](docs/GITHUB_SECRETS.md).

### 3. Deploy

```bash
cd terraform
terraform init
terraform plan  -var-file="terraform.secret.tfvars"
terraform apply -var-file="terraform.secret.tfvars"
```

CI (`.github/workflows/deploy.yml`): push to `main` runs plan; apply waits for approval in the `production` GitHub Environment. Pull requests run plan only.

### 4. Verify

```bash
kubectl get pods -A
kubectl -n ingress get pods -l app=cloudflared
```

Public hostnames are built from `base_domain` (`keycloak_subdomain`, `rabbit`, `typesense`, `typesense-api`, `redisinsight`, `k8s`). Exact list: `terraform/ingress.tf`, `terraform/headlamp.tf`.

## Upgrading

Pending steps before the next apply. Remove this section once they are done. Chart and image pins in `terraform/*.tf` can be ahead of what the cluster runs until the next apply (for example, the cloudflared image on the cluster lags the `cloudflared_image_tag` default in `variables.tf`).

1. **Provider 2.x → 3.x (kubernetes, helm).** Back up the state first: `terraform state pull > state-backup-$(date +%F).json`, and note the current blob version in the Azure portal. Then do a plan-only dry run on a copy of the state (scratch copy of `terraform/` with the backend switched to `local`, seeded with the pulled state). Do not dry-run against the live backend. Review the plan for unexpected replacements of Helm releases, PVCs and namespaces before the first real apply. Run `terraform init` against the real backend (not `-backend=false`) so the lock file is honored.
2. **Keycloak chart bump.** Dump the embedded database before applying:
   ```bash
   kubectl -n infra-production exec keycloak-postgres-0 -- pg_dumpall -U postgres > keycloak-$(date +%F).sql
   ```
   If the command prompts for a password, use `keycloak_postgres_password`. Store the dump outside the cluster.
3. **RabbitMQ is held on the 4.2.x line.** Moving to 4.3+ requires a stepwise feature-flag upgrade of the persisted data. Do not bump the chart version without that procedure. The reason is in `terraform/rabbitmq.tf`.
4. **Bitnami PostgreSQL uses floating `latest` images.** Results are not reproducible. Pin the image or switch to a pinned chart before the next PostgreSQL change.
5. **Unversioned `kubernetes_*` resources** (namespace, secret, service, deployment, stateful set, PVC, service account, cluster role/binding) should move to their `_v1` equivalents with `moved` blocks. Do this in a separate change so the migration plan is easy to review.

## Consuming From Other Projects

Read outputs through `terraform_remote_state` (backend: the same Azure container). Output names are in `terraform/outputs.tf`. A complete example is in [examples/project-integration/](examples/project-integration/).

## Operations

```bash
# Port-forward shared services
kubectl port-forward -n infra-production svc/postgres 5432:5432
kubectl port-forward -n infra-production svc/rabbitmq 15672:15672
kubectl port-forward -n infra-production svc/redis 6379:6379
kubectl port-forward -n infra-production svc/typesense 8108:8108

# Create a database for an app (naming: {env}_{app})
kubectl exec -n infra-production postgres-0 -- psql -U postgres -c "CREATE DATABASE staging_myapp;"

# Headlamp login token (fallback when OIDC is unavailable)
kubectl get secret headlamp-token -n monitoring -o jsonpath='{.data.token}' | base64 -d
```

Keycloak admin user: `keycloak_admin_user` (default `admin`); password from `keycloak_admin_password`.

Ad-hoc operational commands (Redis key cleanup, tunnel health, Terraform state recovery) are in `.ai/skills.md`.

## Troubleshooting

| Issue | Check |
|-------|-------|
| Pods pending or PostgreSQL not starting | `kubectl get pvc -n infra-production`; storage class `local-path` must exist |
| TLS errors at the edge | `cloudflare-origin` secret exists in `infra-production` and `monitoring` |
| Tunnel not connected | [docs/CLOUDFLARE_TUNNEL.md](docs/CLOUDFLARE_TUNNEL.md) troubleshooting table |
| Keycloak redirect or hostname errors | `keycloak_subdomain` and `base_domain` in `terraform.tfvars` |
| Namespace stuck in Terminating | `scripts/clean-stuck-namespace.sh <namespace>` |
| Typesense health check failing | `typesense_api_key` matches the one apps use |

## Layout

- `terraform/`: all infrastructure. One file per service, `values/` for generated and static Helm values, `outputs.tf` for consumers.
- `scripts/`: `clean-stuck-namespace.sh` (always targets kubectl context `helios`, override with `KUBE_CONTEXT`), `configure-k3s-oidc.sh` (k3s API server OIDC for Keycloak).
- `examples/`: consumer example.
- `docs/`: runbooks.

## Documentation

| Document | Read when |
|----------|-----------|
| [docs/QUICK_REFERENCE.md](docs/QUICK_REFERENCE.md) | You need connection strings or naming rules |
| [docs/AZURE_TFSTATE_BACKEND.md](docs/AZURE_TFSTATE_BACKEND.md) | Working on state, `ARM_*` auth, or state recovery |
| [docs/GITHUB_SECRETS.md](docs/GITHUB_SECRETS.md) | Setting up or rotating CI secrets |
| [docs/CLOUDFLARE_TUNNEL.md](docs/CLOUDFLARE_TUNNEL.md) | Tunnel setup, cloudflared upgrades, edge troubleshooting |
| [docs/REDIS.md](docs/REDIS.md) | Integrating an app with Redis |
| [docs/OBSERVABILITY.md](docs/OBSERVABILITY.md) | Instrumenting a service or changing Alloy |
| [docs/HEADLAMP.md](docs/HEADLAMP.md) | Headlamp login, k3s OIDC, verification and rollback |

Agent guidance: [CLAUDE.md](CLAUDE.md).

## License

MIT
