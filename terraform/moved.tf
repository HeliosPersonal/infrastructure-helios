# State migration for the unversioned kubernetes_* resources, which the provider deprecated
# in favour of their _v1 equivalents. `moved` renames the state address in place, so nothing
# is destroyed or recreated. Keep these blocks until the change has been applied everywhere.

moved {
  from = kubernetes_cluster_role.headlamp
  to   = kubernetes_cluster_role_v1.headlamp
}

moved {
  from = kubernetes_cluster_role_binding.headlamp
  to   = kubernetes_cluster_role_binding_v1.headlamp
}

moved {
  from = kubernetes_cluster_role_binding.headlamp_oidc_admins
  to   = kubernetes_cluster_role_binding_v1.headlamp_oidc_admins
}

moved {
  from = kubernetes_deployment.redis_insight
  to   = kubernetes_deployment_v1.redis_insight
}

moved {
  from = kubernetes_deployment.typesense_dashboard
  to   = kubernetes_deployment_v1.typesense_dashboard
}

moved {
  from = kubernetes_namespace.apps_production
  to   = kubernetes_namespace_v1.apps_production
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
  from = kubernetes_persistent_volume_claim.redis_insight
  to   = kubernetes_persistent_volume_claim_v1.redis_insight
}

moved {
  from = kubernetes_secret.grafana_cloud_credentials
  to   = kubernetes_secret_v1.grafana_cloud_credentials
}

moved {
  from = kubernetes_secret.headlamp_token
  to   = kubernetes_secret_v1.headlamp_token
}

moved {
  from = kubernetes_service.redis_insight
  to   = kubernetes_service_v1.redis_insight
}

moved {
  from = kubernetes_service.typesense
  to   = kubernetes_service_v1.typesense
}

moved {
  from = kubernetes_service.typesense_dashboard
  to   = kubernetes_service_v1.typesense_dashboard
}

moved {
  from = kubernetes_service_account.headlamp
  to   = kubernetes_service_account_v1.headlamp
}

moved {
  from = kubernetes_stateful_set.typesense
  to   = kubernetes_stateful_set_v1.typesense
}
