# OpenObserve qualification record

Evidence for platform-foundation/T7, completed from the live runs of 2026-12-17. Every timestamp is UTC (`YYYY-MM-DDTHH:MM:SSZ`); a leading `~` marks a value derived or read from a console or log rather than captured by the command that ran. `n/a` means the cell does not apply. No secret value, token or token-bearing URL appears here.

## Scope

| Item | Value | Result |
|---|---|---|
| Signals used (synthetic heartbeat, scoped platform signals) | Synthetic metric `olympus_qualify_heartbeat` (15 s interval, written by `qualify-heartbeat`) and the scoped platform signals shipped by `grafana-alloy-qualify`; no application signal | Pass |
| Constant Learning staging environment created | No. The R3 plan listed only the five qualification addresses plus the two `local_file` values; no `constant-learning` object and no application namespace | Pass |
| Qualification Alloy release and chart version | Helm release `grafana-alloy-qualify`, chart `alloy-1.16.0` (app v1.22.0); OpenObserve chart `openobserve-standalone-1.1.11`, app `v1.1.2` | Pass |
| Enable pull request and apply run | PR 13 (disabled resources, apply `2 added`, merged 2026-12-17T09:34:30Z); PR 14 (enable, run 50024557591, merged ~2026-12-17T09:49:19Z, `Apply complete! Resources: 7 added, 0 changed, 0 destroyed.` at 2026-12-17T09:50:53Z); PR 15 (external heartbeat, `Plan: 4 to add`, push run 2026-12-17T11:14:52Z); PR 16 (curl retry fix, push run 2026-12-17T12:03:55Z). R4 observation: `openobserve-0` 1/1, `grafana-alloy-qualify-*` 2/2 and `qualify-heartbeat-*` 1/1 Running, PVC `data-openobserve-0` Bound 20Gi (2026-12-17T09:51:09Z) | Pass |

## Parity

There are no incumbent rule rows: on 2026-12-17 the owner stated that no incumbent alert rules exist to carry over (olympus `docs/foundation/openobserve-baseline.md`, section 8, U-01). Add a row here only if the owner reverses that statement.

| Incumbent rule | Predicted incumbent timing (s) | Observed OpenObserve timing (s) | Difference (s) | Pass (at most 120 s) | Timestamp (UTC) |
|---|---|---|---|---|---|
| none (U-01) | n/a | n/a | n/a | n/a | 2026-12-17T00:00:00Z |

## Private query scope

| Check | Command | Expected | Observed | Timestamp (UTC) |
|---|---|---|---|---|
| R9a no ingress for OpenObserve | `kubectl -n monitoring get ingress -o name` filtered for `openobserve` | nothing containing `openobserve` | 0 matches | 2026-12-17T10:40:22Z |
| R9b other namespace blocked | `curl` to `openobserve.monitoring.svc.cluster.local:5080/healthz` from the temporary namespace `oo-probe` (deleted afterwards) | `000` | `000` | 2026-12-17T10:40:22Z |
| R9c no credentials | `curl` to `/api/default/streams` through the port-forward without credentials | `401` | `401` | 2026-12-17T10:40:22Z |
| R9d no public DNS name | `dig +short openobserve.devoverflow.org` | empty | empty | 2026-12-17T10:40:22Z |
| R5 authenticated query, heartbeat points in 300 s | `_search?type=metrics` count of `olympus_qualify_heartbeat` over the last 300 s through the port-forward | at least 16 | The R5 count `c` was not captured as a number (the check recorded that the metric is continuous and the Alloy counters are equal, 166 of 166). Substitute evidence: 20 points in 300 s at 2026-12-17T12:50:50Z (Public access C6). See Holds | 2026-12-17T10:32:16Z |

Note: after R9 the public UI hostname `observe.devoverflow.org` was added by T10 behind Cloudflare Access (see Public access). The checks above describe the private scope at the time of R9 and the 5080-only NetworkPolicy rule is covered by C4 and C5.

## Notifications

| Item | Expected | Observed | Timestamp (UTC) |
|---|---|---|---|
| Destination list | exactly one, `qualify-test` | At R6 and R7 (2026-12-17T10:40Z to 11:12Z) the only destination was `qualify-test`. The destination list was not pasted as command output. Afterwards a second destination `telegram-olympus` was created for four production-style alerts, so the one-destination expectation holds only for that window (see Holds) | 2026-12-17T11:10:02Z |
| Message prefix | `[TEST]` | The firing notification body matched the template `[TEST] qualify-nodata ... firing` | 2026-12-17T11:10:02Z |
| Production paging route referenced | none | none at R6 and R7; `qualify-nodata` references only `qualify-test` | 2026-12-17T11:10:02Z |
| Rule `qualify-nodata` (secrets removed) | no data for 300 s, evaluated every 60 s | SQL alert with `HAVING`, look-back 5 minutes, evaluated every 1 minute, cooldown 1 minute, destination `qualify-test`; state `normal` while data flowed. The rule JSON was not exported (see Holds) | 2026-12-17T11:03:12Z |

| Rule timing step | Start (UTC) | Event (UTC) | Elapsed (s) | Allowed (s) | Pass |
|---|---|---|---|---|---|
| No-data notification, `TF - T0` | T0 2026-12-17T11:04:38Z (`qualify-heartbeat` scaled to 0) | TF 2026-12-17T11:10:02Z (alert fired, notification sent) | 324 | 285 to 480 | Pass |
| Recovery, `TR - T1` | T1 ~2026-12-17T11:11:38Z (scaled back to 1) | TR ~2026-12-17T11:12:19Z (alert back to normal; TR derived from the recorded 41 s, not read from the alert history) | 41 | at most 420 | Pass |

OpenObserve v1.1.2 "Notify on recovery" re-sends the same webhook, so the external check cannot be marked UP by it; this matters only for the external heartbeat, not for these alerts.

## External heartbeat

| Step | Start (UTC) | Event (UTC) | Elapsed (s) | Allowed (s) | Pass |
|---|---|---|---|---|---|
| First ping seen by the service | CronJob enabled by PR 15 (push run 2026-12-17T11:14:52Z) | The first CronJob runs at ~2026-12-17T11:16Z failed with connection refused (new pod before its NetworkPolicy settled), so no ping reached the service within 120 s. After the retry fix (PR 16, push run 2026-12-17T12:03:55Z) the first CronJob ping is #6 at 2026-12-17T12:06:04Z; pings #3 to #5 were manual test pings and #1 and #2 were setup pings | n/a | at most 120 | Fail as first deployed; fixed by PR 16, then continuous (see Holds) |
| Synthetic node loss, notification, `TF - T0` | T0 2026-12-17T13:45:57Z (CronJob suspended; last ping #105 at 2026-12-17T13:45:03Z) | TF ~2026-12-17T13:51:04Z (`up -> down`; the log shows 13:51 and the ping log gives the last ping 13:45:03.8Z plus the 60 s period and 300 s grace) | ~307 (303 to 362 if TF is read only to the minute) | at most 360 | Pass on the derived time; not independently timed to the second (see Holds) |
| Recovery notification after resume | 2026-12-17T13:53:00Z (CronJob unsuspended) | 2026-12-17T13:53:04Z (ping #106 received, `down -> up`) | 4 | at most 420 | Pass |

The service event and ping logs are the evidence here. The service notifies the owner's Telegram channel; the delivery of the DOWN and UP messages was not independently checked (see Holds).

## Restore

| Step | Start (UTC) | End (UTC) | Elapsed (s) | Allowed (s) | Result |
|---|---|---|---|---|---|
| Cold backup | 2026-12-17T13:56:11Z (`openobserve` scaled to 0) | 2026-12-17T13:56:53Z (archive `oo-20261217T135616Z.tgz`, 43159947 bytes, instance scaled back to 1) | 42 | not set separately | Pass |
| Restore into the scratch container | 2026-12-17T13:56:53Z (archive copied, extracted) | ~2026-12-17T13:57:25Z (query answered) | ~32 | not set separately | Pass |
| Backup plus restore | 2026-12-17T13:56:11Z | 2026-12-17T13:57:25Z | ~74 | at most 14400 | Pass |
| Restored `olympus_qualify_heartbeat` count | 2026-12-17T13:57:20Z | ~2026-12-17T13:57:25Z | n/a | at least 1 | Pass: 955 over the previous 24 hours |
| Live instance back to Ready | 2026-12-17T13:56:53Z (scaled to 1) | 2026-12-17T13:57:29Z (`openobserve-0` 1/1 Running, observed 36 s after scale-up) | ≤36 | n/a | Pass |

The scratch container ran the pinned image `o2cr.ai/openobserve/openobserve:v1.1.2` on the extracted data copy; the restored metadata carried the live root user, so the query used the live root login read from the cluster Secret (not printed). The local copy of the data was deleted afterwards; the archive stays on the node under `/var/backups/openobserve/`.

## Holds

Each row below needed the owner's decision before platform-foundation/T7 closes; the operator records the evidence, it does not waive thresholds. On 2026-12-17 the owner accepted all rows in chat.

| Hold | Reason | Owner decision | Timestamp (UTC) |
|---|---|---|---|
| Test-only notifications (AC-07) hold only for the R6 to R7 window | The card defines test-only as exactly one destination `qualify-test`; afterwards the destination `telegram-olympus` and four production-style alerts (`platform-metrics-missing`, `node-disk-low`, `node-memory-low`, `pod-restart-loop`) were created for real paging, which the card leaves to T8 | Accepted as a T8 head start | 2026-12-17T00:00:00Z |
| R10 first ping within 120 s | The first CronJob runs failed with connection refused; PR 16 (curl retries, outside the card text) fixed it and the first successful CronJob ping is #6 at 2026-12-17T12:06:04Z | Accepted (the owner merged and applied PR 16) | 2026-12-17T12:06:04Z |
| R11 TF derived, DOWN/UP Telegram delivery not observed | The service log shows the transitions at minute resolution; TF is derived from the ping log (about 307 s, worst case 362 s); the Telegram messages were not checked by the operator | Accepted (owner confirmed in chat; the delivery itself was not checked by the operator) | 2026-12-17T13:51:04Z |
| R5 count and rule JSON not captured | The R5 `c` value and the exported `qualify-nodata` rule JSON were not recorded; the 20-point check of 12:50:50Z is the substitute | Accepted | 2026-12-17T12:50:50Z |
| Approval reply times for R1 to R12 | The owner approved the steps in chat; the reply times were not recorded in this file | Accepted (chat history is the record) | 2026-12-17T00:00:00Z |
| R14 optional teardown | OpenObserve and the heartbeat stay running for T8 | Not run | 2026-12-17T00:00:00Z |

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

The qualification Alloy was retired on 2026-12-19: the flag is off, the apply destroys it and the qualify heartbeat, and the qualification result is unchanged.
