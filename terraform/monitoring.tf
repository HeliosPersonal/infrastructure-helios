# ====================================================================================
# GRAFANA ALLOY MONITORING
# ====================================================================================
# Grafana Alloy is the all-in-one observability agent that:
# 1. Receives OTLP from services (push model)
# 2. Scrapes Kubernetes metrics (pull model) 
# 3. Collects logs from pods
# 4. Forwards everything to OpenObserve
# ====================================================================================

# Kubernetes State Metrics
# Exposes Kubernetes object state as Prometheus metrics
resource "helm_release" "kube_state_metrics" {
  name       = "kube-state-metrics"
  namespace  = kubernetes_namespace_v1.monitoring.metadata[0].name
  repository = "https://prometheus-community.github.io/helm-charts"
  chart      = "kube-state-metrics"
  version    = "9.1.1"

  set = [
    {
      name  = "prometheus.monitor.enabled"
      value = "false" # We use Alloy to scrape, not ServiceMonitor
    },
    {
      name  = "selfMonitor.enabled"
      value = "true"
    },
    # Resource limits
    {
      name  = "resources.limits.cpu"
      value = "200m"
    },
    {
      name  = "resources.limits.memory"
      value = "256Mi"
    },
    {
      name  = "resources.requests.cpu"
      value = "100m"
    },
    {
      name  = "resources.requests.memory"
      value = "128Mi"
    },
  ]
}

# Node Exporter
# Collects node-level metrics (CPU, memory, disk, network)
# Runs as DaemonSet on every node
resource "helm_release" "node_exporter" {
  name       = "node-exporter"
  namespace  = kubernetes_namespace_v1.monitoring.metadata[0].name
  repository = "https://prometheus-community.github.io/helm-charts"
  chart      = "prometheus-node-exporter"
  version    = "6.0.0"

  depends_on = [helm_release.kube_state_metrics]

  set = [
    {
      name  = "prometheus.monitor.enabled"
      value = "false"
    },
    {
      name  = "hostRootFsMount.enabled"
      value = "true"
    },
    {
      name  = "hostNetwork"
      value = "true"
    },
    {
      name  = "hostPID"
      value = "true"
    },
    # Resource limits
    {
      name  = "resources.limits.cpu"
      value = "200m"
    },
    {
      name  = "resources.limits.memory"
      value = "128Mi"
    },
    {
      name  = "resources.requests.cpu"
      value = "100m"
    },
    {
      name  = "resources.requests.memory"
      value = "64Mi"
    },
    # Service for scraping
    {
      name  = "service.type"
      value = "ClusterIP"
    },
    {
      name  = "service.port"
      value = "9100"
    },
  ]
}

locals {
  fanout_scopes = var.openobserve_fanout_scopes
  fanout_on     = length(local.fanout_scopes) > 0
  fanout_config = local.fanout_on ? "\n\n      ${indent(6, templatefile("${path.module}/values/alloy-fanout.alloy.tftpl", {
    openobserve_url       = "http://openobserve.monitoring.svc.cluster.local:5080"
    openobserve_org       = "default"
    candidate_scope_regex = "^(${join("|", local.fanout_scopes)})$"
    retry_max_elapsed     = "60s"
    queue_size            = "1000"
    otlp_encoding         = "proto"
  }))}" : ""
  alloy_extra_env = local.fanout_on ? "\n  extraEnv:\n    - name: OPENOBSERVE_USER\n      valueFrom:\n        secretKeyRef:\n          name: openobserve-root\n          key: ZO_ROOT_USER_EMAIL\n    - name: OPENOBSERVE_PASSWORD\n      valueFrom:\n        secretKeyRef:\n          name: openobserve-root\n          key: ZO_ROOT_USER_PASSWORD" : ""
}

# Grafana Alloy
# All-in-one observability agent
resource "helm_release" "grafana_alloy" {
  name       = "grafana-alloy"
  namespace  = kubernetes_namespace_v1.monitoring.metadata[0].name
  repository = "https://grafana.github.io/helm-charts"
  chart      = "alloy"
  version    = "1.16.0"

  depends_on = [
    helm_release.kube_state_metrics,
    helm_release.node_exporter
  ]

  values = [templatefile("${path.module}/values/alloy-values.yaml", {
    fanout_config   = local.fanout_config
    alloy_extra_env = local.alloy_extra_env
  })]

  set = [
    { name = "alloy.resources.requests.memory", value = "384Mi" },
    { name = "configReloader.resources.requests.cpu", value = "10m" },
    { name = "configReloader.resources.requests.memory", value = "64Mi" },
    { name = "configReloader.resources.limits.cpu", value = "100m" },
    { name = "configReloader.resources.limits.memory", value = "128Mi" },
  ]

  # Allow time for dependencies to be ready
  wait          = true
  wait_for_jobs = true
  timeout       = 600
}

