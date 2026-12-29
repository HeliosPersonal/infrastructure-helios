#!/usr/bin/env bash
set -euo pipefail

exec psql -Xwq -v ON_ERROR_STOP=1 -c "ALTER ROLE olympus_app SET lock_timeout = '3s'"
