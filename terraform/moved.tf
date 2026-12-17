# Renames to the non-deprecated _v1 resource types.
#
# Namespaces and cluster role bindings keep the same state schema, so they are
# moved in place. The provider cannot move state across the other resource
# types, so those are dropped from state without destroying the live object
# (removed + destroy = false) and re-imported under the _v1 address.

moved {
  from = kubernetes_namespace.apps_staging
  to   = kubernetes_namespace_v1.apps_staging
}

moved {
  from = kubernetes_namespace.infra_production
  to   = kubernetes_namespace_v1.infra_production
}

moved {
  from = kubernetes_namespace.apps_production
  to   = kubernetes_namespace_v1.apps_production
}

moved {
  from = kubernetes_namespace.ingress
  to   = kubernetes_namespace_v1.ingress
}

moved {
  from = kubernetes_namespace.monitoring
  to   = kubernetes_namespace_v1.monitoring
}

moved {
  from = kubernetes_cluster_role_binding.headlamp
  to   = kubernetes_cluster_role_binding_v1.headlamp
}

moved {
  from = kubernetes_cluster_role_binding.headlamp_oidc_admins
  to   = kubernetes_cluster_role_binding_v1.headlamp_oidc_admins
}

removed {
  from = kubernetes_cluster_role.headlamp

  lifecycle {
    destroy = false
  }
}

import {
  for_each = var.headlamp_enabled ? toset(["0"]) : toset([])
  to       = kubernetes_cluster_role_v1.headlamp[tonumber(each.key)]
  id       = "headlamp-cluster-admin"
}

removed {
  from = kubernetes_service_account.headlamp

  lifecycle {
    destroy = false
  }
}

import {
  for_each = var.headlamp_enabled ? toset(["0"]) : toset([])
  to       = kubernetes_service_account_v1.headlamp[tonumber(each.key)]
  id       = "monitoring/headlamp"
}

removed {
  from = kubernetes_secret.headlamp_token

  lifecycle {
    destroy = false
  }
}

import {
  for_each = var.headlamp_enabled ? toset(["0"]) : toset([])
  to       = kubernetes_secret_v1.headlamp_token[tonumber(each.key)]
  id       = "monitoring/headlamp-token"
}

removed {
  from = kubernetes_secret.grafana_cloud_credentials

  lifecycle {
    destroy = false
  }
}

import {
  to = kubernetes_secret_v1.grafana_cloud_credentials
  id = "monitoring/grafana-cloud-credentials"
}

removed {
  from = kubernetes_deployment.redis_insight

  lifecycle {
    destroy = false
  }
}

import {
  for_each = var.redis_insight_enabled ? toset(["0"]) : toset([])
  to       = kubernetes_deployment_v1.redis_insight[tonumber(each.key)]
  id       = "infra-production/redis-insight"
}

removed {
  from = kubernetes_persistent_volume_claim.redis_insight

  lifecycle {
    destroy = false
  }
}

import {
  for_each = var.redis_insight_enabled ? toset(["0"]) : toset([])
  to       = kubernetes_persistent_volume_claim_v1.redis_insight[tonumber(each.key)]
  id       = "infra-production/redis-insight-data"
}

removed {
  from = kubernetes_service.redis_insight

  lifecycle {
    destroy = false
  }
}

import {
  for_each = var.redis_insight_enabled ? toset(["0"]) : toset([])
  to       = kubernetes_service_v1.redis_insight[tonumber(each.key)]
  id       = "infra-production/redis-insight"
}

removed {
  from = kubernetes_persistent_volume_claim.ollama

  lifecycle {
    destroy = false
  }
}

import {
  for_each = var.ollama_enabled ? toset(["0"]) : toset([])
  to       = kubernetes_persistent_volume_claim_v1.ollama[tonumber(each.key)]
  id       = "infra-production/ollama"
}
