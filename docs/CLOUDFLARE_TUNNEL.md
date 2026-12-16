# Cloudflare Tunnel

cloudflared makes an outbound-only connection to Cloudflare, so no inbound ports are opened on the router.

```
Browser → Cloudflare edge (TLS) → cloudflared pods (outbound) → ingress-nginx-controller → services
```

Terraform: `terraform/cloudflared.tf` (Deployment, Secret, ConfigMap in namespace `ingress`). Origin certificates for the ingresses are in `terraform/ingress.tf`.

## Setup

1. **Create the tunnel.** Zero Trust dashboard → **Networks → Tunnels → Create a tunnel** → type Cloudflared. Copy the token from the Docker tab (the value after `--token`).
2. **Add a public hostname.** Tunnel → **Public Hostname → Add**:

   | Field | Value |
   |-------|-------|
   | Subdomain | `*` |
   | Domain | your base domain |
   | Type | HTTPS |
   | URL | `ingress-nginx-controller.ingress.svc.cluster.local:443` |
   | Origin Server Name | `devoverflow.org` |

   Wildcard hostnames need a paid Cloudflare plan. On the free plan, add each subdomain as its own row.
3. **Deploy.** Put the token in `terraform/terraform.secret.tfvars` as `cloudflare_tunnel_token` (in CI: `CLOUDFLARE_TUNNEL_TOKEN`, see [GITHUB_SECRETS.md](GITHUB_SECRETS.md)), then apply.
4. **Verify.**
   ```bash
   kubectl -n ingress get pods -l app=cloudflared
   kubectl -n ingress logs -l app=cloudflared --tail=40     # look for "Registered tunnel connection"
   kubectl -n ingress port-forward deploy/cloudflared 2000:2000
   curl -s localhost:2000/ready                              # healthy when it returns 200
   ```
   The tunnel must show **Healthy** in the Zero Trust dashboard.
5. **Remove router port forwarding** for 80 and 443 once the tunnel is healthy.

## Upgrading cloudflared

The image tag is the `cloudflared_image_tag` variable (`terraform/variables.tf`). Check the current default there and do not override it with an older value in local tfvars or `TF_VAR_cloudflared_image_tag`.

The Deployment runs two replicas with `max_surge = 1` and `max_unavailable = 0`. Readiness uses `/ready`, so an old pod is removed only after its replacement connects.

After applying:
```bash
kubectl --context helios -n ingress rollout status deployment/cloudflared --timeout=180s
for pod in $(kubectl --context helios -n ingress get pods -l app=cloudflared -o name); do
  kubectl --context helios -n ingress exec "$pod" -- cloudflared --version
done
```

The tunnel is remotely managed. Public hostname routes in the dashboard override the local ConfigMap, so the ConfigMap in `cloudflared.tf` is not the final word on routing. Keep the dashboard origin settings aligned with the ConfigMap, and do not disable origin certificate verification to fix TLS errors.

## Updating cloudflared

The default image is pinned to `cloudflare/cloudflared:2026.10.3` for the October 2026 certificate security update. Remove or update any older `cloudflared_image_tag` override in local tfvars or `TF_VAR_cloudflared_image_tag` before applying Terraform.

Keep both replicas and the existing rolling update settings (`max_surge = 1`, `max_unavailable = 0`). Readiness checks use `/ready` so an old pod is removed only after its replacement connects. Long-lived connections on a replaced pod must reconnect.

After applying, verify the rollout and the version on every pod (select the helios context explicitly):

```bash
kubectl --context helios -n ingress rollout status deployment/cloudflared --timeout=180s
kubectl --context helios -n ingress get pods -l app=cloudflared -o wide
for pod in $(kubectl --context helios -n ingress get pods -l app=cloudflared -o name); do
  kubectl --context helios -n ingress exec "$pod" -- cloudflared --version
done
```

Confirm the tunnel is **HEALTHY** in Cloudflare and inspect all connectors for other hosts that also need upgrading. The tunnel is remotely managed: dashboard routes override the local ConfigMap. On 2026-10-28, both replicas received configuration version 13 with these settings for both `*.devoverflow.org` and `devoverflow.org`:

- Service URL: `https://ingress-nginx-controller.ingress.svc.cluster.local:443`
- Origin Server Name: `devoverflow.org`
- Disable TLS certificate verification: **off** (`noTLSVerify` omitted)
- CA Pool: empty (the origin uses Cloudflare Origin CA)

The origin certificate covers the apex and wildcard and expires on 2041-02-15. Its chain and hostname were verified against the official Cloudflare Origin ECC root, with HTTP 200 from the origin. Production and staging also loaded through the public tunnel in a browser. The Cloudflare dashboard showed one tunnel, Healthy, with two replicas on 2026.10.3.

Keep these dashboard settings when editing routes. Do not assume the local HTTP ConfigMap reflects effective routing, and do not disable certificate verification to resolve TLS errors.

## Troubleshooting

| Symptom | Cause | Fix |
|---------|-------|-----|
| Tunnel INACTIVE in dashboard | Token wrong or expired | Regenerate the token, update the secret variable, apply, then `kubectl -n ingress rollout restart deployment/cloudflared` |
| `502 Bad Gateway` | NGINX not reachable on port 80 | `kubectl -n ingress get svc ingress-nginx-controller` |
| `301` redirect loop | Forwarded headers not applied | Apply Terraform again to refresh the NGINX config |
| Tunnel DEGRADED | One replica is down | Check pod events and logs; restore both replicas |
| `ERR_TUNNEL_CONNECTION_FAILED` | No outbound connectivity from the node | Check DNS and firewall on the node |
| Wildcard host not matching | Free plan | Add each subdomain as an explicit Public Hostname row |
