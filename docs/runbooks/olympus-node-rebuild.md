# Olympus node rebuild

Rebuild the single K3s server `10.12.15.60` (kubectl context `helios`) after its loss, and restore Olympus. There is no agent node (ARCH-29). This runbook is a documented walk-through: it has not been executed, because there is no spare server. The times are budgets, not measurements, except the Olympus restore once the T14 drill has measured it.

## Budget

| Step | Budget |
| --- | --- |
| 1. Reinstall the OS and K3s at the pinned version | 60 min |
| 2. Restore Terraform state access | 15 min |
| 3. Apply the Helios Terraform root (all Helm releases and Olympus) | 60 min |
| 4. Restore Olympus from the backup set | 60 min |
| 5. Verify | 15 min |
| Total | 210 min |

The total is 30 min under the 240 min RTO of ARCH-31. The measured Olympus restore must be at most 60 min. Above that the result is a no-go until the owner accepts the longer time or re-plans the budget; it is not recomputed against the 240 min.

## Backup location and accepted risk

T14 records this risk of ARCH-31 as decided before 2026-12-30:

> Until the copy moves off the node, a node loss can lose Olympus state: this is an accepted risk for the PoC.

The owner amended ARCH-31 on 2026-12-30: the durable backup is now in Azure Blob (three slots, verified after upload), and the local backup volume only stages the set. After a server loss, restore from Azure. State written after the last verified copy is lost (RPO 24 hours). The quoted risk still applies if no verified Azure copy exists.

## Needed from outside the server

Keep these off the server; without them the rebuild stops.

- `ARM_*` credentials for the Terraform state backend.
- The gitignored `terraform.tfvars` and `terraform.secret.tfvars`.
- The container SAS URL of the backup (or a new one) and the private age identity.
- The Infisical secrets that the deployments read, and access to GitHub and Cloudflare.
- The K3s version that ran before the loss. `terraform/` does not pin it; the [README "Upgrading"](../../README.md#upgrading) names the 1.34 line. Record the exact `kubectl version` output with each backup or upgrade.

## 1. Reinstall the OS and K3s (60 min)

1. Install the server OS with the address `10.12.15.60`.
2. Install K3s at the recorded version with the official installer (`INSTALL_K3S_VERSION=<recorded version>`). Do not take the latest channel.
3. Restore the server settings: the kubelet `podPidsLimit` of 2048 (checked by the T12 `node` phase), and OIDC for Headlamp with `sudo scripts/configure-k3s-oidc.sh`, then `sudo systemctl restart k3s`.
4. Copy the new kubeconfig to the owner's workstation as context `helios`, and to the self-hosted runner. The certificates are new, so old kubeconfigs no longer work.

## 2. Restore Terraform state access (15 min)

State is in Azure Blob, outside the cluster: see [AZURE_TFSTATE_BACKEND](../AZURE_TFSTATE_BACKEND.md). Set the `ARM_*` variables, run `terraform init` in `terraform/`, and save a copy with `terraform state pull` before any change.

## 3. Apply the Helios Terraform root (60 min)

1. Write the stage 1 plan to a private file (a plan file holds secret values). The cluster is empty, so the plan creates the resources again. Review it, including that no Azure or other off-cluster object is destroyed.

```bash
umask 077
plan=$(mktemp -d)/olympus.tfplan
terraform -chdir=terraform plan -var-file=terraform.secret.tfvars -var=olympus_control_plane_enabled=false -var=olympus_backup_suspended=true -out="$plan"
```

2. This is stage 1 of the [T12 rollout](../../tests/delivery/live/rollout/README.md): both Deployments at 0 replicas and the backup CronJob suspended, so that nothing writes before the restore. The `-var` flags override `olympus.auto.tfvars.json`; check the effective plan.
3. Only after the owner approves the plan, apply that saved file and delete it.

```bash
terraform -chdir=terraform apply "$plan"
rm -- "$plan"
```

   Shared services (`infra-production` PostgreSQL, RabbitMQ, Keycloak) start empty; restoring the other applications' data is outside this runbook.
4. Bring back the `cloudflare-origin` TLS Secret, the release identity kubeconfig (`CL_RELEASE_KUBECONFIG`) and Constant Learning's own deployment.

## 4. Restore Olympus from the backup set (60 min)

The order matters: the dump creates the `olympus` schema itself, so the database must be empty when it is restored. The grants script runs afterwards.

1. Keep the backup CronJob suspended. Read `set_id` of all three Azure slots from their `slot-N/manifest.json` and take the newest. `SAS_URL_FILE` is an owner-only file with the container SAS URL; the URL stays out of the command line.

```bash
sas=$(<"$SAS_URL_FILE")
for slot in slot-0 slot-1 slot-2; do
  printf 'url = "%s/%s/manifest.json?%s"\n' "${sas%%\?*}" "$slot" "${sas#*\?}" |
    curl -q --config - --silent --fail | jq -r --arg slot "$slot" '"\($slot) \(.set_id)"'
done
```

2. Download the three slots, each into its own new directory, with `tests/delivery/live/download-t12-slot.sh SAS_URL_FILE slot-N SET_ID NEW_DIRECTORY` (`SET_ID` as read above). It verifies both encrypted files against `db_dump.sha256` and `artifacts.sha256` of the manifest. Use the newest verified set.
3. Create the roles on the fresh PostgreSQL. Send `\set migrator_pw ...`, `\set app_pw ...` and `\set backup_pw ...` on standard input before these statements, with the passwords the deployment Secrets hold, and keep psql echo and shell tracing off (`psql -X -v ON_ERROR_STOP=1 -f -` over the admin profile).

```sql
CREATE ROLE olympus_migrator LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE CONNECTION LIMIT 5 PASSWORD :'migrator_pw';
CREATE ROLE olympus_app LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOINHERIT CONNECTION LIMIT 20 PASSWORD :'app_pw';
CREATE ROLE olympus_backup LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOINHERIT CONNECTION LIMIT 3 PASSWORD :'backup_pw';
```

4. Create the empty database.

```sql
CREATE DATABASE production_olympus OWNER olympus_migrator;
```

5. From the Olympus checkout, run `deploy/docker/backup/restore.sh <set_dir> <admin_database_url> <artifact_root>` with `OLYMPUS_BACKUP_AGE_IDENTITY` set, an admin URL of `production_olympus` without a password, and an empty artifact directory. It restores with `pg_restore --exit-on-error` and prints the restored artifact rows and files.
6. Run `tests/delivery/live/sql/olympus-bootstrap.sql` with the same three `\set` lines. It keeps the existing roles and database and applies the role settings and grants.
7. If the Olympus release has newer migrations than the set, run its migration Job. Copy the restored `objects/` directory to the `olympus-artifacts` volume.
8. Check the result: every row of `olympus.artifact` has its file (a missing file is allowed only for an expired transcript or bundle), and the latest audit checkpoint verifies. Source row counts are taken when the set is made: run the counts query on the source database at that time and keep the result with the set. Without them, after a server loss there is nothing to compare with; record the restored counts from `tests/delivery/live/sql/olympus-counts.sql`.

## 5. Verify (15 min)

1. Enable the control plane (stage 2) with the backup CronJob still suspended. Write the plan to a private file, apply the saved file only after the owner approves it, and delete it.

```bash
umask 077
plan=$(mktemp -d)/olympus.tfplan
terraform -chdir=terraform plan -var-file=terraform.secret.tfvars -var=olympus_control_plane_enabled=true -var=olympus_backup_suspended=true -out="$plan"
```

```bash
terraform -chdir=terraform apply "$plan"
rm -- "$plan"
```

2. Check `kubectl --context helios -n olympus get deploy`, the API health, the portal and the webhook hosts, and `https://constant-learning.devoverflow.org/api/telegram/health`.
3. Run `tests/delivery/live/t14-verify.sh identity` and `scope` again: the release identity and its kubeconfig are new.
4. Resume the backup CronJob only after a verified backup, as a separate reviewed change with its own saved and approved plan.

## Timed restore drill (A3)

With approval "A3: time the restore drill", run the [T12 restore drill](../../tests/delivery/live/T12.md) (scratch Pod, decrypt, `pg_restore --exit-on-error`, artifact copy, count and checksum comparison) on the newest backup set. Save the start and end as Unix seconds in `$T14_INPUT_DIR/T0` and `T1`, and the row counts from `sql/olympus-counts.sql` of the source database, taken when the set is made, and of the restored database, as `counts_before.tsv` and `counts_restored.tsv` (they must be equal), then run `tests/delivery/live/t14-verify.sh restore` (limit 3600 s).

| Date (UTC) | Set ID | `T0` to `T1` |
| --- | --- | --- |
| Not timed yet | | |
