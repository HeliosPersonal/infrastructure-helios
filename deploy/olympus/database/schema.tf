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
