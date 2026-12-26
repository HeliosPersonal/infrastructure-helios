# Release identity for the Olympus deploy route of Constant Learning.
# No root configuration calls this module yet. Activating it is an owner step:
#   module "constant_learning_release" { source = "../deploy/olympus/identity" }

terraform {
  required_version = ">= 1.10"

  required_providers {
    kubernetes = {
      source  = "hashicorp/kubernetes"
      version = "~> 3.6"
    }
  }
}

resource "kubernetes_service_account_v1" "constant_learning_release" {
  metadata {
    name      = "constant-learning-release"
    namespace = "apps-production"
    labels = {
      "app.kubernetes.io/managed-by" = "helios-olympus-release"
    }
  }

  automount_service_account_token = false
}

resource "kubernetes_secret_v1" "constant_learning_release_token" {
  metadata {
    name      = "constant-learning-release-token"
    namespace = "apps-production"
    labels = {
      "app.kubernetes.io/managed-by" = "helios-olympus-release"
    }
    annotations = {
      "kubernetes.io/service-account.name" = kubernetes_service_account_v1.constant_learning_release.metadata[0].name
    }
  }

  type = "kubernetes.io/service-account-token"
}

resource "kubernetes_role_v1" "constant_learning_release" {
  metadata {
    name      = "constant-learning-release"
    namespace = "apps-production"
    labels = {
      "app.kubernetes.io/managed-by" = "helios-olympus-release"
    }
  }

  dynamic "rule" {
    for_each = jsondecode(file("${path.module}/../../targets/constant-learning-release-role.json"))

    content {
      api_groups     = rule.value.apiGroups
      resources      = rule.value.resources
      resource_names = rule.value.resourceNames
      verbs          = rule.value.verbs
    }
  }
}

resource "kubernetes_role_binding_v1" "constant_learning_release" {
  metadata {
    name      = "constant-learning-release"
    namespace = "apps-production"
    labels = {
      "app.kubernetes.io/managed-by" = "helios-olympus-release"
    }
  }

  role_ref {
    api_group = "rbac.authorization.k8s.io"
    kind      = "Role"
    name      = kubernetes_role_v1.constant_learning_release.metadata[0].name
  }

  subject {
    kind      = "ServiceAccount"
    name      = kubernetes_service_account_v1.constant_learning_release.metadata[0].name
    namespace = "apps-production"
  }
}
