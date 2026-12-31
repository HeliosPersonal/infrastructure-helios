# T15 production deployment evidence

Copy to `t15-<UTC date>.md` for the run. Omit secrets, tokens, cookies, kubeconfigs, private keys and signed URLs.

## Approvals

| Approval | Timestamp (UTC) and reference |
| --- | --- |
| A0 "T15 authorized: production deploy of digest `<digest>` (source `<sha>`) to apps-production/constant-learning, one dispatch, no rollback" | |
| A1 "dispatch the guard with an invalid approval; production must stay unchanged" | |
| A2 approval in the portal (owner, fresh login) | |
| A3 "dispatch N2 and N3 with the consumed approval; production must stay unchanged" | |

## Candidate and approval

| Field | Observation |
| --- | --- |
| candidate id | |
| source SHA | |
| Full digest | |
| target | |
| approval id | |
| decision time | |
| `rollback_candidate` from T14 (reference only) | |

## Running the checks

Set `T15_EVIDENCE_FILE` (default: this directory, `t15-<UTC date>.md`), `T15_INPUT_DIR` (private directory outside the checkout, kept for the whole run), `T15_CL_DIR` (Constant Learning clone), `T15_T14_EVIDENCE` (the T14 evidence file), `DIGEST`, `SHA` and `PUBLIC_HOST`. All phases only read. They need context `helios` and `T15_LIVE_AUTHORIZED=1` (A0). Exit 3 is a skip, never a pass.

| Phase of `tests/delivery/live/t15-verify.sh` | When | Checks | Inputs in `T15_INPUT_DIR` |
| --- | --- | --- | --- |
| `before` | R0 | `readiness_go`, `baseline_matches_t14`, `candidate_ready` | `t14_cl_after` (same format as T14's `cl_before`); `candidate.json` (`{"candidate": ...}` from the run evidence endpoint) |
| `negative` | R1, before the approval, with `T15_N1_RUN`; R4 with `T15_N1_RUN`, `T15_N2_RUN`, `T15_N3_RUN` | `deny_missing_approval`, `deny_digest_mismatch`, `deny_consumed_approval` | `approval.tsv` at R4 |
| `after` | R3 | `approval_row`, `single_dispatch`, `workload_reports_digest`, `only_target_changed`, `operation_confirmed` | `approval.tsv` and `operation.tsv` (`psql -At` output of the R2 and R3 queries) |
| `observe` | R5 | `observation_started_automatically`, `observation_bound_to_generation`, `observation_window_closed` | `observation.json` (body of the run observation endpoint) |

## T14 baseline

Right after T14 R5, record T14's `cl_after` in a fresh `T14_INPUT_DIR` (an old one holds the pre-rehearsal `cl_before`, which preflight never overwrites):

```bash
export T14_INPUT_DIR="$(mktemp -d)"
T14_LIVE_AUTHORIZED=1 tests/delivery/live/t14-verify.sh preflight
cp "$T14_INPUT_DIR/cl_before" "$T15_INPUT_DIR/t14_cl_after"
```

## Records and special cases

- `before` writes `cl_before` and `cl_before_at` to `T15_INPUT_DIR`; a passing `after` writes `cl_after`. N1 must be dispatched at or after `cl_before_at`.
- At R1 (no `T15_N2_RUN`, no `T15_N3_RUN`, no `cl_after`) `negative` judges N1 only and prints `SKIPPED deny_digest_mismatch` and `SKIPPED deny_consumed_approval`.
- While the real run has not completed, `after` decides nothing and writes no `MISMATCH`; run it again.
- If the script's host cannot connect to `PUBLIC_HOST`, request the health URL from a host that can, after the run completed, and save `health_recorded.json` in `T15_INPUT_DIR`: `{"observed_at":"<UTC YYYY-MM-DDTHH:MM:SSZ>","url":"https://<PUBLIC_HOST>/api/telegram/health","http_status":200,"body":<response JSON>}`. A record older than the run's completion fails, and it never overrides a response the script's host received.

## Check lines

Paste or append the `PASS`, `FAIL`, `SKIP`, `SKIPPED` and `MISMATCH` lines with each command's exit code. On any `MISMATCH` line stop: no retry, no rollback and no cluster write.

## Workflow runs

| Run | Run id and conclusion |
| --- | --- |
| N1 (missing approval) | |
| real run | |
| N2 (digest mismatch) | |
| N3 (consumed approval) | |

## Deployment

| Field | `cl_before` | `cl_after` |
| --- | --- | --- |
| Generation | | |
| Image and image ID | | |
| Spec hashes (deployment without image, service, ingress) | | |

| Field | Observation |
| --- | --- |
| running digest | |
| health response status | |
| `operation_key` and state | |

## Observation

| Field | Observation |
| --- | --- |
| observation id | |
| generation | |
| window start | |
| window end | |
| verdict | |

## Not proved live

`SKIPPED live`: supersession by a newer candidate. It is proved by the T5 and T6 fixture tests.

## Review

| Role | Result | Date |
| --- | --- | --- |
| Independent reviewer (re-ran `after` and `observe`) | | |
