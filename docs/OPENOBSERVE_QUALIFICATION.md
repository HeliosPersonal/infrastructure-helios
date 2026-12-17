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
