resource "postgresql_database" "olympus" {
  name  = "production_olympus"
  owner = postgresql_role.olympus["olympus_migrator"].name

  lifecycle {
    prevent_destroy = true
  }
}
