# Olympus T12 production evidence

Record observed values and approval timestamps during the separately authorized run. Omit secret values, connection strings, kubeconfigs, private keys and signed URLs.

## Run and reviewed inputs

| Field | Observation |
| --- | --- |
| UTC start and end | |
| Olympus release revision and CI run | |
| Helios revision and phase-1 plan/apply run | |
| Stage 1 API and orchestrator replicas (0/0), CronJob suspended | |
| Stage 2 approval after verified bootstrap and migration | |
| Phase-2 plan/apply run and API and orchestrator replicas (1/1) | |
| Separate scheduled backup clearance | |
| API, orchestrator and backup image digests | |
| Guarded workflow and target file revisions | |
| OpenObserve module revision and destination | |
| GitHub App and installation IDs, repositories | |
| Ruleset IDs and required checks | |
| Olympus project, repository and release-target IDs, initial Job cap | |

## Owner approvals

| Approval | UTC timestamp and reference | Result |
| --- | --- | --- |
| A0 Read-only checks and rollout window | | |
| A1 Database and roles | | |
| A2 K3s PID limit and restart window | | |
| A3 Reviewed plan and apply | | |
| A3 Off-node storage, Secret and first-install backup | | |
| A3b Project registration | | |
| A4 Artifact persistence probe | | |
| A5 Restore drill | | |
| A6 Keycloak and Cloudflare Access | | |
| A7 Guarded workflow denial probe | | |
| A8 App installation and rulesets | | |
| A9 OpenObserve rule apply and alert drill | | |

## Verification

Copy the `PASS`, `FAIL` and `SKIP` lines for R0–R12 with their command exit codes. Record the browser login and denial observations and the guarded workflow run ID and denial reason.

## Constant Learning baseline and final comparison

| Field | `cl_baseline` | `cl_after` |
| --- | --- | --- |
| Deployment generation | | |
| Deployment image | | |
| Running image ID | | |
| Deployment spec SHA-256 | | |
| Service spec SHA-256 | | |
| Ingress spec SHA-256 | | |

## Backup and restore

| Field | Observation |
| --- | --- |
| Bootstrap Job, set ID, copied slot, marker version and Azure readback hashes | |
| First migration Job and applied count | |
| First successful scheduled Job, set ID and copied slot | |
| SAS expiry and reminder reference | |
| Local staging free capacity, reviewed peak and reserve | |
| Restore from downloaded slot, `T0` and `T1` (UTC), elapsed time | |
| Counts and checksum comparison | |

## Alert drill

| Field | Observation |
| --- | --- |
| Orchestrator stopped (`T_stop`, UTC) | |
| Alert fired (`T_alert`, UTC) | |
| Owner phone received notification (UTC) | |
| Orchestrator restored and rollout verified (UTC) | |

## Rollback and review

Record the applicable Helios revert revision, database rollback precondition, kubelet rollback, previous ruleset settings, Access recovery and workload scale-down. Add the independent review reference and disposition.
