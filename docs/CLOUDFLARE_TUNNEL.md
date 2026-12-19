# Cloudflare Tunnel

How the Helios cluster is published through Cloudflare: what Cloudflare does, what this repo configures, what is configured only in the Cloudflare dashboard, and what is still unverified.

Facts marked **[CF]** come from the Cloudflare documentation or the cloudflared release pages, checked on 2026-12-19 (sources at the end). Facts marked **[live]** come from read-only checks recorded in the Olympus repo (`docs/foundation/topology-reconciliation.md`, 2026-12-15). Everything else describes this repo.

## Summary

- **[CF]** `cloudflared` is a daemon that makes outbound-only connections from your network to Cloudflare. No inbound port or public IP is needed. Traffic reaches your origin only through those connections.
- **[CF]** A *tunnel* is a persistent object with a UUID. Its *connectors* (cloudflared processes, also called replicas) each open four connections to at least two Cloudflare data centers.
- **[CF]** A *published application* maps a public hostname to a local *Service URL*. For each hostname, Cloudflare proxies requests through the tunnel and applies CDN, WAF and DDoS protection.
- **[live]** The tunnel is named `helios-k3s`. It is remotely managed, so its public-hostname routes live in the dashboard, not in this repo.

## Traffic path

```
Browser
  → Cloudflare edge (TLS terminated with the Cloudflare edge certificate; WAF, CDN)
  → proxied DNS record: CNAME <host> → <TUNNEL_UUID>.cfargotunnel.com   [CF]
  → Tunnel connection (outbound from the cluster, port 7844)              [CF]
  → cloudflared pods (namespace ingress, 2 replicas)
  → Service URL https://ingress-nginx-controller.ingress.svc.cluster.local:443
  → ingress-nginx-controller → Kubernetes services
```

Cloudflare → cloudflared is always encrypted, independently of the zone SSL/TLS mode [CF]. The leg from cloudflared to ingress-nginx is TLS with the Cloudflare Origin CA certificate (see below).

## What lives where

| Piece | Where | Notes |
|-------|-------|-------|
| cloudflared Deployment, token Secret, config ConfigMap | `terraform/cloudflared.tf` (namespace `ingress`) | `cloudflared_enabled`, default `true` |
| Tunnel token | `terraform/terraform.secret.tfvars` as `cloudflare_tunnel_token`; CI secret `CLOUDFLARE_TUNNEL_TOKEN` | Sensitive. See [GITHUB_SECRETS.md](GITHUB_SECRETS.md) |
| cloudflared image tag | `cloudflared_image_tag` in `terraform/variables.tf` | Current default: `2026.12.0` |
| Origin certificate (apex and `*.<base_domain>`) | `terraform/certs/origin.{crt,key}`, gitignored; written from CI secrets `CLOUDFLARE_ORIGIN_CRT` and `CLOUDFLARE_ORIGIN_KEY` | Read by `kubernetes_secret_v1.cloudflare_origin` in `terraform/ingress.tf` and by `headlamp.tf` / `openobserve_ingress.tf` for `monitoring` |
| NGINX forwarded-header settings | `terraform/ingress.tf` (`use-forwarded-headers`, `forwarded-for-header = CF-Connecting-IP`) | Needed so NGINX does not redirect requests that arrive over the tunnel |
| Public hostname routes, Service URL, origin settings | **Cloudflare dashboard** (Networking > Tunnels > your tunnel > Routes) | Not in Terraform. These override the ConfigMap, see below |
| Access applications and policies | **Cloudflare dashboard** (Zero Trust > Access controls > Applications) | Not in Terraform |
| Metrics scrape of cloudflared | `terraform/values/alloy-values.yaml` (job `cloudflared`, `ingress`, `app=cloudflared`, port 2000) | See [OBSERVABILITY.md](OBSERVABILITY.md) |

### The ConfigMap is not the effective route

`cloudflared.tf` writes a local `config.yaml` with `*.<base_domain>` → `http://ingress-nginx-controller...:80`. **[CF]** For a remotely managed tunnel, routes configured in the dashboard take precedence over local ingress rules, so this ConfigMap does not decide where traffic goes. The effective route is the dashboard route in the [live] section below. Keep the ConfigMap only as a fallback description; do not treat it as the source of truth.

## Live configuration

**[live]** Read on 2026-12-15, tunnel configuration version 14:

- Routes for `*.devoverflow.org`, `devoverflow.org` and a dedicated rule for `constant-learning.devoverflow.org` all point to `https://ingress-nginx-controller.ingress.svc.cluster.local:443`.
- Origin Server Name: `devoverflow.org`.
- Disable TLS certificate verification: off (`noTLSVerify` absent).
- CA Pool: empty (see the open item on Origin CA trust below).
- Final catch-all rule: `http_status:404`.
- DNS: the apex, `www`, `staging` and other hosts are proxied records of type Tunnel targeting `helios-k3s`. `observe.devoverflow.org` is a proxied CNAME to the tunnel with no separate route row. It is protected by Access (see below).
- Zone `devoverflow.org` is on the Cloudflare **Free** plan [live].

The tunnel and its routes are managed by the Cloudflare account owner. Changes to them are not reviewed by Terraform.

## Setup

1. **Create the tunnel.** Cloudflare dashboard → **Networking > Tunnels > Create a tunnel**. Name it, pick the Docker environment, and copy the token (the value after `--token`) [CF].
2. **Add the published application route.** Open the tunnel → **Routes → Add route → Published application** [CF]:

   | Field | Value |
   |-------|-------|
   | Hostname | Subdomain `*` and domain `devoverflow.org` (or one row per host) |
   | Service URL | `https://ingress-nginx-controller.ingress.svc.cluster.local:443` |
   | Additional application settings → TLS → Origin Server Name | `devoverflow.org` |
   | Disable TLS certificate verification | **Off** |
   | CA Pool | Empty for now, see the open item below |

   Cloudflare's rule: set Origin Server Name to the hostname that the origin certificate covers. Keep verification on [CF].
3. **Deploy.** Put the token in `terraform/terraform.secret.tfvars` as `cloudflare_tunnel_token` (CI: `CLOUDFLARE_TUNNEL_TOKEN`), then apply.
4. **Create the DNS records.** Adding a published application route creates the proxied CNAME to `<TUNNEL_UUID>.cfargotunnel.com` automatically [CF]. Do not create an A or AAAA record for the same hostname.
5. **Verify.** The tunnel must show **Healthy** in the dashboard. Then:
   ```bash
   kubectl --context helios -n ingress get pods -l app=cloudflared
   kubectl --context helios -n ingress logs -l app=cloudflared --tail=40     # look for "Registered tunnel connection"
   kubectl --context helios -n ingress port-forward deploy/cloudflared 2000:2000
   curl -s localhost:2000/ready                                              # 200 when the tunnel is connected
   ```
6. **Remove router port forwarding** for 80 and 443 once the tunnel is Healthy and the hosts load.

### Verify the public path

A Healthy tunnel only proves that cloudflared is connected. It does not test the route or the origin [CF]. Check the whole path:

```bash
dig CNAME app.devoverflow.org +short        # expect <UUID>.cfargotunnel.com (proxied answers may hide it; check the dashboard)
curl -sS -D - -o /dev/null https://app.devoverflow.org/
curl -sS -D - -o /dev/null -L --max-redirs 5 https://app.devoverflow.org/   # no redirect loop
```

## Concepts you need when changing things

| Topic | What Cloudflare documents [CF] |
|-------|------------------------------|
| Connectors and HA | 4 connections per replica, at least 2 data centers. Up to 25 replicas (100 connections) per tunnel. Replicas are for availability, not load balancing. Cloudflare recommends not autoscaling cloudflared. |
| Health | **Healthy**: connected, four connections. **Degraded**: at least one connection failed. **Down**: connector stopped. **Inactive**: never connected. Status only reflects cloudflared ↔ Cloudflare. |
| Tunnel down | The DNS record stays. Visitors get error **1016**. |
| Outbound ports | cloudflared connects to Cloudflare on **TCP/UDP 7844** (region1/region2 `*.v2.argotunnel.com`). Egress only. |
| Encryption | TLS 1.3 with X25519MLKEM768 by default. Optional `--pq` (ML-DSA-44 certificate authentication) is in beta from cloudflared **2026.12.2**. Not enabled here. |
| Origin parameters | `originServerName` (hostname expected in the origin certificate), `caPool`, `noTLSVerify` (avoid; temporary only), `connectTimeout`, `tlsTimeout`, `http2Origin`, `matchSNItoHost`. |
| Service URL | Protocol, host and port cloudflared uses to reach the origin. It is independent of the zone SSL/TLS mode. Zone "Full (strict)" does not fix a wrong Service URL. |
| Origin CA certificates | Free on all plans. Trusted only by Cloudflare, not by browsers. Compatible with Full (strict). Cloudflare sends **no expiry notifications**. Only apex and one-level wildcards are covered by the Origin CA setup used here. |
| Universal SSL | Covers first-level wildcards only (`*.devoverflow.org`, not `*.x.devoverflow.org`). |
| Access | Every Access application is deny-by-default; a user needs a matching Allow policy. "Instant authentication" skips the Access login page when only one IdP is enabled. |
| Quotas | Up to about 5,000–10,000 published applications per remotely managed tunnel; 1,000 tunnels per account by default. |
| Support window | cloudflared versions are supported for one year after release. |

## Cloudflare Origin CA certificate

- Our certificate covers the apex and `*.devoverflow.org`, and Terraform installs it as Secret `cloudflare-origin` in `infra-production` and `monitoring`. It is issued outside this repo. CI restores it from the secrets above; a local apply needs the files in `terraform/certs/`.
- **[CF]** Cloudflare sends no expiry notifications for Origin CA certificates. Track the expiry yourself.
- The old text recorded the expiry as 2041-02-15 (`notAfter=Feb 15 15:47:00 2041 GMT`) on the live `apps-production` Secret [live, Olympus record]. Re-check the live Secret when it is renewed.

## Access in front of internal UIs

Access is set up in the dashboard, not in Terraform. It protects these hosts through the same tunnel:

- `k8s.devoverflow.org` (Headlamp) and `observe.devoverflow.org` (OpenObserve): Zero Trust Access application with an Allow policy for the owner only; identity provider Keycloak (OIDC, realm `master`) [live, see [OPENOBSERVE_QUALIFICATION.md](OPENOBSERVE_QUALIFICATION.md)].
- Anonymous requests get `302` to `cloudflareaccess.com`.
- The Access application must exist before `observe` is exposed (see [OPENOBSERVE_QUALIFICATION.md](OPENOBSERVE_QUALIFICATION.md) and the rollback in [OBSERVABILITY.md](OBSERVABILITY.md)).

## Upgrading cloudflared

The image tag is `cloudflared_image_tag` in `terraform/variables.tf`. Do not override it with an older value in local tfvars or `TF_VAR_cloudflared_image_tag`.

- **Latest release (checked 2026-12-19):** `2026.12.2` [CF/GitHub]. The repo default is `2026.12.0`, so it is two releases behind. Bump the default in `variables.tf` in its own change, then apply.
- The Deployment runs two replicas with `max_surge = 1` and `max_unavailable = 0`. The readiness probe is `/ready`, so an old pod leaves only after its replacement connects.
- Long-lived connections on a replaced pod reconnect. Updates restart cloudflared and can interrupt active connections [CF].

```bash
kubectl --context helios -n ingress rollout status deployment/cloudflared --timeout=180s
kubectl --context helios -n ingress get pods -l app=cloudflared -o wide
for pod in $(kubectl --context helios -n ingress get pods -l app=cloudflared -o name); do
  kubectl --context helios -n ingress exec "$pod" -- cloudflared --version
done
```

Then confirm the tunnel is **Healthy** in the dashboard and that every connector runs the same version. Replicas that are not in this Deployment (for example, a laptop running cloudflared) must be upgraded too.

Token rotation: rotating the token stops new connections with the old token, but existing replicas stay connected. To cut them off after a leak, use **Also disconnect existing replicas** when rotating [CF].

## Troubleshooting

| Symptom | Cause | Fix |
|---------|-------|-----|
| Tunnel **Inactive** | Token wrong or never connected | Regenerate the token, update the secret variable, apply, `kubectl -n ingress rollout restart deployment/cloudflared` |
| Tunnel **Down** | All connectors stopped | `kubectl -n ingress get pods`, `describe` and `logs`; check the node and its egress to port 7844 |
| Tunnel **Degraded** | One connection or replica failed | Check pod events and logs; restore both replicas; check firewall to 7844 |
| `ERR_TUNNEL_CONNECTION_FAILED` or cloudflared cannot connect | No outbound 7844 from the node | Check DNS and firewall on the node |
| Error **1016** | Tunnel down, DNS record still present | Bring the tunnel back; the record is not removed automatically [CF] |
| `502 Bad Gateway` | Service URL unreachable | `kubectl -n ingress get svc ingress-nginx-controller`; check the Service URL in the route |
| `ERR_TOO_MANY_REDIRECTS` / `301` loop | Service URL is HTTP while the origin redirects to HTTPS, or forwarded headers not applied | Use the HTTPS Service URL (`https://…:443`); do not switch the zone to Flexible; re-apply Terraform to refresh NGINX config |
| TLS error from cloudflared to origin | `originServerName` mismatch or certificate trust | Set `originServerName`; do not set `noTLSVerify` except as a short temporary step |
| Wildcard host does not reach the origin | Name is more than one label below the base domain | Origin CA and Universal SSL cover one wildcard level; add an explicit route and certificate coverage |
| Healthy but the site fails | Healthy only means connected | Check the route's Service URL, the origin certificate and the zone SSL/TLS mode [CF] |

## Open items (not verified, or conflicting)

These were checked against the sources below. Each needs a decision or a live check before the docs call it settled.

1. **Origin CA and `caPool`. Resolved by log evidence (2026-12-19).** Verification stays on with an empty CA Pool. Both cloudflared replicas logged about 210 lines each over the last 30 days (`kubectl logs --since=720h`), and none matched `x509`, `unknown authority`, `certificate` or `tls handshake`. Requests to `observe.devoverflow.org` and `devoverflow.org` reached `ingress-nginx-controller:443` over the same connections. Cloudflare's docs tie `caPool` to private CAs and do not say whether the Origin CA root is in cloudflared's default pool, so this rests on the logs, not on the docs. The dashboard's "verification off" state is still read from the Olympus record, not checked directly.
2. **Version pin. Closed (2026-12-19).** Merged in PR #33 and applied. Both cloudflared pods run `cloudflare/cloudflared:2026.12.2`, rollout succeeded, and both logged `Registered tunnel connection` with `X25519MLKEM768`. The variable default is `2026.12.0`, the latest release is `2026.12.2`, and the running pods log "Your version 2026.12.0 is outdated". The bump changes the default of an existing variable in `terraform/variables.tf`, which is append-only (`tests/delivery/test_protected_files.py`). The change needs a reviewed exception to the append-only rule. The example tfvars comment still says `2026.12.0`; that file is guarded too, so it is left for the same review. The earlier "October 2026 certificate security update" rationale for `2026.10.3` is unverified and was removed.
3. **Free plan and wildcards. Closed.** The earlier paid-plan claim was not in the Cloudflare docs read, and the [live] record shows a wildcard route working on a Free-plan zone. The claim is removed.
4. **Dashboard navigation. Closed.** The dashboard path is **Networking > Tunnels**, as in the Cloudflare docs.
5. **ConfigMap vs dashboard. Closed (2026-12-19).** Merged in PR #33 and applied. The ConfigMap now routes the apex and `*.<base_domain>` to `https://…:443` with `originServerName = base_domain`, matching the dashboard route. Applying it rolled the pods. The local ConfigMap in `terraform/cloudflared.tf` uses HTTP on port 80. The dashboard route uses HTTPS on 443. Aligning the ConfigMap changes a file pinned by sha256 in `tests/delivery/protected_files.json`, so it needs a reviewed amendment. The ConfigMap is not the effective route while the tunnel is remotely managed. Applying the change rolls the cloudflared pods (the config checksum changes).

## Sources

Cloudflare documentation (checked 2026-12-19):

- Tunnel overview and get started: https://developers.cloudflare.com/tunnel/ and https://developers.cloudflare.com/tunnel/get-started/
- Routing, DNS records, published application limits: https://developers.cloudflare.com/tunnel/concepts/routing/
- Configuration (replicas, firewall, post-quantum, origin basics): https://developers.cloudflare.com/tunnel/configuration/
- Origin parameters: https://developers.cloudflare.com/tunnel/reference/origin-parameters/
- Run parameters: https://developers.cloudflare.com/tunnel/reference/run-parameters/
- Troubleshoot HTTPS origins: https://developers.cloudflare.com/tunnel/troubleshooting/https-origins/
- Observability (tunnel health statuses): https://developers.cloudflare.com/tunnel/observability/
- Kubernetes guide: https://developers.cloudflare.com/tunnel/guides/kubernetes/
- Update cloudflared: https://developers.cloudflare.com/tunnel/guides/update-cloudflared/
- Changelog: https://developers.cloudflare.com/tunnel/platform/changelog/
- Cloudflare Origin CA: https://developers.cloudflare.com/ssl/origin-configuration/origin-ca/
- Access, publish a self-hosted application: https://developers.cloudflare.com/cloudflare-one/access-controls/applications/http-apps/self-hosted-public-app/

cloudflared releases: https://github.com/cloudflare/cloudflared/releases (latest 2026.12.2 on 2026-12-19).
