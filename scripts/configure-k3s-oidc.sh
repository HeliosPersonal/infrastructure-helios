#!/bin/bash
# Configure Headlamp/Keycloak OIDC on the k3s server (run as root).
# Writes a dedicated drop-in; does not restart k3s.
# Requires bash, Python 3, and k3s configuration drop-in support.
# Kubernetes initializes issuer discovery asynchronously, so an in-cluster
# Keycloak may become available after the API server starts.
set -euo pipefail

KEYCLOAK_URL="${1:-https://keycloak.devoverflow.org}"
REALM="${2:-master}"
CLIENT_ID="${3:-headlamp}"
USERNAME_CLAIM="${4:-preferred_username}"
CONFIG_FILE="${K3S_CONFIG_FILE:-/etc/rancher/k3s/config.yaml}"
DROP_IN="${CONFIG_FILE}.d/90-headlamp-oidc.yaml"

if [ "$EUID" -ne 0 ]; then
    echo "Run this script as root on the k3s server." >&2
    exit 1
fi

# Do not introduce conflicting authenticators or overwrite unrelated settings.
shopt -s nullglob
for file in "$CONFIG_FILE" "${CONFIG_FILE}.d/"*.yaml; do
    if [ "$file" != "$DROP_IN" ] && [ -f "$file" ] &&
       grep -Eq '^[[:space:]]*[^#].*(oidc-|authentication-config)' "$file"; then
        echo "Existing OIDC/authentication configuration in $file; reconcile it first." >&2
        exit 1
    fi
done

mkdir -p "${CONFIG_FILE}.d"
if [ -f "$DROP_IN" ]; then
    cp -p "$DROP_IN" "${DROP_IN}.bak.$(date +%s)"
fi

# JSON is valid YAML and safely quotes values passed as script arguments.
python3 - "$DROP_IN" "${KEYCLOAK_URL%/}/realms/${REALM}" "$CLIENT_ID" "$USERNAME_CLAIM" <<'PY'
import json
import os
import sys
import tempfile

path, issuer, client_id, username_claim = sys.argv[1:]
if not issuer.startswith("https://"):
    raise SystemExit("OIDC issuer must use HTTPS")
args = [
    f"oidc-issuer-url={issuer}",
    f"oidc-client-id={client_id}",
    f"oidc-username-claim={username_claim}",
    "oidc-username-prefix=keycloak:",
    "oidc-groups-claim=groups",
]
fd, temporary = tempfile.mkstemp(dir=os.path.dirname(path), suffix=".tmp")
try:
    with os.fdopen(fd, "w") as stream:
        json.dump({"kube-apiserver-arg+": args}, stream, indent=2)
        stream.write("\n")
    os.replace(temporary, path)
finally:
    if os.path.exists(temporary):
        os.unlink(temporary)
PY

echo "Configured OIDC in $DROP_IN"
echo "Issuer: ${KEYCLOAK_URL%/}/realms/${REALM}; client: $CLIENT_ID"
echo "Username: keycloak:<${USERNAME_CLAIM}>; RBAC group: headlamp-admins"
echo "Restart to apply: sudo systemctl restart k3s"
echo "Rollback: restore the exact backup, or remove only $DROP_IN if newly created; restart k3s."
