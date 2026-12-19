terraform {
  required_version = ">= 1.10"

  # Own state, separate from the main infrastructure state. A failing or
  # unreachable OpenObserve must never block the cluster apply.
  backend "azurerm" {
    resource_group_name  = "rg-helios-tfstate"
    storage_account_name = "stheliosinfrastate"
    container_name       = "tfstate"
    key                  = "openobserve-config.tfstate"
    use_azuread_auth     = true
  }

  required_providers {
    openobserve = {
      source  = "openobserve/openobserve"
      version = "~> 1.11"
    }
  }
}

provider "openobserve" {
  endpoint = var.openobserve_endpoint
  org_id   = var.openobserve_org
  username = var.openobserve_username
  password = var.openobserve_password
}
