# What the GitHub App cannot reach

Read when you change a workflow that uses a secret or the self-hosted runner, or set up either.

The App `olympus-delivery` may push branches, open and merge pull requests and start workflows. It
may not change workflow files. It must not reach a deploy secret or the cluster node.

| Path | Closed by |
|---|---|
| A branch or pull request changes Terraform or a script, and a job runs it with secrets | Deploy secrets exist only in the `production` and `production-destroy` environments, which only `main` may use |
| A branch or pull request changes a script that the self-hosted runner executes | The job-started hook on the runner; `if:` conditions on `main` in the workflows |
| A branch is made from an old commit, whose workflow files have neither | The environments and the hook. Both are settings outside the repository |
| A merge into `main`, which applies Terraform | The ruleset `olympus-main-merge` |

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

Do them in this order. Each one changes GitHub, Infisical or the node, so none is done by a merge.

1. **Narrow the App installation** to `olympus` and `infrastructure-helios` (organization settings,
   GitHub Apps, `olympus-delivery`). It covers all repositories, and `constant-learning` and
   `overflow` also use the self-hosted runner.
2. **Merge.** Until step 4 the jobs still read the repository secrets. The merge itself starts a
   plan and an apply.
3. **Fill both environments from Infisical** (`infra-production`, `prod`, `/`): add one GitHub sync
   with the scope "repository environment" for `production` and one for `production-destroy`.
   Turn on **Disable Secret Deletion** for both: `production` already holds `TF_PLAN_DECRYPTION_KEY`,
   which may exist only there, and a sync removes what Infisical does not have. Check the names:

   ```bash
   gh secret list --repo HeliosPersonal/infrastructure-helios --env production
   ```

   ```bash
   gh secret list --repo HeliosPersonal/infrastructure-helios --env production-destroy
   ```

4. **Remove the repository secrets.** First delete the Infisical sync with the repository scope, or
   it writes them again. Then delete every secret this lists, after comparing it with the
   `production` list above (`GIT_TOKEN` and `CLOUDFLARE_API_TOKEN` are used by no workflow here):

   ```bash
   gh secret list --repo HeliosPersonal/infrastructure-helios
   ```

5. **Install the runner hook** on the node `k3s-01`. Copy `scripts/runner/job-started.sh` from
   reviewed `main` to a root-owned file the runner user cannot write:

   ```bash
   sudo install -D -o root -g root -m 755 job-started.sh /opt/actions-runner-hooks/job-started.sh
   ```

   Add `ACTIONS_RUNNER_HOOK_JOB_STARTED=/opt/actions-runner-hooks/job-started.sh` to the `.env` file
   in the runner's folder and restart the runner service. If the runner user has `sudo` or may write
   that folder, a job can remove the hook: check both. The hook covers this repository,
   `constant-learning` (`main`) and `overflow` (`main`, `development`). Every other job on this
   runner fails, including a manual `overflow` run from another branch.

6. **Try it.** Push a branch `olympus/boundary-probe` from `main` and start `deploy.yml` on it with
   `plan`: every job is skipped. Then start a run of an old commit's workflow the same way (a branch
   at a commit before this change): the runner refuses the job, and no step that reads a secret or
   runs code of the branch runs. Confirm the log shows the refusal, then delete both branches. After
   step 4 run `deploy.yml` with `plan` on `main` and one Olympus release: both succeed.
7. **Apply the rulesets** as in `tests/delivery/live/rulesets/README.md`. The release deploy key
   goes to Infisical and reaches `production` with the other secrets.

Rollback of steps 3 and 4: restore the repository sync. Jobs that name an environment still read
repository secrets. Rollback of step 5: remove the line from `.env` and restart the runner.

## What stays open

- Until the ruleset `olympus-main-merge` is active, the App can merge a Terraform change into `main`.
- A pull request of the App that you merge is applied with every secret. Your review is the control.
- The App can run an old `main` run again, which applies that older reviewed Terraform.
- The App merges into `olympus` `main`, and the automatic release deploys the images built there.
