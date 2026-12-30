# Keycloak realms' clients, in their own root and state.
# The Keycloak server itself stays in ../keycloak.tf.
terraform {
  required_version = ">= 1.10"

  backend "azurerm" {
    resource_group_name  = "rg-helios-tfstate"
    storage_account_name = "stheliosinfrastate"
    container_name       = "tfstate"
    key                  = "infrastructure-helios-identity.tfstate"
    use_azuread_auth     = true
  }

  required_providers {
    keycloak = {
      source  = "keycloak/keycloak"
      version = "~> 5.12"
    }
  }
}

# The "terraform" service client of realm master. It is created by hand once.
provider "keycloak" {
  url           = var.keycloak_url
  client_id     = "terraform"
  client_secret = var.keycloak_terraform_client_secret
}
