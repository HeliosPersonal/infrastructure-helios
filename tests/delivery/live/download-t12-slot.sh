#!/usr/bin/env bash
# Owner-only GET of the exact slot and set named by the successful scheduled Job.
set +x
set -euo pipefail
umask 077
here=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
# shellcheck source-path=SCRIPTDIR
# shellcheck source=lib.sh
source "$here/lib.sh"
if [[ ( $# != 4 && $# != 5 ) || "$2" != slot-[012] || ! "$3" =~ ^[0-9]{8}T[0-9]{6}Z$ ||
      ( $# == 5 && "$5" != bootstrap ) ]]; then
    printf 'usage: %s SAS_URL_FILE slot-N SET_ID NEW_DIRECTORY [bootstrap]\n' "$0" >&2
    exit 2
fi
sas=$(<"$1")
slot=$2
set_id=$3
output=$4
kind=${5:-scheduled}
endpoint=${sas%%\?*}
query=${sas#*\?}
# Disallow curl-config syntax, controls and arbitrary hosts before using the SAS.
if [[ ! "$endpoint" =~ ^https://[a-z0-9]+\.blob\.core\.windows\.net/[a-z0-9-]+$ ||
      "$query" == "$sas" || ! "$query" =~ ^[A-Za-z0-9%_~.:=+\&/,\;-]+$ ]]; then
    printf 'invalid Azure container SAS input\n' >&2
    exit 2
fi
mkdir -- "$output"
verified=false
cleanup() {
    if [[ "$verified" == false ]]; then
        python3 - "$output" <<'PY'
import sys
from pathlib import Path
root = Path(sys.argv[1])
for name in ('manifest.json', 'manifest.again', 'db.dump.age', 'artifacts.tar.age'):
    path = root / name
    if path.exists():
        path.unlink()
root.rmdir()
PY
    fi
}
trap cleanup EXIT

fetch_blob() {
    printf 'url = "%s/%s/%s?%s"\n' "$endpoint" "$slot" "$1" "$query" |
        curl -q --config - --proto '=https' --globoff --silent --fail --connect-timeout 10 \
            --max-time 1800 --output "$output/$2" 2>/dev/null
}
fetch_blob manifest.json manifest.json
jq -e --arg set_id "$set_id" --arg kind "$kind" '
  .set_id == $set_id and .schema_version == 1 and (.schema_version_max | type == "number") and
  (if $kind == "bootstrap" then .schema_version_max == 0 else .schema_version_max > 0 end) and
  (.verified_at | type == "string" and length > 0) and .encryption == "age"' "$output/manifest.json" >/dev/null
fetch_blob db.dump.age db.dump.age
fetch_blob artifacts.tar.age artifacts.tar.age
fetch_blob manifest.json manifest.again
cmp -s "$output/manifest.json" "$output/manifest.again"
verified_set_files "$output"
unlink "$output/manifest.again"
verified=true
printf 'verified Azure copy %s %s\n' "$set_id" "$slot"
