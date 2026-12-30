# Keycloak clients

Terraform root for the clients added to the shared Keycloak (realms `master`, `olympus`,
`overflow`, `overflow-staging`). State key: `infrastructure-helios-identity.tfstate`.
The server itself is in `../terraform/keycloak.tf`. Realms, users and identity providers
are not managed here yet.

## How it runs

`.github/workflows/identity.yml` plans on pull requests and applies on `main` after the
`production` approval. It reaches Keycloak through a `kubectl port-forward`.

## Access

The provider logs in as the service client `terraform` of realm `master`. That client is
created by hand, once: client authentication and service accounts on, no login flows,
realm role `admin`, default client scope `kc-admin-api` (Keycloak 26.8 refuses the Admin
API without it). Its secret is the Infisical key `KEYCLOAK_TERRAFORM_CLIENT_SECRET`.

## Secrets

No client secret is set here, so Keycloak keeps the ones it has. They are still written to
the Terraform state.

## Stop managing an object

A deleted client gets a new secret when it is created again, so the workflow refuses any
plan that destroys. To drop an object from Terraform and keep it in Keycloak, replace its
resource block with:

```hcl
removed {
  from = keycloak_openid_client.example
  lifecycle {
    destroy = false
  }
}
```

After rotating a client secret, run the plan again instead of applying an older one.
