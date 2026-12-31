# ====================================================================================
# INFISICAL OPERATOR
# ====================================================================================
# The operator reads secrets from Infisical and keeps Kubernetes Secrets equal to them,
# so nobody copies a value by hand. It watches the olympus namespace only and logs in as
# a machine identity that can only read the Infisical project "olympus".
# Without the identity (both variables empty) nothing here is created.
# ====================================================================================

# kubernetes_secret_v1.data_wo is write-only, which needs 1.11.
terraform {
  required_version = ">= 1.11"
}

variable "infisical_client_id" {
  description = "Client ID of the machine identity (GitHub secret INFISICAL_OPERATOR_CLIENT_ID)."
  type        = string
  default     = ""
  sensitive   = true
}

variable "infisical_client_secret" {
  description = "Client secret of the machine identity (GitHub secret INFISICAL_OPERATOR_CLIENT_SECRET)."
  type        = string
  default     = ""
  sensitive   = true
}

locals {
  infisical_sync = var.olympus_enabled && nonsensitive(var.infisical_client_id != "" && var.infisical_client_secret != "")
}

resource "helm_release" "infisical_operator" {
  count = local.infisical_sync ? 1 : 0

  name             = "infisical-operator"
  repository       = "https://dl.cloudsmith.io/public/infisical/helm-charts/helm/charts/"
  chart            = "secrets-operator"
  version          = "v0.11.23"
  namespace        = "infisical-operator"
  create_namespace = true
  atomic           = true

  values = [yamlencode({
    scopedRBAC         = true
    scopedNamespaces   = [kubernetes_namespace_v1.olympus[0].metadata[0].name]
    namespaceIsolation = true
  })]
}

# The values are write-only, so they stay out of the state.
resource "kubernetes_secret_v1" "infisical_identity" {
  count = local.infisical_sync ? 1 : 0

  metadata {
    name      = "infisical-identity"
    namespace = kubernetes_namespace_v1.olympus[0].metadata[0].name
  }

  data_wo = {
    clientId     = var.infisical_client_id
    clientSecret = var.infisical_client_secret
  }
  # Changes with the values, so a rotated secret is written again.
  data_wo_revision = nonsensitive(parseint(substr(sha256("${var.infisical_client_id}:${var.infisical_client_secret}"), 0, 7), 16))
}

# A local chart, because kubernetes_manifest needs the CRDs to exist already at plan time.
# Bump the chart version after a template change, or Terraform does not see it.
resource "helm_release" "infisical_sync" {
  count = local.infisical_sync ? 1 : 0

  name      = "infisical-sync"
  chart     = "${path.module}/charts/infisical-sync"
  namespace = kubernetes_namespace_v1.olympus[0].metadata[0].name

  depends_on = [helm_release.infisical_operator, kubernetes_secret_v1.infisical_identity]
}
