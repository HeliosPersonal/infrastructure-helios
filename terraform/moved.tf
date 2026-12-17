# Renames to the non-deprecated _v1 resource types. Same schema, so state is
# moved in place and nothing is recreated in the cluster.

moved {
  from = kubernetes_cluster_role.headlamp
  to   = kubernetes_cluster_role_v1.headlamp
}

moved {
  from = kubernetes_service_account.headlamp
  to   = kubernetes_service_account_v1.headlamp
}

moved {
  from = kubernetes_cluster_role_binding.headlamp
  to   = kubernetes_cluster_role_binding_v1.headlamp
}

moved {
  from = kubernetes_secret.headlamp_token
  to   = kubernetes_secret_v1.headlamp_token
}

moved {
  from = kubernetes_cluster_role_binding.headlamp_oidc_admins
  to   = kubernetes_cluster_role_binding_v1.headlamp_oidc_admins
}

moved {
  from = kubernetes_secret.grafana_cloud_credentials
  to   = kubernetes_secret_v1.grafana_cloud_credentials
}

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
  from = kubernetes_persistent_volume_claim.ollama
  to   = kubernetes_persistent_volume_claim_v1.ollama
}

moved {
  from = kubernetes_deployment.redis_insight
  to   = kubernetes_deployment_v1.redis_insight
}

moved {
  from = kubernetes_persistent_volume_claim.redis_insight
  to   = kubernetes_persistent_volume_claim_v1.redis_insight
}

moved {
  from = kubernetes_service.redis_insight
  to   = kubernetes_service_v1.redis_insight
}
