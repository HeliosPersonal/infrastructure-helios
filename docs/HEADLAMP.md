# Headlamp login

Headlamp is available at https://k8s.devoverflow.org. Use **Sign In** to
authenticate with Keycloak's `master` realm as `kc-admin`, using the existing
Keycloak password. The token login field accepts Kubernetes bearer tokens,
not usernames and passwords.

## Cluster authentication

Run on the k3s server as root (requires Bash and Python 3):

```bash
sudo bash scripts/configure-k3s-oidc.sh
sudo systemctl restart k3s
```

The script writes `/etc/rancher/k3s/config.yaml.d/90-headlamp-oidc.yaml`
without replacing unrelated API server arguments. The configuration uses:

- Issuer: `https://keycloak.devoverflow.org/realms/master`
- Client/audience: `headlamp`
- Username claim: `preferred_username`, prefixed with `keycloak:`
- Group claim: `groups`, without a prefix

`kc-admin` is therefore authenticated as `keycloak:kc-admin`. An email address
is not required for this mapping. The existing `headlamp-oidc-admins`
ClusterRoleBinding grants `cluster-admin` to the Keycloak group
`headlamp-admins`. Keycloak administration roles alone do not grant Kubernetes
access. Do not make this group a default group for all realm users.

Headlamp's OIDC client secret must match the `headlamp` client in the same
realm. Its callback is `https://k8s.devoverflow.org/oidc-callback`.

Kubernetes 1.34 initializes OIDC discovery asynchronously, so Keycloak can run
inside this cluster. Login becomes available after Keycloak is reachable.
The node must resolve the public issuer hostname and trust its TLS certificate.

## Verification and rollback

```bash
kubectl get --raw /readyz
kubectl auth can-i list nodes --as=keycloak:kc-admin \
  --as-group=headlamp-admins --as-group=system:authenticated
```

The impersonation check verifies RBAC, not the user's password or OIDC token.
Complete verification by signing into Headlamp and opening Nodes or Pods.

If the drop-in was newly created, remove only that file and restart k3s to
revert. If it already existed, restore the exact timestamped backup created
by the script instead, then restart k3s.
