# OpenObserve qualification record

Evidence skeleton for platform-foundation/T7. The owner's results fill the empty cells. Every timestamp is UTC (`YYYY-MM-DDTHH:MM:SSZ`). No secret value, token or token-bearing URL appears here.

## Scope

| Item | Value | Result |
|---|---|---|
| Signals used (synthetic heartbeat, scoped platform signals) | | |
| Constant Learning staging environment created | | |
| Qualification Alloy release and chart version | | |
| Enable pull request and apply run | | |

## Parity

There are no incumbent rule rows: on 2026-12-17 the owner stated that no incumbent alert rules exist to carry over (olympus `docs/foundation/openobserve-baseline.md`, section 8, U-01). Add a row here only if the owner reverses that statement.

| Incumbent rule | Predicted incumbent timing (s) | Observed OpenObserve timing (s) | Difference (s) | Pass (at most 120 s) | Timestamp (UTC) |
|---|---|---|---|---|---|
| | | | | | |

## Private query scope

| Check | Command | Expected | Observed | Timestamp (UTC) |
|---|---|---|---|---|
| R9a no ingress for OpenObserve | | nothing containing `openobserve` | | |
| R9b other namespace blocked | | `000` | | |
| R9c no credentials | | `401` | | |
| R9d no public DNS name | | empty | | |
| R5 authenticated query, heartbeat points in 300 s | | at least 16 | | |

## Notifications

| Item | Expected | Observed | Timestamp (UTC) |
|---|---|---|---|
| Destination list | exactly one, `qualify-test` | | |
| Message prefix | `[TEST]` | | |
| Production paging route referenced | none | | |
| Rule `qualify-nodata` (secrets removed) | no data for 300 s, evaluated every 60 s | | |

| Rule timing step | Start (UTC) | Event (UTC) | Elapsed (s) | Allowed (s) | Pass |
|---|---|---|---|---|---|
| No-data notification, `TF - T0` | | | | 285 to 480 | |
| Recovery, `TR - T1` | | | | at most 420 | |

## External heartbeat

| Step | Start (UTC) | Event (UTC) | Elapsed (s) | Allowed (s) | Pass |
|---|---|---|---|---|---|
| First ping seen by the service | | | | at most 120 | |
| Synthetic node loss, notification, `TF - T0` | | | | at most 360 | |
| Recovery notification after resume | | | | at most 420 | |

## Restore

| Step | Start (UTC) | End (UTC) | Elapsed (s) | Allowed (s) | Result |
|---|---|---|---|---|---|
| Cold backup | | | | | |
| Restore into the scratch container | | | | | |
| Backup plus restore | | | | at most 14400 | |
| Restored `olympus_qualify_heartbeat` count | | | | at least 1 | |
| Live instance back to Ready | | | | | |

## Holds

| Hold | Reason | Owner decision | Timestamp (UTC) |
|---|---|---|---|
| | | | |

## Public access

Task: platform-foundation/T10. UI at `https://observe.devoverflow.org`, 2026-12-17 (UTC). No secret values are recorded here.

Changes that differ from the card:
- No tunnel public-hostname row was added. The tunnel `helios-k3s` already routes `*.devoverflow.org` to `ingress-nginx-controller.ingress.svc.cluster.local:443`; only a proxied DNS record `observe` (CNAME to the tunnel) was added.
- The login is Keycloak, not One-time PIN. Cloudflare Access has one identity provider `Keycloak` (OIDC, realm `master`, client `cloudflare-access`, PKCE on) and instant authentication. The Allow policy `owner-only` matches the owner's email, which is set on the Keycloak user `kc-admin`. The same policy and identity provider protect `k8s.devoverflow.org` (Headlamp).
- Apply of PR1 (#17, flag off): `2 added`. Apply of PR2 (#18, flag on): `Apply complete! Resources: 3 added, 1 changed, 0 destroyed.`

| Check | Result |
|---|---|
| C1 anonymous `curl -sI https://observe.devoverflow.org/` | `HTTP/2 302`, `location` on `cloudflareaccess.com` |
| C2 anonymous `/api/default/streams` | `302` |
| C3 sign-in | Access through Keycloak, then the OpenObserve login page, then the home page with the root account (owner, in the browser pane) |
| C4 gRPC private | from namespace `oo-probe`: port 5081 `000`, port 5080 `/healthz` `000`; control from `monitoring`: `200` |
| C5 NetworkPolicy | second rule: TCP 5080 only, from `ingress-nginx` pods in namespace `ingress`; base rule unchanged |
| C6 no regression | 4 alerts enabled with `last_outcome` `normal`; `count(*)` of `olympus_qualify_heartbeat` over 5 minutes is 20 (threshold 16) at 12:50:50Z |
| C7 no alternate path | from a phone on mobile data, `http://` and `https://` to the site's public address did not open; the owner reported both unreachable |

Incident during the rollout: the first Access logins failed with "Failed to fetch user/group information from the identity provider". Keycloak logged `CODE_TO_TOKEN_ERROR invalid_client_credentials` for `cloudflare-access`: the client secret in Cloudflare did not match. The owner re-entered it; no further errors after 12:55:49Z.
