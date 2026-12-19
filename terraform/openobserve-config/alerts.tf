# The ten production alerts. Every alert notifies the Telegram destination
# and sends a recovery notice. Silence is in minutes.

locals {
  destinations = [openobserve_alert_destination.telegram.name]
}

resource "openobserve_alert" "node_disk_low" {
  name        = "node-disk-low"
  description = "Root filesystem is over 80% full. Check what uses the space (du, logs, container images) and clean up or extend the disk."
  stream_type = "metrics"
  stream_name = "node_filesystem_avail_bytes"

  query_condition {
    type = "custom"
    conditions = jsonencode({
      version = 2
      conditions = {
        filterType      = "group"
        logicalOperator = "AND"
        conditions = [{
          filterType      = "condition"
          column          = "mountpoint"
          operator        = "="
          value           = "/"
          ignore_case     = false
          logicalOperator = "AND"
        }]
      }
    })
    aggregation {
      function = "min"
      having {
        column   = "value"
        operator = "<"
        value    = "104000000000"
      }
    }
  }

  trigger_condition {
    period         = 5
    frequency      = 5
    frequency_type = "minutes"
    operator       = ">="
    threshold      = 1
    silence        = 240
    timezone       = "UTC"
  }

  destinations          = local.destinations
  notify_on_recovery    = true
  recovery_destinations = local.destinations
}

resource "openobserve_alert" "node_memory_low" {
  name        = "node-memory-low"
  description = "Available node memory is below 15% (over 85% of 49.3 GB used). Check the top consumers (kubectl top pods -A) and look for a memory leak."
  stream_type = "metrics"
  stream_name = "node_memory_memavailable_bytes"

  query_condition {
    type = "custom"
    conditions = jsonencode({
      version = 2
      conditions = {
        filterType      = "group"
        logicalOperator = "AND"
        conditions      = []
      }
    })
    aggregation {
      function = "min"
      having {
        column   = "value"
        operator = "<"
        value    = "7400000000"
      }
    }
  }

  trigger_condition {
    period         = 5
    frequency      = 5
    frequency_type = "minutes"
    operator       = ">="
    threshold      = 1
    silence        = 120
    timezone       = "UTC"
  }

  destinations          = local.destinations
  notify_on_recovery    = true
  recovery_destinations = local.destinations
}

resource "openobserve_alert" "overflow_webapp_logs_missing" {
  name        = "overflow-webapp-logs-missing"
  description = "No overflow-webapp log record for 12 hours. The app logs on events only, so silence alone is not always a failure. Check that the pods run and that logging works."
  stream_type = "logs"
  stream_name = "default"

  query_condition {
    type = "sql"
    sql  = "SELECT count(*) AS c FROM \"default\" WHERE app = 'overflow-webapp' HAVING count(*) < 1"
  }

  trigger_condition {
    period         = 720
    frequency      = 5
    frequency_type = "minutes"
    operator       = ">="
    threshold      = 1
    silence        = 1440
    timezone       = "UTC"
  }

  destinations          = local.destinations
  notify_on_recovery    = true
  recovery_destinations = local.destinations
}

resource "openobserve_alert" "overflow_webapp_pods_not_ready" {
  name        = "overflow_webapp_pods_not_ready"
  description = "Fewer than 2 of 3 overflow-webapp pods are Ready in apps-production for 10 minutes (or readiness metrics are missing). Check kubectl get pods -n apps-production and the pod events."
  stream_type = "metrics"
  stream_name = "kube_pod_status_ready"

  query_condition {
    type = "sql"
    sql  = "SELECT count(distinct pod) AS c FROM \"kube_pod_status_ready\" WHERE namespace = 'apps-production' AND pod LIKE 'overflow-webapp-%' AND condition = 'true' AND value = 1 HAVING count(distinct pod) < 2"
  }

  trigger_condition {
    period         = 10
    frequency      = 5
    frequency_type = "minutes"
    operator       = ">="
    threshold      = 1
    silence        = 60
    timezone       = "UTC"
  }

  destinations          = local.destinations
  notify_on_recovery    = true
  recovery_destinations = local.destinations
}

resource "openobserve_alert" "platform_metrics_missing" {
  name        = "platform-metrics-missing"
  description = "No node-exporter metrics for 5 minutes: the node, node-exporter or Alloy is down. Check that the node is reachable and the monitoring pods run (kubectl get pods -A | grep -Ei 'alloy|node-exporter')."
  stream_type = "metrics"
  stream_name = "node_load1"

  query_condition {
    type = "custom"
    conditions = jsonencode({
      version = 2
      conditions = {
        filterType      = "group"
        logicalOperator = "AND"
        conditions      = []
      }
    })
  }

  trigger_condition {
    period         = 5
    frequency      = 1
    frequency_type = "minutes"
    operator       = "<"
    threshold      = 1
    silence        = 60
    timezone       = "UTC"
  }

  destinations          = local.destinations
  notify_on_recovery    = true
  recovery_destinations = local.destinations
}

resource "openobserve_alert" "pod_restart_loop" {
  name        = "pod-restart-loop"
  description = "A container restarted 3 or more times within 15 minutes (CrashLoop). Check kubectl logs --previous and kubectl describe pod for the cause."
  stream_type = "metrics"
  stream_name = "kube_pod_container_status_restarts_total"

  query_condition {
    type = "sql"
    # The stored alert carries an empty filter group next to the SQL.
    conditions = jsonencode({
      version = 2
      conditions = {
        filterType      = "group"
        logicalOperator = "AND"
        conditions      = []
      }
    })
    sql = "SELECT pod, max(\"value\") - min(\"value\") AS restarts FROM \"kube_pod_container_status_restarts_total\" GROUP BY pod HAVING max(\"value\") - min(\"value\") >= 3"
  }

  trigger_condition {
    period         = 15
    frequency      = 5
    frequency_type = "minutes"
    operator       = ">="
    threshold      = 1
    silence        = 60
    timezone       = "UTC"
  }

  row_template          = "pod={pod} restarts={restarts}"
  destinations          = local.destinations
  notify_on_recovery    = true
  recovery_destinations = local.destinations
}

resource "openobserve_alert" "openobserve_ingestion_errors" {
  name        = "openobserve-ingestion-errors"
  description = "OpenObserve logged ingestion errors in the last 5 minutes (for example MemoryTableOverflowError), so data may be dropped. Check the openobserve-standalone logs (kubectl logs -n monitoring) and the node memory and disk."
  stream_type = "logs"
  stream_name = "default"

  query_condition {
    type = "sql"
    sql  = "SELECT count(*) AS c FROM \"default\" WHERE app = 'openobserve-standalone' AND re_match(message, '^[0-9T:.+-]+ ERROR ') AND (message LIKE '%ingestion error%' OR message LIKE '%MemoryTableOverflowError%') HAVING count(*) > 0"
  }

  trigger_condition {
    period         = 5
    frequency      = 5
    frequency_type = "minutes"
    operator       = ">="
    threshold      = 1
    silence        = 60
    timezone       = "UTC"
  }

  destinations          = local.destinations
  notify_on_recovery    = true
  recovery_destinations = local.destinations
}

resource "openobserve_alert" "postgres_down" {
  name        = "postgres-down"
  description = "The postgres scrape target reports up below 1 for 5 minutes. Check the Postgres pod (kubectl get pods -A | grep -i postgres), its logs and the exporter."
  stream_type = "metrics"
  stream_name = "up"

  query_condition {
    type = "custom"
    conditions = jsonencode({
      version = 2
      conditions = {
        filterType      = "group"
        logicalOperator = "AND"
        conditions = [{
          filterType      = "condition"
          column          = "job"
          operator        = "="
          value           = "postgres"
          ignore_case     = false
          logicalOperator = "AND"
        }]
      }
    })
    aggregation {
      function = "min"
      having {
        column   = "value"
        operator = "<"
        value    = "1"
      }
    }
  }

  trigger_condition {
    period         = 5
    frequency      = 5
    frequency_type = "minutes"
    operator       = ">="
    threshold      = 1
    silence        = 60
    timezone       = "UTC"
  }

  destinations          = local.destinations
  notify_on_recovery    = true
  recovery_destinations = local.destinations
}

resource "openobserve_alert" "alloy_export_failing" {
  name        = "alloy-export-failing"
  description = "Alloy failed to export data to OpenObserve more than 5 times in 5 minutes and is dropping data. Check that OpenObserve is up and healthy, and read the Alloy logs (kubectl logs -n monitoring -l app.kubernetes.io/name=alloy)."
  stream_type = "logs"
  stream_name = "default"

  query_condition {
    type = "sql"
    sql  = "SELECT count(*) AS c FROM \"default\" WHERE app = 'alloy' AND (message LIKE '%Exporting failed. Dropping data%' OR message LIKE '%final error sending batch%') HAVING count(*) > 5"
  }

  trigger_condition {
    period         = 5
    frequency      = 5
    frequency_type = "minutes"
    operator       = ">="
    threshold      = 1
    silence        = 60
    timezone       = "UTC"
  }

  destinations          = local.destinations
  notify_on_recovery    = true
  recovery_destinations = local.destinations
}

resource "openobserve_alert" "alloy_dropping_data" {
  name        = "alloy-dropping-data"
  description = "Alloy dropped log entries it could not deliver to OpenObserve in the last 15 minutes. It reads the counter loki_write_dropped_entries_total, so it still works when the Alloy log lines themselves are lost. It can also fire once after an Alloy restart, when the counter resets. Check OpenObserve health and the Alloy logs (kubectl logs -n monitoring deploy/grafana-alloy)."
  stream_type = "metrics"
  stream_name = "loki_write_dropped_entries_total"

  query_condition {
    type = "sql"
    sql  = "SELECT reason, max(value) - min(value) AS dropped FROM \"loki_write_dropped_entries_total\" GROUP BY reason HAVING max(value) - min(value) > 0"
  }

  trigger_condition {
    period         = 15
    frequency      = 5
    frequency_type = "minutes"
    operator       = ">="
    threshold      = 1
    silence        = 60
    timezone       = "UTC"
  }

  destinations          = local.destinations
  notify_on_recovery    = true
  recovery_destinations = local.destinations
}
