#!/usr/bin/env bash
set -euo pipefail

python3 - <<'PY_CHECK'
import os
import re
from urllib.parse import urlsplit

url = urlsplit(os.environ.get("OLYMPUS_TEST_DATABASE_URL", ""))
token = os.environ.get("OLYMPUS_TEST_FIXTURE_TOKEN", "")
if url.hostname != "127.0.0.1" or url.path != "/postgres" or not re.fullmatch(r"[a-f0-9]{64}", token):
    raise SystemExit("Expected the disposable Olympus PostgreSQL fixture.")
PY_CHECK
marker="$(psql "$OLYMPUS_TEST_DATABASE_URL" -XAt -v ON_ERROR_STOP=1 -c "
    SELECT shobj_description(oid, 'pg_database') FROM pg_database WHERE datname=current_database();")"
if [[ "$marker" != "olympus-test-fixture:$OLYMPUS_TEST_FIXTURE_TOKEN" ]]; then
    printf '%s\\n' 'Refusing to run Terraform against an unmarked database server.' >&2
    exit 2
fi

root="$(cd -- "$(dirname -- "$0")" && pwd)"
run="$(mktemp -d /tmp/helios-postgres-test.XXXXXXXX)"
printf 'Test directory: %s\n' "$run"
python3 - "$root" "$run" <<'PY'
from pathlib import Path
import re
import sys
source, target = map(Path, sys.argv[1:])
import shutil

for config in source.glob("*.tf"):
    hcl = config.read_text()
    if config.name == "providers.tf":
        hcl, count = re.subn(r'(?ms)^  backend "azurerm" \{.*?^  \}\n', "", hcl)
        assert count == 1
    (target / config.name).write_text(hcl)
shutil.copytree(source / "scripts", target / "scripts")
(target / ".terraform.lock.hcl").write_bytes((source / ".terraform.lock.hcl").read_bytes())
providers = source / ".terraform" / "providers"
if providers.is_dir():
    (target / ".terraform").mkdir()
    (target / ".terraform" / "providers").symlink_to(providers, target_is_directory=True)
PY

export TF_IN_AUTOMATION=1
TF_VAR_port="$(python3 -c 'from urllib.parse import urlsplit; import os; print(urlsplit(os.environ["OLYMPUS_TEST_DATABASE_URL"]).port)')"
TF_VAR_admin_password="$(python3 -c 'from urllib.parse import urlsplit; import os; print(urlsplit(os.environ["OLYMPUS_TEST_DATABASE_URL"]).password)')"
export TF_VAR_port TF_VAR_admin_password
export TF_VAR_role_passwords='{"olympus_migrator":"fixture-role-migrator","olympus_app":"fixture-role-app","olympus_backup":"fixture-role-backup"}'

terraform -chdir="$run" init -input=false -lockfile=readonly -no-color >/dev/null
terraform -chdir="$run" plan -input=false -out=local.tfplan -no-color >"$run/plan.log"
terraform -chdir="$run" show -json local.tfplan >"$run/plan.json"

jq -e '
  (.resource_changes | length) > 0 and
  all(.resource_changes[]; .change.actions == ["create"])
' "$run/plan.json" >/dev/null

terraform -chdir="$run" apply -input=false -no-color local.tfplan >"$run/apply.log"
if rg -q 'fixture-role-' "$run/terraform.tfstate" "$run/plan.json"; then
    printf '%s\n' 'FAIL role credentials present in state or plan' >&2
    exit 1
fi
printf '%s\n' 'PASS create-only plan, apply and password-free state and saved plan'

result="$(psql "$OLYMPUS_TEST_DATABASE_URL" -XAt -v ON_ERROR_STOP=1 -c "
SELECT count(*) = 3 AND bool_and(rolcanlogin AND NOT rolsuper AND NOT rolcreatedb AND NOT rolcreaterole
   AND NOT rolreplication AND NOT rolbypassrls AND rolconfig @> ARRAY['search_path=olympus']
   AND CASE rolname WHEN 'olympus_app' THEN rolconnlimit = 20 AND NOT rolinherit
       WHEN 'olympus_backup' THEN rolconnlimit = 3 AND NOT rolinherit
       WHEN 'olympus_migrator' THEN rolconnlimit = 5 AND rolinherit END)
FROM pg_roles WHERE rolname IN ('olympus_app','olympus_backup','olympus_migrator');")"
test "$result" = t

db_url="$(python3 -c 'from urllib.parse import urlsplit; import os; print(urlsplit(os.environ["OLYMPUS_TEST_DATABASE_URL"])._replace(path="/production_olympus").geturl())')"
result="$(psql "$db_url" -XAt -v ON_ERROR_STOP=1 -c "
SELECT pg_get_userbyid(nspowner) = 'olympus_migrator'
 AND has_schema_privilege('olympus_app','olympus','USAGE')
 AND has_schema_privilege('olympus_backup','olympus','USAGE')
 AND NOT has_schema_privilege('olympus_app','olympus','CREATE')
 AND NOT has_schema_privilege('olympus_app','public','CREATE')
 AND NOT EXISTS (SELECT 1 FROM pg_class WHERE relnamespace = n.oid)
FROM pg_namespace n WHERE nspname = 'olympus';")"
test "$result" = t
settings="$(PGPASSWORD=fixture-role-app psql -h 127.0.0.1 -p "$TF_VAR_port" -U olympus_app -d production_olympus -XAtw -v ON_ERROR_STOP=1 -c "
    SELECT current_setting('statement_timeout'), current_setting('idle_in_transaction_session_timeout'), current_setting('lock_timeout');")"
test "$settings" = '15s|30s|3s'
printf '%s\n' 'PASS roles, connection limits, timeouts, empty schema and DDL isolation'

if terraform -chdir="$run" plan -destroy -input=false -no-color >"$run/destroy.log" 2>&1; then
    printf '%s\n' 'FAIL destruction was allowed' >&2
    exit 1
fi
rg -q 'Instance cannot be destroyed' "$run/destroy.log"
printf '%s\n' 'PASS destroy denied'

terraform -chdir="$run" plan -detailed-exitcode -input=false -no-color >"$run/replan.log"
printf '%s\n' 'PASS repeat plan has no changes'
