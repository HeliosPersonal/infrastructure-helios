terraform {
  required_version = ">= 1.11"

  required_providers {
    postgresql = {
      source  = "cyrilgdn/postgresql"
      version = "1.27.0"
    }
  }

  backend "azurerm" {
    resource_group_name  = "rg-helios-tfstate"
    storage_account_name = "stheliosinfrastate"
    container_name       = "tfstate"
    key                  = "olympus-postgresql.tfstate"
    use_azuread_auth     = true
  }
}

provider "postgresql" {
  host            = "127.0.0.1"
  port            = var.port
  database        = "postgres"
  username        = "postgres"
  password        = var.admin_password
  sslmode         = "disable"
  connect_timeout = 10
}
