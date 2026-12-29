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

resource "postgresql_grant" "public_schema" {
  database    = postgresql_database.olympus.name
  schema      = "public"
  role        = "public"
  object_type = "schema"
  privileges  = ["USAGE"]
}
