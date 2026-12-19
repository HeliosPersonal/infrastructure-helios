# openobserve-config

Terraform for the OpenObserve objects that are configuration, not infrastructure: the Telegram alert template, the alert destination and the six production alerts. It has its own state (`openobserve-config.tfstate`) and its own provider (`openobserve/openobserve`), so an OpenObserve that is down or restarting cannot block the cluster apply in `terraform/`.

Decisions behind the content: [ARCH-37 in the Olympus decision record](https://github.com/HeliosPersonal/olympus/blob/main/docs/architecture-decisions.md). All text is English.

## What it manages

| Object | Name |
|--------|------|
| Alert template | `telegram-alert` |
| Alert destination | `telegram-olympus` (the bot token is a sensitive variable) |
| Alerts | `node-disk-low`, `node-memory-low`, `overflow-webapp-logs-missing`, `overflow_webapp_pods_not_ready`, `platform-metrics-missing`, `pod-restart-loop` |

Not managed yet: dashboards, stream settings (retention per stream), pipelines. The global retention is in `terraform/values/openobserve-values.yaml`.

## Run it

This module is **not** part of the deploy workflow. Run it from a machine that can reach the cluster:

```bash
kubectl -n monitoring port-forward svc/openobserve 5080:5080 &
cd terraform/openobserve-config

export TF_VAR_openobserve_username="$(kubectl -n monitoring get secret openobserve-root -o jsonpath='{.data.ZO_ROOT_USER_EMAIL}' | base64 -d)"
export TF_VAR_openobserve_password="$(kubectl -n monitoring get secret openobserve-root -o jsonpath='{.data.ZO_ROOT_USER_PASSWORD}' | base64 -d)"
export TF_VAR_telegram_bot_token="..."   # from BotFather
export TF_VAR_telegram_chat_id="..."

terraform init
terraform plan
```

The backend uses the same Azure storage account as the main state (`ARM_*` variables or `az login`), with the key `openobserve-config.tfstate`.

## First apply (adoption)

The objects exist already; they were created by hand in the OpenObserve UI. `imports.tf` adopts them, so the first `terraform plan` must show `8 to import, 0 to add, 0 to destroy`. The only change it may show is the destination `url`, marked sensitive and reported as unchanged. Compare the plan with the table above. After the first successful apply, delete `imports.tf` in a follow-up pull request.

When the bot token is rotated, set the new value in `TF_VAR_telegram_bot_token` and apply: the destination URL changes and nothing else.

## Verified on 2026-12-19

`terraform validate` is valid and `terraform plan` against the live OpenObserve v1.1.2 (scratch copy with a local state, nothing written) showed `8 to import, 0 to add, 1 to change, 0 to destroy`. The one change is the sensitive destination URL. The template body and the six alerts matched the live objects exactly.

## Why not in the deploy workflow

`.github/workflows` is a protected path and the provider needs the OpenObserve API, which is reachable from the cluster network only (the public host sits behind Cloudflare Access). Wiring it into CI needs an owner decision on how the runner reaches OpenObserve (for example a port-forward step or a service token).
