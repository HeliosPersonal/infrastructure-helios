# openobserve-config

Terraform for the OpenObserve objects that are configuration, not infrastructure: the Telegram alert template, the alert destination and the ten production alerts. It has its own state (`openobserve-config.tfstate`) and its own provider (`openobserve/openobserve`), so an OpenObserve that is down or restarting cannot block the cluster apply in `terraform/`.

Decisions behind the content: [ARCH-37 in the Olympus decision record](https://github.com/HeliosPersonal/olympus/blob/main/docs/architecture-decisions.md). All text is English.

Olympus alerts are separate, in `olympus.tf`: thirteen rules on the same destination, created only with `olympus_alerts_enabled=true` (`TF_VAR_olympus_alerts_enabled`), after Olympus exports metrics. Twelve use Olympus metrics; `OlympusBackupNotSucceeding` uses kube-state-metrics, so create it after the first successful backup Job.

## What it manages

| Object | Name |
|--------|------|
| Alert template | `telegram-alert` |
| Alert destination | `telegram-olympus` (the bot token is a sensitive variable) |
| Alerts | `node-disk-low`, `node-memory-low`, `overflow-webapp-logs-missing`, `overflow_webapp_pods_not_ready`, `platform-metrics-missing`, `pod-restart-loop`, `openobserve-ingestion-errors`, `postgres-down`, `alloy-export-failing`, `alloy-dropping-data` |

Also managed: the three dashboards (`dashboards/*.json`, the UI export format, schema v8) and the retention of the `default` logs stream (30 days) and `default` traces stream (7 days). Metrics streams use the global retention in `terraform/values/openobserve-values.yaml` (7 days). Not managed yet: pipelines.

To change a dashboard, edit it in the UI, export the JSON, drop the `dashboardId` key and replace the file in `dashboards/`; then `./tf.sh plan`. A UI edit that is not exported is overwritten by the next apply.

## Secrets

Every secret comes from Infisical (project `infra-production`, environment `prod`). Nothing is typed, exported by hand or kept on disk, and the module has no default for any secret.

| Infisical path | Secret | Used for |
|----------------|--------|----------|
| `/` | `OPENOBSERVE_ROOT_USER_EMAIL`, `OPENOBSERVE_ROOT_USER_PASSWORD` | provider login (the same secrets the main module already uses) |
| `/openobserve-config` | `TELEGRAM_BOT_TOKEN` | the Telegram destination |
| `/openobserve-config` | `TELEGRAM_CHAT_ID` | the chat that receives the alerts |

One-time setup: the folder `/openobserve-config` and both Telegram secrets exist in `infra-production`, environment `prod`. `TELEGRAM_CHAT_ID` holds the chat id of the live template. `TELEGRAM_BOT_TOKEN` holds a placeholder, and the module refuses to plan or apply until the owner pastes the real token there (a `validation` on the variable). The owner enters the token; no agent or script does. The folder keeps the Telegram secrets out of the root path, which Infisical mirrors to the GitHub secrets of this repository; this module does not run in CI, so GitHub does not need them. The mirror also deletes GitHub secrets that are not in Infisical, so compare the names before adding anything to the root path.

## Run it

This module is **not** part of the deploy workflow. Install the Infisical CLI and log in once (`infisical login`), then run it from a machine that reaches the cluster. The project is on the Infisical EU cloud, which `tf.sh` selects through `INFISICAL_DOMAIN` (default `https://eu.infisical.com`):

```bash
cd terraform/openobserve-config
./tf.sh init
./tf.sh plan
```

`tf.sh` opens the port-forward to `svc/openobserve` itself when none is listening and closes it afterwards, reads the four secrets with one `infisical run` (`--path /` and `--path /openobserve-config`), maps them to the `TF_VAR_*` variables of the module and runs `terraform` with your arguments. It prints no value and names the missing key when a secret is absent.

The backend uses the same Azure storage account as the main state, with the key `openobserve-config.tfstate`. It authenticates with `az login` or with the `ARM_*` variables. The `ARM_*` secrets are in Infisical at `/`, so when `az` is logged into another subscription, run the wrapper under the outer `infisical run` and Terraform picks them up from the environment:

```bash
export INFISICAL_DOMAIN=https://eu.infisical.com
infisical run --silent --projectId 6bd6e8d0-f0b3-4ab9-bb0c-99d96e5b2e22 --env prod --path / -- ./tf.sh plan
```

Rotating the bot token: create the new token in BotFather, replace `TELEGRAM_BOT_TOKEN` in Infisical, run `./tf.sh apply`. The destination URL changes and nothing else. The destination URL is part of the state (sensitive), like the other secrets in the main state.

## History

The objects were created by hand in the OpenObserve UI and adopted on 2026-12-19 with `import` blocks: `8 imported, 0 added, 1 changed, 0 destroyed` (the one change was the destination URL, which carries the rotated bot token), and the plan after the apply showed `No changes`. The import blocks (`imports.tf`) were removed afterwards. Before the first apply the plan was also checked read-only against the live OpenObserve v1.1.2.

Rotating the bot token: create the new token in BotFather, replace `TELEGRAM_BOT_TOKEN` in Infisical (path `/openobserve-config`), run `./tf.sh apply`. The destination URL changes and nothing else. A cheap check afterwards is to trigger one alert (for example `pod-restart-loop`) and see the message in Telegram.

## Why not in the deploy workflow

`.github/workflows` is a protected path and the provider needs the OpenObserve API, which is reachable from the cluster network only (the public host sits behind Cloudflare Access). Wiring it into CI needs an owner decision on how the runner reaches OpenObserve (for example a port-forward step or a service token).
