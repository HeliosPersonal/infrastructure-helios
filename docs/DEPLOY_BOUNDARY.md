# What limits the GitHub App

Read when you change a workflow that uses a secret or the self-hosted runner, or set up either.

The App `olympus-delivery` may push branches, open and merge pull requests and start workflows. It
may not change workflow files. Without a merge into `main` it does not reach a deploy secret or the
cluster node. With one it does: the App may merge a pull request that passes the checks, and the
owner accepted that (2027-01-02).

| Path | Closed by |
|---|---|
| A branch or pull request changes Terraform or a script, and a job runs it with secrets | Deploy secrets exist only in the `production` and `production-destroy` environments, which only `main` may use |
| A branch or pull request changes a script that the self-hosted runner executes | The job-started hook on the runner; `if:` conditions on `main` in the workflows |
| A branch is made from an old commit, whose workflow files have neither | The environments and the hook. Both are settings outside the repository |
| A merge into `main`, which applies Terraform | Not closed, see "What stays open" |

Merging the repository files closes none of this by itself. The steps below do.

## Rules for workflows

- No workflow-level `env` with secrets. A job that needs one names `environment: production`.
- A job with secrets or on the self-hosted runner has no pull request trigger and runs only on `main`.
- `tests/delivery/test_secrets_boundary.py` checks both.
- `olympus-deploy.yml` is the exception: Olympus pins the OIDC claims of that workflow, `environment`
  included. Do not create `CL_RELEASE_KUBECONFIG` as a repository secret. Put it in an environment
  limited to `main`, and change the Olympus pin and the workflow together.

A pull request gets no Terraform plan any more. Run `terraform plan` locally before merging: the
plan of the deploy run is applied without approval.

## Owner steps

Do them in this order. Each one changes GitHub, Infisical or the node.

1. **Narrow the App installation** to `olympus` and `infrastructure-helios` (organization settings,
   GitHub Apps, `olympus-delivery`). It covers all repositories, and `constant-learning` and
   `overflow` also use the self-hosted runner.
2. **Install the runner hook** on the node `k3s-01`, also before the merge: jobs of `main` pass it.
   Copy the reviewed `scripts/runner/job-started.sh` to a root-owned file:

   ```bash
   sudo install -D -o root -g root -m 755 job-started.sh /opt/actions-runner-hooks/job-started.sh
   ```

   Add `ACTIONS_RUNNER_HOOK_JOB_STARTED=/opt/actions-runner-hooks/job-started.sh` to the `.env` file
   in the runner's folder, run `sudo chattr +i .env` there, and restart the runner service. The
   runner user must have no `sudo`: with it, one job can remove the hook.

   The hook covers this repository and `constant-learning` (`main`) and `overflow` (`main`,
   `development`). Every other job on this runner fails, including a pull request job and a manual
   `overflow` run from another branch.
3. **Merge.** The merge starts a plan and an apply. The jobs still read the repository secrets.
4. **Apply the rulesets** as in `tests/delivery/live/rulesets/README.md`, deploy key first.
5. **Fill both environments from Infisical** (`infra-production`, `prod`, `/`): add one GitHub sync
   with the scope "repository environment" for `production` and one for `production-destroy`.
   Turn on **Disable Secret Deletion** for both: `production` already holds `TF_PLAN_DECRYPTION_KEY`,
   which may exist only there, and a sync removes what Infisical does not have. From here on the
   jobs read the environment values, which override repository secrets of the same name. Check the
   names, then run `deploy.yml` with `plan` and `identity.yml` on `main`:

   ```bash
   gh secret list --repo HeliosPersonal/infrastructure-helios --env production
   ```

   ```bash
   gh secret list --repo HeliosPersonal/infrastructure-helios --env production-destroy
   ```

6. **Remove the repository secrets.** First delete the Infisical sync with the repository scope, or
   it writes them again. Then delete every secret this lists, after comparing it with the
   `production` list above (`GIT_TOKEN` and `CLOUDFLARE_API_TOKEN` are used by no workflow here).
   `CL_RELEASE_KUBECONFIG` did not exist when this was written: if it does now, move it first, as
   described under "Rules for workflows".

   ```bash
   gh secret list --repo HeliosPersonal/infrastructure-helios
   ```

7. **Try it.**
   - Push a branch `olympus/boundary-probe` from `main` that adds a workflow with
     `runs-on: self-hosted` and one `echo` step with `if: always()`, triggered by that push. The job
     fails and the `echo` does not run. If it runs, the hook does not protect the node.
   - Start `deploy.yml` with `plan` on that branch: every job is skipped. Delete the branch.
   - Run `deploy.yml` with `plan` and `identity.yml` on `main`, and one Olympus release that has new
     images, so that its `apply` job runs. All succeed.

Rollback of steps 5 and 6: delete the environment syncs, delete the synced secrets from both
environments by hand (keep `TF_PLAN_DECRYPTION_KEY`), and restore the repository sync. An
environment secret that stays behind keeps overriding the repository one. Rollback of step 2:
`sudo chattr -i .env`, remove the line and restart the runner.

## What stays open

- The App can open a pull request that changes `terraform/**` or a script and merge it itself. No
  review is required, and the required check runs the tests of that pull request. The merged change
  is applied with every secret, on the cluster node. Whoever holds the App key can do the same.
- The App can run an old `main` run again, which applies that older reviewed Terraform.
- The App merges into `olympus` `main`, and the automatic release deploys the images built there.
- A job that does run on the node can change the runner's own files. The hook prevents such a job;
  it does not undo one that ran before.
