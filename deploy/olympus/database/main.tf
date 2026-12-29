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

variable "port" {
  description = "Loopback port forwarded to the PostgreSQL instance."
  type        = number
  ephemeral   = true
}

variable "admin_password" {
  description = "PostgreSQL administrator password."
  type        = string
  sensitive   = true
  ephemeral   = true
}

variable "role_passwords" {
  description = "Olympus role passwords sourced from Infisical."
  type = object({
    olympus_migrator = string
    olympus_app      = string
    olympus_backup   = string
  })
  sensitive = true
  ephemeral = true
}

variable "role_password_versions" {
  description = "Increase a role's version when rotating its Infisical password."
  type = object({
    olympus_migrator = string
    olympus_app      = string
    olympus_backup   = string
  })
  default = {
    olympus_migrator = "1"
    olympus_app      = "1"
    olympus_backup   = "1"
  }
}

locals {
  role_connection_limits = {
    olympus_migrator = 5
    olympus_app      = 20
    olympus_backup   = 3
  }
}

resource "postgresql_role" "olympus" {
  for_each = local.role_connection_limits

  name                                = each.key
  login                               = true
  inherit                             = each.key == "olympus_migrator"
  connection_limit                    = each.value
  search_path                         = ["olympus"]
  roles                               = []
  password_wo                         = var.role_passwords[each.key]
  password_wo_version                 = var.role_password_versions[each.key]
  statement_timeout                   = each.key == "olympus_app" ? 15000 : null
  idle_in_transaction_session_timeout = each.key == "olympus_app" ? 30000 : null

  lifecycle {
    prevent_destroy = true
  }
}

resource "postgresql_database" "olympus" {
  name  = "production_olympus"
  owner = postgresql_role.olympus["olympus_migrator"].name

  lifecycle {
    prevent_destroy = true
  }
}

resource "postgresql_grant" "database_public" {
  database    = postgresql_database.olympus.name
  role        = "public"
  object_type = "database"
  privileges  = []
}

# PostgreSQL updates the database ACL in a single catalog tuple.
# Serialize grants to avoid concurrent updates of that tuple.
resource "postgresql_grant" "database_migrator" {
  database    = postgresql_database.olympus.name
  role        = postgresql_role.olympus["olympus_migrator"].name
  object_type = "database"
  privileges  = ["CONNECT"]

  depends_on = [postgresql_grant.database_public]
}

resource "postgresql_grant" "database_app" {
  database    = postgresql_database.olympus.name
  role        = postgresql_role.olympus["olympus_app"].name
  object_type = "database"
  privileges  = ["CONNECT"]

  depends_on = [postgresql_grant.database_migrator]
}

resource "postgresql_grant" "database_backup" {
  database    = postgresql_database.olympus.name
  role        = postgresql_role.olympus["olympus_backup"].name
  object_type = "database"
  privileges  = ["CONNECT"]

  depends_on = [postgresql_grant.database_app]
}

resource "postgresql_schema" "olympus" {
  database      = postgresql_database.olympus.name
  name          = "olympus"
  owner         = postgresql_role.olympus["olympus_migrator"].name
  if_not_exists = false

  policy {
    role  = postgresql_role.olympus["olympus_app"].name
    usage = true
  }

  policy {
    role  = postgresql_role.olympus["olympus_backup"].name
    usage = true
  }

  lifecycle {
    prevent_destroy = true
  }
}

resource "postgresql_grant" "public_schema" {
  database    = postgresql_database.olympus.name
  schema      = "public"
  role        = "public"
  object_type = "schema"
  privileges  = ["USAGE"]
}

# The PostgreSQL provider exposes statement and idle transaction timeouts,
# but does not manage lock_timeout.
resource "terraform_data" "app_lock_timeout" {
  triggers_replace = [postgresql_role.olympus["olympus_app"].id, "3s"]

  provisioner "local-exec" {
    quiet   = true
    command = "psql -Xwq -v ON_ERROR_STOP=1 -c \"ALTER ROLE olympus_app SET lock_timeout = '3s'\""
    environment = {
      PGHOST     = "127.0.0.1"
      PGPORT     = tostring(var.port)
      PGDATABASE = "postgres"
      PGUSER     = "postgres"
      PGPASSWORD = var.admin_password
      PGSSLMODE  = "disable"
    }
  }
}
