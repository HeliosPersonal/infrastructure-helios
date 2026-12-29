# Olympus PostgreSQL bootstrap

This Terraform root manages the `production_olympus` database, its three login roles, the empty
`olympus` schema and their database and schema privileges. It assumes the shared PostgreSQL
release already exists. The normal Olympus backup and migration gate owns the application tables.

The Azure backend uses `tfstate/olympus-postgresql.tfstate`. The Helios Terraform root retains
`tfstate/infrastructure-helios.tfstate`. Keep both operations serialized when a Helios
deployment can restart PostgreSQL. Database, schema and roles have destroy protection
while their resource declarations remain in configuration.

## Operation

Apply a reviewed plan from a reviewed revision. Before the first apply, verify the T12
state backup, PostgreSQL capacity, and that the database and roles are absent. Route the
connection through an authorized loopback port-forward. The PostgreSQL host is fixed to
`127.0.0.1`; the port and PostgreSQL administrator password are ephemeral Terraform inputs.
Supply the three passwords from the reviewed Infisical keys as `TF_VAR_role_passwords`.
Use the same secret versions for both plan and apply. The roles use the provider's
write-only password field. For a planned password rotation, increment the matching
`role_password_versions` entry along with the Infisical value.

The initial plan must contain only creates. Keep the saved plan outside the repository and
out of public artifacts. After apply, verify the effective timeouts by logging in as
`olympus_app` and compare the Constant Learning baseline from T12 R0. Check the three
roles' privileges on existing databases before activating Olympus. Back up the empty
Olympus schema and run the ordinary migration gate in the separately approved T12 phase.

The provider manages the statement and idle transaction timeouts. A Terraform creation
provisioner sets the app role's lock timeout once. Every post-apply check must verify
`SHOW lock_timeout` as `olympus_app`. If it drifts, reconcile with a separately reviewed
repair before activation. A Terraform no-change plan alone cannot confirm that setting
or detect password drift.

## Fixture validation

From the Olympus checkout, run the disposable PostgreSQL fixture wrapper with this
root's `test.sh` as its command. The script requires the fixture marker and uses local
Terraform state. It checks creation, roles and grants, an empty schema, effective
timeouts, password omission from plan and state, repeat-plan stability, and destroy protection.
