# Infrastructure Helios

Terraform-managed shared services for the `helios` home-lab K3s cluster (single node).

Traffic: Internet → Cloudflare (DNS, WAF, TLS) → cloudflared (outbound tunnel, in cluster) → NGINX Ingress → services. No router port forwarding is needed.

Each shared service runs as a single instance. Applications create their own databases, vhosts, Redis key prefixes for `staging` / `production` isolation (naming rules: [docs/QUICK_REFERENCE.md](docs/QUICK_REFERENCE.md)).

## Components

| Component | Namespace | Notes |
|-----------|-----------|-------|
| PostgreSQL | `infra-production` | Bitnami chart |
| RabbitMQ | `infra-production` | CloudPirates chart |
| Redis + Redis Insight | `infra-production` | CloudPirates chart, see [docs/REDIS.md](docs/REDIS.md) |
| Keycloak (embedded Postgres) | `infra-production` | CloudPirates chart |
| Ollama | `infra-production` | Local LLM inference (CPU) |
| NGINX Ingress | `ingress` | Cluster-wide HTTP routing |
| cloudflared | `ingress` | Cloudflare Tunnel connector |
| Grafana Alloy, kube-state-metrics, node-exporter | `monitoring` | Ships to OpenObserve, see [docs/OBSERVABILITY.md](docs/OBSERVABILITY.md) |
| Headlamp | `monitoring` | Kubernetes dashboard with Keycloak OIDC |

Chart and image versions are pinned in `terraform/*.tf` and are intentionally not listed here.

## Setup

### 1. Prerequisites

- Terraform `>= 1.10` (see `terraform/provider.tf`)
- `kubectl` access to the K3s cluster
- Azure credentials for the state backend (`ARM_*`), see [docs/AZURE_TFSTATE_BACKEND.md](docs/AZURE_TFSTATE_BACKEND.md)
- Cloudflare zone and tunnel token, see [docs/CLOUDFLARE_TUNNEL.md](docs/CLOUDFLARE_TUNNEL.md)

### 2. Configure

```bash
cd terraform
cp terraform.tfvars.example terraform.tfvars      # non-secret config (gitignored)
touch terraform.secret.tfvars && chmod 600 terraform.secret.tfvars   # secrets (gitignored)
```

All variables and their defaults are in `terraform/variables.tf`. Passwords and API keys go in `terraform.secret.tfvars`. CI equivalents are listed in [docs/GITHUB_SECRETS.md](docs/GITHUB_SECRETS.md).

### 3. Deploy

```bash
cd terraform
terraform init
terraform plan  -var-file="terraform.secret.tfvars"
terraform apply -var-file="terraform.secret.tfvars"
```

CI (`.github/workflows/deploy.yml`): push to `main` runs plan; then apply runs without approval. `destroy` is manual and waits for approval in the `production-destroy` GitHub Environment. Pull requests get no plan: run it locally. Secrets live in those two environments, see [docs/DEPLOY_BOUNDARY.md](docs/DEPLOY_BOUNDARY.md).

### 4. Verify

```bash
kubectl get pods -A
kubectl -n ingress get pods -l app=cloudflared
```

Public hostnames are built from `base_domain` (`keycloak_subdomain`, `rabbit`, `redisinsight`, `k8s`). Exact list: `terraform/ingress.tf`, `terraform/headlamp.tf`.

### Secrets from Infisical into the cluster

`terraform/infisical.tf` installs the Infisical operator. It keeps Kubernetes Secrets in the `olympus` namespace equal to Infisical; `terraform/charts/infisical-sync` says which secret goes where. A change in Infisical reaches the cluster within a minute. Pods read it when they restart.

One-time setup:

1. In Infisical, create a machine identity with Universal Auth and give it the Viewer role on the project `olympus` only.
2. In the project `infra-production`, environment `prod`, path `/`, add its client ID and client secret as `INFISICAL_OPERATOR_CLIENT_ID` and `INFISICAL_OPERATOR_CLIENT_SECRET`. They reach GitHub with the other deploy secrets.
3. Apply: merge to `main`, or, when the values were added after the merge, re-run all jobs of the last deploy run on `main`. Without the two values nothing of the operator is created.

## Upgrading

Pending steps before and after the next apply. Remove items once they are done. Chart and image pins in `terraform/*.tf` can be ahead of what the cluster runs until the next apply (for example, the cloudflared image on the cluster lags the `cloudflared_image_tag` default in `variables.tf`).

1. **Take a state backup before the next apply**: `terraform state pull > state-backup-$(date +%F).json`. Review the plan: it must show no destroy/replace of namespaces, secrets, PVCs, or workloads.
2. **Expected restarts on that apply** (pins and chart bumps already in `terraform/*.tf`):
   - `keycloak-postgres-0`: image `postgres:18.0` to `18.7` (same major, in-place minor). Dump first: `kubectl -n infra-production exec keycloak-postgres-0 -- pg_dumpall -U postgres > keycloak-$(date +%F).sql` (if it prompts, use the `keycloak_postgres_*` secret from `terraform.secret.tfvars`), stored outside the cluster. Keycloak is unavailable while it restarts.
   - `postgres-0`: the pod spec changes (images pinned by digest, same content as running), so the StatefulSet restarts it once. Brief outage for all apps.
   - `rabbitmq-0`: chart 0.21.2 to 0.21.31 (RabbitMQ 4.2.5 to 4.3.6, in-place; all feature flags are enabled). Brief broker outage. The chart also adds a `rabbitmq` ServiceAccount. Rolling back to 4.2.x after 4.3 has started is not supported, so export definitions and snapshot the PVC first.
3. **Remaining stepwise upgrades:**
   - **RabbitMQ 4.4**: chart 0.21.32+. Do it as its own change after 4.3 has run for a while. Enable all feature flags and read the 4.4 release notes first.
   - **k3s 1.34 to 1.37**: one minor at a time (1.35, 1.36, 1.37). Single node, so each step restarts the control plane and workloads. Check the `scripts/configure-k3s-oidc.sh` settings survive each step.
   - **Helm CLI 4**: local `helm` is already 4.x; keep any script that shells out to `helm` on 4 too. The Terraform helm provider embeds its own Helm library and is not affected.
4. **`kubernetes_*` to `_v1` migration** (19 resources still use the deprecated unversioned types, `terraform validate` warns). A `moved {}` block does not work here: the provider does not support moving state across resource types ("Move Resource State Not Supported"). Do it per resource with `terraform state mv kubernetes_X.name kubernetes_X_v1.name` against a backed-up state, rename in `.tf`, and confirm `terraform plan` shows no changes.
5. **PostgreSQL image bumps are manual.** Bitnami's free repos publish only `latest`, so `terraform/postgres.tf` pins the digests of what runs (PostgreSQL 18.3). To upgrade, pull the new `latest`, confirm `psql --version` is still 18.x, and update both digests together. A new major needs a dump/restore.

## Removing Typesense

The shared Typesense was removed from Terraform (no consumers left). The next `terraform apply` will **destroy**:

- the `typesense` StatefulSet and its service,
- the Typesense data (indexes; derived data and rebuildable, but deleting it is irreversible),
- the Typesense dashboard deployment and the two ingresses (`typesense-dashboard`, `typesense-api`).

Operator steps:

1. Run `terraform plan` locally before merging; it should show only Typesense resources being destroyed.
2. A PVC created from a StatefulSet `volumeClaimTemplate` is not owned by Terraform and may survive the destroy. After apply, check `kubectl get pvc -n infra-production` and delete a leftover `typesense-*` claim manually if you no longer need the data.
3. Delete the `TYPESENSE_API_KEY` GitHub secret (and the Infisical entry) after the apply succeeds.
4. Remove the `typesense` and `typesense-api` hostnames from the Cloudflare tunnel public hostnames / DNS if they are configured in the dashboard (not managed by this repo).

## Consuming From Other Projects

Read outputs through `terraform_remote_state` (backend: the same Azure container). Output names are in `terraform/outputs.tf`. A complete example is in [examples/project-integration/](examples/project-integration/).

## Operations

```bash
# Port-forward shared services
kubectl port-forward -n infra-production svc/postgres 5432:5432
kubectl port-forward -n infra-production svc/rabbitmq 15672:15672
kubectl port-forward -n infra-production svc/redis 6379:6379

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
