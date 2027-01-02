# infrastructure-helios

Terraform-managed shared services for the **helios** K3s cluster (single node, `10.12.15.60`). Human-facing overview: [README.md](README.md).

## Cluster

| | |
|---|---|
| Cluster | helios (K3s), kubectl context `helios` |
| Domain | `devoverflow.org` (`base_domain`) |
| State | Azure Blob: `stheliosinfrastate/tfstate/infrastructure-helios.tfstate` |

Namespaces: `infra-production` (shared services), `apps-staging`, `apps-production`, `ingress` (NGINX, cloudflared), `monitoring` (Alloy, Headlamp, kube-state-metrics, node-exporter). Namespaces are defined in `terraform/namespaces.tf`.

## Key Files

| File | Purpose |
|------|---------|
| `terraform/provider.tf` | Azure backend, provider versions |
| `terraform/variables.tf` | All variables and defaults |
| `terraform/outputs.tf` | Outputs consumed by other projects |
| `terraform/<service>.tf` | One file per service (`postgres.tf`, `redis.tf`, `keycloak.tf`, ...) |
| `terraform/values/alloy-values.yaml` | Alloy River config (observability pipeline) |
| `terraform/terraform.tfvars`, `terraform.secret.tfvars` | Local config and secrets (gitignored) |
| `scripts/clean-stuck-namespace.sh` | Remove finalizers from a Terminating namespace |
| `scripts/configure-k3s-oidc.sh` | k3s API server OIDC for Keycloak |

## Conventions

- Change flow: `terraform plan` locally (pull requests get none); CI applies on `main` without approval, so a merge is a production change. See README "Deploy".
- Before changing a workflow that uses a secret or the self-hosted runner, read [docs/DEPLOY_BOUNDARY.md](docs/DEPLOY_BOUNDARY.md).
- `.github/workflows/olympus-release.yml` releases new Olympus images from Olympus `main`; Olympus dispatches it after it published them. It commits the digests to `main` and refuses any plan that changes more than those images. A release with database migrations waits (the run fails to say so); after the migrate Job, start the workflow with `migrated_revision`. A failed release is tried again by the next Olympus merge or a manual start. Set the repository variable `OLYMPUS_AUTO_RELEASE=off` to pause it, for example before reverting a release.
- Helm releases use provider v3 syntax: `set = [{ name = ..., value = ... }]` and `set_sensitive = [...]`. Do not use the v2 block syntax.
- Passwords and tokens: `terraform.secret.tfvars` locally, GitHub Secrets in CI ([docs/GITHUB_SECRETS.md](docs/GITHUB_SECRETS.md)). Never commit them.
- Resource and key naming (DBs, vhosts, Redis prefixes): [docs/QUICK_REFERENCE.md](docs/QUICK_REFERENCE.md).
- Adding a service: copy the pattern from `postgres.tf` or `redis.tf`, add variables and outputs, scrape target in `values/alloy-values.yaml` if it exposes metrics, ingress in `ingress.tf` if it needs a public host.
- Alloy config changes: edit `values/alloy-values.yaml` (`alloy.configMap.content`), then apply. Helm rolls the ConfigMap.

## Gotchas

- `ollama_image_tag` must stay at or above the Ollama version required by `ollama_models`. The reason is in the comment in `variables.tf`.
- RabbitMQ is on the 4.3.x chart line (step to 4.4 separately) and the Bitnami PostgreSQL images are pinned by digest. Both procedures are under README "Upgrading".
- `internal_domain` is only an output. Hostnames are built from `base_domain`, not `*.helios`.

## Docs

Index with "read when" hints: [README.md](README.md#documentation). Upgrade steps pending: [README.md](README.md#upgrading).
