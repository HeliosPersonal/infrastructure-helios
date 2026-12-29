# The PostgreSQL provider exposes statement and idle transaction timeouts,
# but does not manage lock_timeout.
resource "terraform_data" "app_lock_timeout" {
  triggers_replace = [postgresql_role.olympus["olympus_app"].id, "3s"]

  provisioner "local-exec" {
    quiet       = true
    working_dir = path.module
    command     = "bash scripts/set-app-lock-timeout.sh"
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
