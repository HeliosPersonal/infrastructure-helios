# Constant Learning break-glass rollback

Roll the Constant Learning production Deployment back to a previous image digest by hand. The procedure needs only the owner's workstation with the `helios` kubectl context. It does not use Olympus, GitHub Actions, Helios workflows or agent Jobs, so it works while Olympus is down. The release admission policy applies only to the release ServiceAccount and does not restrict the owner.

Target: namespace `apps-production`, Deployment and container `constant-learning`, port 8888, health path `/api/telegram/health`. The Deployment uses `Recreate` with one replica, so every image change is an outage until the new Pod is healthy (startup probe up to 450 s).

Sources: Constant Learning [`docs/deployment.md`, "Rollback"](https://github.com/HeliosPersonal/constant-learning/blob/main/docs/deployment.md), [T14](https://github.com/HeliosPersonal/olympus/blob/main/docs/features/constant-learning-poc/tasks/t14.md) R5.

## When not to roll back

Changing the image does not undo EF migrations, imports, Infisical secrets or the webhook. Stop and do not roll back when:

- the previous commit is older than the live commit by an added EF migration (`ConstantLearning/Migrations`);
- the previous image predates the Infisical integration, because those images need the old application Secrets and `envFrom`;
- there is no verified previous digest.

There is no automatic database rollback.

## Before you start

- A rehearsal needs approval A2, which names both digests and a window of at most 30 minutes: "A2: rehearse break-glass rollback on production to `<candidate digest>` and back to `<live digest>`, window `<time>`, Olympus stopped". A real incident needs the owner's approval of the target and digest.
- Disable the Constant Learning CI/CD deploy workflow and wait for running and queued jobs to finish. Disabling does not stop a running job.
- Choose the previous digest. `tests/delivery/live/t14-verify.sh candidate` verifies it (history, GHCR, migrations, Infisical). If GitHub is unavailable, use the ReplicaSet history and the recorded evidence.

```bash
kubectl --context helios -n apps-production rollout history deployment/constant-learning
kubectl --context helios -n apps-production get rs -l app=constant-learning -o json |
  jq -r '.items[]|[.metadata.annotations["deployment.kubernetes.io/revision"],.spec.template.spec.containers[0].image,.spec.template.metadata.annotations["constant-learning.github.io/commit"]]|@tsv'
```

The commit column is wrong for ReplicaSets created by `set image`, which keeps the old annotation; take the commit from the recorded `rollback_candidate` line of the evidence file.

- Choose a private directory for the evidence inputs and authorize the read-only checks (A0). The context `helios` must be selected.

```bash
export T14_INPUT_DIR="$HOME/t14-inputs"
export T14_LIVE_AUTHORIZED=1
mkdir -p "$T14_INPUT_DIR"
```

- Set the variables. `LIVE_DIGEST` is the digest running now, the known good state of a rehearsal.

```bash
export PUBLIC_HOST=constant-learning.devoverflow.org
export PREVIOUS_IMAGE=ghcr.io/heliospersonal/constant-learning@sha256:<candidate>
export LIVE_DIGEST=$(kubectl --context helios -n apps-production get pod -l app=constant-learning \
  -o jsonpath='{.items[0].status.containerStatuses[0].imageID}' | sed 's/.*@//')
```

- Take the baseline: `tests/delivery/live/t14-verify.sh preflight` writes `cl_before` to `$T14_INPUT_DIR`.

## Roll back

1. Stop Olympus (rehearsal; in an outage it is already down). Skip and record it when Olympus is not deployed. Record `T_start` as Unix seconds (`date +%s`).

```bash
kubectl --context helios -n olympus scale deploy/olympus-api deploy/olympus-orchestrator --replicas=0
```

2. Check the inputs, set the previous image and wait for health. A failed guard stops the shell; change nothing until it passes.

```bash
test -s "$T14_INPUT_DIR/cl_before" || { echo 'STOP: no cl_before baseline, run preflight first' >&2; exit 1; }
: "${LIVE_DIGEST:?the live digest was not read}"
[ "$LIVE_DIGEST" != "${PREVIOUS_IMAGE##*@}" ] || { echo 'STOP: the previous digest is the live one' >&2; exit 1; }
: "${PREVIOUS_IMAGE:?ghcr.io/heliospersonal/constant-learning@sha256:...}" "${PUBLIC_HOST:?}"
kubectl --context helios -n apps-production set image deployment/constant-learning "constant-learning=${PREVIOUS_IMAGE}"
kubectl --context helios -n apps-production rollout status deployment/constant-learning --timeout=8m
curl --fail --max-time 10 "https://${PUBLIC_HOST}/api/telegram/health"
```

The alternative is `kubectl --context helios -n apps-production rollout undo deployment/constant-learning --to-revision=<n>` with `<n>` from `rollout history`. Record `T_healthy` when the body has `"status":"healthy"`.

3. Verify: the running `imageID` digest equals the previous digest, `curl` returns 200, the Deployment generation rose by exactly 1, and `deploy_spec_noimg`, `service_spec` and `ingress_spec` equal the `cl_before` values. Take a second snapshot and compare (the image, image ID, generation and `deployment_spec` lines differ):

```bash
T14_INPUT_DIR="$T14_INPUT_DIR/after-rollback" tests/delivery/live/t14-verify.sh preflight
diff "$T14_INPUT_DIR/cl_before" "$T14_INPUT_DIR/after-rollback/cl_before"
```

If health does not return `healthy` within 8 minutes, run the roll forward at once, mark the candidate not verified and stop. Before retrying any production change, read the Deployment's current image and generation.

## Roll forward

4. Return to the live digest with the same three commands, then check health and the digest again. Record `T_forward_healthy`.

```bash
: "${LIVE_DIGEST:?}" "${PUBLIC_HOST:?}"
kubectl --context helios -n apps-production set image deployment/constant-learning "constant-learning=ghcr.io/heliospersonal/constant-learning@${LIVE_DIGEST}"
kubectl --context helios -n apps-production rollout status deployment/constant-learning --timeout=8m
curl --fail --max-time 10 "https://${PUBLIC_HOST}/api/telegram/health"
```

5. Restore Olympus and verify its rollout.

```bash
kubectl --context helios -n olympus scale deploy/olympus-api deploy/olympus-orchestrator --replicas=1
kubectl --context helios -n olympus rollout status deploy/olympus-api
kubectl --context helios -n olympus rollout status deploy/olympus-orchestrator
```

`set image` does not touch the `constant-learning.github.io/*` annotations. Leave them, and do not lower the run-number annotation. After a real rollback (no roll forward) the commit annotation still names the replaced release, and `main` must be fixed before the deploy workflow is enabled again. After a rehearsal, enable the workflow again if it was enabled before.

## Record and judge

Write `T_start`, `T_healthy` and `T_forward_healthy` as files with Unix seconds in `$T14_INPUT_DIR`, and `breakglass-olympus.json`, the owner's confirmation that `olympus-api` was at 0 replicas during steps 2 to 4:

```json
{"owner_confirmed": true, "olympus_api_replicas": 0}
```

`tests/delivery/live/t14-verify.sh rollback-timing` requires `T_healthy - T_start` and `T_forward_healthy - T_healthy` to be at most 900 s each.

## Measured times

| Date (UTC) | Previous digest | `T_start` to `T_healthy` | `T_healthy` to `T_forward_healthy` |
| --- | --- | --- | --- |
| Not rehearsed yet | | | |
