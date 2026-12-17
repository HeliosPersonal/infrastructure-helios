# OpenObserve qualification record

Evidence for platform-foundation/T7, completed from the live runs of 2026-12-17. Every timestamp is UTC (`YYYY-MM-DDTHH:MM:SSZ`); a leading `~` marks a time read from a log or a console to the minute. No secret value, token or token-bearing URL appears here.

## Scope

| Item | Value | Result |
|---|---|---|
| Signals used (synthetic heartbeat, scoped platform signals) | Synthetic metric `olympus_qualify_heartbeat` (15 s interval, written by `qualify-heartbeat`) and the scoped platform signals shipped by `grafana-alloy-qualify`; no application signal | Pass |
| Constant Learning staging environment created | No. The R3 plan listed only the five qualification addresses plus the two `local_file` values; no `constant-learning` object and no application namespace | Pass |
| Qualification Alloy release and chart version | Helm release `grafana-alloy-qualify`, chart `alloy-1.16.0` (app v1.22.0); OpenObserve chart `openobserve-standalone-1.1.11`, app `v1.1.2` | Pass |
| Enable pull request and apply run | PR 13 (disabled resources, apply `2 added`, merged 2026-12-17T09:34:30Z); PR 14 (enable, run 50024557591, merged ~2026-12-17T09:49:19Z, `Apply complete! Resources: 7 added, 0 changed, 0 destroyed.` at 2026-12-17T09:50:53Z); PR 15 (external heartbeat, `Plan: 4 to add`); PR 16 (curl retry fix) | Pass |

## Parity

There are no incumbent rule rows: on 2026-12-17 the owner stated that no incumbent alert rules exist to carry over (olympus `docs/foundation/openobserve-baseline.md`, section 8, U-01). Add a row here only if the owner reverses that statement.

| Incumbent rule | Predicted incumbent timing (s) | Observed OpenObserve timing (s) | Difference (s) | Pass (at most 120 s) | Timestamp (UTC) |
|---|---|---|---|---|---|
| none (U-01) | not applicable | not applicable | not applicable | not applicable | 2026-12-17 |

## Private query scope

| Check | Command | Expected | Observed | Timestamp (UTC) |
|---|---|---|---|---|
| R9a no ingress for OpenObserve | `kubectl -n monitoring get ingress -o name` filtered for `openobserve` | nothing containing `openobserve` | 0 matches | 2026-12-17T10:40:22Z |
| R9b other namespace blocked | `curl` to `openobserve.monitoring.svc.cluster.local:5080/healthz` from the temporary namespace `oo-probe` (deleted afterwards) | `000` | `000` | 2026-12-17T10:40:22Z |
| R9c no credentials | `curl` to `/api/default/streams` through the port-forward without credentials | `401` | `401` | 2026-12-17T10:40:22Z |
| R9d no public DNS name | `dig +short openobserve.devoverflow.org` | empty | empty | 2026-12-17T10:40:22Z |
| R5 authenticated query, heartbeat points in 300 s | `_search?type=metrics` count of `olympus_qualify_heartbeat` over the last 300 s through the port-forward | at least 16 | metric continuous and Alloy counters equal (166 of 166) in the R5 check; the stream was being written at ~2026-12-17T10:32Z; later count check: 20 points in 300 s at 2026-12-17T12:50:50Z (Public access C6) | ~2026-12-17T10:32:16Z |

Note: after R9 the public UI hostname `observe.devoverflow.org` was added by T10 behind Cloudflare Access (see Public access). The checks above describe the private scope at the time of R9 and the 5080-only NetworkPolicy rule is covered by C4 and C5.

## Notifications

| Item | Expected | Observed | Timestamp (UTC) |
|---|---|---|---|
| Destination list | exactly one, `qualify-test` | At R6 and R7 the only destination was `qualify-test`. Later in the session a second destination `telegram-olympus` was created for four production-style alerts (see Holds) | 2026-12-17 (R6 to R7 window) |
| Message prefix | `[TEST]` | The firing notification body matched the template `[TEST] qualify-nodata ... firing` | 2026-12-17T11:10:02Z |
| Production paging route referenced | none | none at R6 and R7; `qualify-nodata` references only `qualify-test` | 2026-12-17 |
| Rule `qualify-nodata` (secrets removed) | no data for 300 s, evaluated every 60 s | SQL alert with `HAVING`, look-back 5 minutes, evaluated every 1 minute, cooldown 1 minute, destination `qualify-test`; state `normal` while data flowed | 2026-12-17 |

| Rule timing step | Start (UTC) | Event (UTC) | Elapsed (s) | Allowed (s) | Pass |
|---|---|---|---|---|---|
| No-data notification, `TF - T0` | T0 2026-12-17T11:04:38Z (`qualify-heartbeat` scaled to 0) | TF 2026-12-17T11:10:02Z (alert fired, notification sent) | 324 | 285 to 480 | Pass |
| Recovery, `TR - T1` | T1 ~2026-12-17T11:11:38Z (scaled back to 1) | TR ~2026-12-17T11:12:19Z (alert back to normal, UP delivered) | 41 | at most 420 | Pass |

OpenObserve v1.1.2 "Notify on recovery" re-sends the same webhook, so the external check cannot be marked UP by it; this matters only for the external heartbeat, not for these alerts.

## External heartbeat

| Step | Start (UTC) | Event (UTC) | Elapsed (s) | Allowed (s) | Pass |
|---|---|---|---|---|---|
| First ping seen by the service | CronJob enabled by PR 15 on 2026-12-17 | The first pings failed with connection refused while the new pod's NetworkPolicy settled; after the retry fix (PR 16) the service logs a ping every minute (pings 20 to 106 in the service log up to 2026-12-17T13:53Z) | not timed to the second | at most 120 | Pass after PR 16 (exact first-ping time not recorded) |
| Synthetic node loss, notification, `TF - T0` | T0 2026-12-17T13:45:57Z (CronJob suspended; last ping at 13:45) | TF ~2026-12-17T13:51Z (check `up -> down` in the service log, minute resolution) | ~310 (at most 360 even at the worst minute boundary) | at most 360 | Pass |
| Recovery notification after resume | 2026-12-17T13:53:00Z (CronJob unsuspended) | ~2026-12-17T13:53Z (check `down -> up`) | under 60 | at most 420 | Pass |

The service event log (`up -> down`, `down -> up`) is the evidence here; the Telegram delivery of these two messages was not independently checked by the operator.

## Restore

| Step | Start (UTC) | End (UTC) | Elapsed (s) | Allowed (s) | Result |
|---|---|---|---|---|---|
| Cold backup | 2026-12-17T13:56:11Z (`openobserve` scaled to 0) | 2026-12-17T13:56:53Z (archive `oo-20261217T135616Z.tgz`, 43159947 bytes, instance scaled back to 1) | 42 | not set separately | Pass |
| Restore into the scratch container | 2026-12-17T13:56:53Z (archive copied, extracted) | 2026-12-17T13:57:29Z (query answered, container removed) | 36 | not set separately | Pass |
| Backup plus restore | 2026-12-17T13:56:11Z | 2026-12-17T13:57:29Z | 78 | at most 14400 | Pass |
| Restored `olympus_qualify_heartbeat` count | | | | at least 1 | 955 over the previous 24 hours |
| Live instance back to Ready | | 2026-12-17T13:57:29Z (`openobserve-0` 1/1 Running, 36 s after scale-up) | | | Pass |

The scratch container ran the pinned image `o2cr.ai/openobserve/openobserve:v1.1.2` on the extracted data copy; the restored metadata carried the live root user, so the query used the live root login read from the cluster Secret (not printed). The local copy of the data was deleted afterwards; the archive stays on the node under `/var/backups/openobserve/`.

## Holds

| Hold | Reason | Owner decision | Timestamp (UTC) |
|---|---|---|---|
| `telegram-olympus` destination and four production-style alerts (`platform-metrics-missing`, `node-disk-low`, `node-memory-low`, `pod-restart-loop`) | Created during T7 outside the card's one-destination scope, to give OpenObserve real paging for the owner | Approved by the owner in chat on 2026-12-17; to be adopted formally in T8 | 2026-12-17 |
| Exact time of the first external heartbeat ping | Pings failed until the retry fix (PR 16); the service log shows continuous pings, the first ping was not timed | Accepted by the operator as pass; no owner action needed | 2026-12-17 |
| R14 optional teardown | OpenObserve and the heartbeat stay running for T8 | Not run | 2026-12-17 |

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
