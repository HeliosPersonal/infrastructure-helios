# Azure Terraform State Backend

Terraform state lives in Azure Blob Storage, outside the cluster, so Terraform works even when the cluster is down. The backend block is in `terraform/provider.tf`.

## Resources

| Resource | Name |
|----------|------|
| Resource group | `rg-helios-tfstate` |
| Storage account | `stheliosinfrastate` (blob versioning enabled) |
| Container | `tfstate` |
| State blob | `infrastructure-helios.tfstate` (blob lease is the state lock) |
| Service principal | `sp-helios-terraform-ci` (Storage Blob Data Owner, scoped to the storage account) |

Blob versioning keeps previous state versions. It is not a substitute for an explicit backup before risky changes (see README "Upgrading").

## Authentication

| Context | Method |
|---------|--------|
| Local | `ARM_*` env vars, set from a shell config kept outside the repo |
| GitHub Actions | `ARM_*` from GitHub Secrets |

Required: `ARM_CLIENT_ID`, `ARM_CLIENT_SECRET`, `ARM_TENANT_ID`, `ARM_SUBSCRIPTION_ID`.

`use_azuread_auth = true` is set in `provider.tf`, so no storage account key is needed. The service principal's blob role is enough. The client secret expiry date is tracked in [GITHUB_SECRETS.md](GITHUB_SECRETS.md).

## State Recovery

Restore an earlier version in the Azure portal: storage account → Containers → `tfstate` → `infrastructure-helios.tfstate` → Versions → Promote.

From the CLI:
```bash
terraform state pull > terraform.tfstate.backup     # save the current state first
terraform state push fixed.tfstate                  # push a corrected state
```
