# GitHub Secrets

Used by `.github/workflows/deploy.yml`. Secrets are managed in Infisical and synced to GitHub Actions.

Settings: **Repository → Settings → Secrets and variables → Actions**.

Self-hosted runner tag: `helios`. It needs Terraform (see `terraform/provider.tf`), `kubectl` and Helm.

Each secret maps to a `TF_VAR_*` env var in the workflow, or to a file restored by the workflow. Variable meanings are in `terraform/variables.tf`.

| Secret | Used for |
|--------|----------|
| `ARM_CLIENT_ID`, `ARM_CLIENT_SECRET`, `ARM_TENANT_ID`, `ARM_SUBSCRIPTION_ID` | Azure state backend. The service principal `sp-helios-terraform-ci` client secret expires **2027-02-23**. Rotate it in Azure AD and update this secret before then. |
| `KUBECONFIG` | Base64 kubeconfig for the cluster. Encode with `base64 -w 0 ~/.kube/config`. |
| `CLOUDFLARE_TUNNEL_TOKEN` | Tunnel token (Zero Trust → Networks → Tunnels → your tunnel). |
| `CLOUDFLARE_ORIGIN_CRT`, `CLOUDFLARE_ORIGIN_KEY` | Base64 origin certificate and key, written to `terraform/certs/`. Encode with `base64 -w 0 terraform/certs/origin.crt`. |
| `BASE_DOMAIN`, `INTERNAL_DOMAIN`, `KEYCLOAK_SUBDOMAIN` | Domain variables. |
| `PG_PASSWORD`, `RABBIT_PASSWORD`, `REDIS_PASSWORD` | Shared service credentials. |
| `KEYCLOAK_ADMIN_PASSWORD`, `KEYCLOAK_POSTGRES_PASSWORD` | Keycloak admin and embedded database. |
| `GRAFANA_CLOUD_API_TOKEN`, `GRAFANA_CLOUD_PROMETHEUS_URL`, `GRAFANA_CLOUD_PROMETHEUS_USER`, `GRAFANA_CLOUD_LOKI_URL`, `GRAFANA_CLOUD_LOKI_USER`, `GRAFANA_CLOUD_TEMPO_URL`, `GRAFANA_CLOUD_TEMPO_USER` | Alloy remote write, Loki and Tempo. |
| `HEADLAMP_OIDC_CLIENT_SECRET` | Keycloak client secret for Headlamp (Keycloak → client `headlamp` → Credentials). |
| `OPENOBSERVE_ROOT_USER_EMAIL`, `OPENOBSERVE_ROOT_USER_PASSWORD` | OpenObserve root user. The password has 16 to 128 characters with upper case, lower case, a digit and a special character. |
| `OPENOBSERVE_HEARTBEAT_URL` | External heartbeat check URL (TLS only), read only when `openobserve_heartbeat_enabled` is true. |

The Headlamp fallback token command is in [README.md](../README.md#operations).
