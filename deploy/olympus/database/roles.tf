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
