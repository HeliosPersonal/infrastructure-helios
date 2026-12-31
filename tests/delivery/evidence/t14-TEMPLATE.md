# T14 production readiness evidence

Copy to `t14-<UTC date>.md` for the run. Omit secrets, tokens, kubeconfigs, private keys and signed URLs.

## Approvals

| Approval | Chat timestamp (UTC) and reference |
| --- | --- |
| A0 "T14 authorized: no application deployment; rollback rehearsal only as listed" | |
| A1 "run impersonation probes as the release identity; read-only" | |
| Separate authorization to install the reviewed T19 policy revision | |
| A2 rollback rehearsal: candidate digest, live digest, window | |
| A3 "time the restore drill" | |

## Running the checks

Set `T14_EVIDENCE_FILE` (default: this directory, `t14-<UTC date>.md`), `T14_INPUT_DIR` (private directory outside the checkout for owner inputs) and `T14_CL_DIR` (Constant Learning clone at current `main`). Live phases need context `helios` and `T14_LIVE_AUTHORIZED=1` (A0); `scope` also needs `T14_A1_AUTHORIZED=1`, and `legacy` also needs `T14_DISPATCH_AUTHORIZED=1`. Exit 3 is a skip, never a pass.

| Phase of `tests/delivery/live/t14-verify.sh` | Inputs |
| --- | --- |
| `preflight`, `workflow` | None. |
| `legacy` | `T13_BASELINE`, `T13_P1_RUN`, `T13_P2_RUN`, `T13_P2_JOB`, `T13_P4_RUN`. `T14_DISPATCH_AUTHORIZED=1`: the probe's `--phase after` POSTs a dispatch of `ci-cd.yml` on `main` of `constant-learning`, the workflow that holds `deploy-production`. |
| `identity` | `PUBLIC_HOST`. Run from a host that Cloudflare accepts. |
| `scope`, `candidate` | None. |
| `admission` | `admission-evidence.json` (`reviewed_by_owner`, `policy_name`, `policy_generation`, `binding_generation`, `results.release_workload_policy_enforced` and `results.release_identity_cannot_attach_unrelated_resources` as `PASS`); `infisical-evidence.json` (`reviewed_by_owner`, `project_scoped`, `access_restrictions_verified`, `services_identity_rotated`, `expires_at` in UTC ISO 8601); `agent-network-report.json` (`approved_by_owner`, `policy_revision`, `results` with `postgresql`, `kubernetes_api`, `internal_services`, `node_metadata`, `disallowed_external`, `direct_dns` as `denied` and `olympus_api`, `proxy_allowlisted` as `allowed`); `T14_NETWORK_POLICY_REVISION` (the T11 rendered policy revision). |
| `rollback-timing` | `T_start`, `T_healthy`, `T_forward_healthy` (Unix seconds), `breakglass-olympus.json` (`owner_confirmed`, `olympus_api_replicas`). |
| `restore` | `T0`, `T1` (Unix seconds); `counts_before.tsv` and `counts_restored.tsv` from `sql/olympus-counts.sql`, non-empty and equal. |

## Check lines

Paste or append the `PASS`, `FAIL`, `SKIP`, `SKIPPED` and `BLOCKED` lines with each command's exit code.

## Recorded values

| Field | Observation |
| --- | --- |
| Workflow blob SHA and `main` SHA | |
| `target_identity` (uid, generation, digest, commit, run number) | |
| Effective rule list of the release identity (full) | |
| Number of deny probes, all `no` | |
| T19 policy and binding generation, enforcement mode, namespace and service account selection | |
| Infisical identity scope, restrictions, expiry, rotation (redacted evidence reference) | |
| Agent network report and T11 policy revision | |
| `rollback_candidate` (digest, commit, run number, created) | |
| `T_start` | |
| `T_healthy` | |
| `T_forward_healthy` | |
| Rollback and roll forward durations | |
| `T0` | |
| `T1` | |
| Restore duration | |

## `cl_before` and `cl_after`

The only expected differences are two generation increments from R5 (generation +2). The image is the original digest and the annotations are unchanged.

| Field | `cl_before` | `cl_after` |
| --- | --- | --- |
| Generation | | |
| Image and image ID | | |
| `deploy_spec_noimg`, deployment, service and ingress spec hashes | | |

No application deployment and no Olympus approval record was created: yes / no.

## Decision

A missing, skipped or failed check is `NO-GO`.

| Role | `GO` or `NO-GO` | Date | Evidence file |
| --- | --- | --- | --- |
| Owner | | | |
| Independent permissions reviewer | | | |
