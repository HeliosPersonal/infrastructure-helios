# The three production dashboards. The JSON files in dashboards/ are the
# documents the OpenObserve UI exports (schema v8). Edit a dashboard in the
# UI, export it, and replace the file; or edit the file and apply. The
# dashboardId is server-assigned and is not kept in the files.

resource "openobserve_dashboard" "platform_overview" {
  dashboard_json = file("${path.module}/dashboards/platform-overview.json")
}

resource "openobserve_dashboard" "kubernetes_workloads" {
  dashboard_json = file("${path.module}/dashboards/kubernetes-workloads.json")
}

resource "openobserve_dashboard" "applications_logs_traces" {
  dashboard_json = file("${path.module}/dashboards/applications-logs-traces.json")
}
