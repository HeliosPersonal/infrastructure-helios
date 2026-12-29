# Olympus alerts (constant-learning-poc T11). Metrics and thresholds come from
# docs/foundation/olympus-metrics.json in the olympus repository (rust-core T14).
# Off by default: the metric streams exist only after Olympus runs, and the dead-man
# rule would fire before that. T12 turns them on.

variable "olympus_alerts_enabled" {
  description = "Create the Olympus alert rules (needs a running Olympus that exports metrics)."
  type        = bool
  default     = false
}

resource "openobserve_alert" "olympus_orchestrator_down" {
  count = var.olympus_alerts_enabled ? 1 : 0

  name        = "OlympusOrchestratorDown"
  description = "[critical] No orchestrator tick metric for 5 minutes: the orchestrator or its telemetry is down. Check the olympus-orchestrator pod and Alloy."
  stream_type = "metrics"
  stream_name = "olympus_orchestrator_tick_age"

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

resource "openobserve_alert" "olympus_scheduler_stalled" {
  count = var.olympus_alerts_enabled ? 1 : 0

  name        = "OlympusSchedulerStalled"
  description = "[critical] The scheduler has not ticked for over 180 seconds. Check the olympus-orchestrator logs."
  stream_type = "metrics"
  stream_name = "olympus_orchestrator_tick_age"

  query_condition {
    type = "sql"
    sql  = "SELECT min(value) AS v FROM \"olympus_orchestrator_tick_age\" HAVING min(value) > 180"
  }

  trigger_condition {
    period         = 2
    frequency      = 1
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

resource "openobserve_alert" "olympus_queue_stalled" {
  count = var.olympus_alerts_enabled ? 1 : 0

  name        = "OlympusQueueStalled"
  description = "[critical] A ready step has waited over 15 minutes. Check worker slots and the orchestrator logs."
  stream_type = "metrics"
  stream_name = "olympus_step_ready_age"

  query_condition {
    type = "sql"
    sql  = "SELECT min(value) AS v FROM \"olympus_step_ready_age\" HAVING min(value) > 900"
  }

  trigger_condition {
    period         = 5
    frequency      = 1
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

resource "openobserve_alert" "olympus_lease_expiries" {
  count = var.olympus_alerts_enabled ? 1 : 0

  name        = "OlympusLeaseExpiries"
  description = "[warning] More than 3 step leases expired in 15 minutes. Check orchestrator restarts and agent Jobs."
  stream_type = "metrics"
  stream_name = "olympus_step_lease_expirations"

  query_condition {
    type = "sql"
    sql  = "SELECT max(value) - min(value) AS increase FROM \"olympus_step_lease_expirations\" HAVING max(value) - min(value) > 3"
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

resource "openobserve_alert" "olympus_outbox_stale" {
  count = var.olympus_alerts_enabled ? 1 : 0

  name        = "OlympusOutboxStale"
  description = "[warning] A due outbox row is older than 5 minutes. Check outbox delivery in the orchestrator and the gateway."
  stream_type = "metrics"
  stream_name = "olympus_outbox_pending_age"

  query_condition {
    type = "sql"
    sql  = "SELECT min(value) AS v FROM \"olympus_outbox_pending_age\" HAVING min(value) > 300"
  }

  trigger_condition {
    period         = 2
    frequency      = 1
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

resource "openobserve_alert" "olympus_job_failures" {
  count = var.olympus_alerts_enabled ? 1 : 0

  name        = "OlympusJobFailures"
  description = "[warning] More than 5 agent Jobs did not succeed in 30 minutes. Check the Job outcomes and logs in olympus-agents."
  stream_type = "metrics"
  stream_name = "olympus_job_outcomes"

  query_condition {
    type = "sql"
    sql  = "SELECT sum(increase) AS failed FROM (SELECT outcome, max(value) - min(value) AS increase FROM \"olympus_job_outcomes\" WHERE outcome <> 'succeeded' GROUP BY outcome) AS per_outcome HAVING sum(increase) > 5"
  }

  trigger_condition {
    period         = 30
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

resource "openobserve_alert" "olympus_quota_parked" {
  count = var.olympus_alerts_enabled ? 1 : 0

  name        = "OlympusQuotaParked"
  description = "[warning] Steps have been parked on an exhausted quota for 30 minutes."
  stream_type = "metrics"
  stream_name = "olympus_step_quota_parked"

  query_condition {
    type = "sql"
    sql  = "SELECT min(value) AS v FROM \"olympus_step_quota_parked\" HAVING min(value) > 0"
  }

  trigger_condition {
    period         = 30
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

resource "openobserve_alert" "olympus_db_connections_high" {
  count = var.olympus_alerts_enabled ? 1 : 0

  name        = "OlympusDbConnectionsHigh"
  description = "[warning] The Olympus database role uses at least 90 percent of its connection limit."
  stream_type = "metrics"
  stream_name = "olympus_db_connections"

  query_condition {
    type = "sql"
    sql  = "SELECT min(CASE WHEN state = 'used' THEN value END) / max(CASE WHEN state = 'limit' THEN value END) AS ratio FROM \"olympus_db_connections\" HAVING min(CASE WHEN state = 'used' THEN value END) / max(CASE WHEN state = 'limit' THEN value END) >= 0.9"
  }

  trigger_condition {
    period         = 5
    frequency      = 1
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

resource "openobserve_alert" "olympus_artifact_volume_high" {
  count = var.olympus_alerts_enabled ? 1 : 0

  name        = "OlympusArtifactVolumeHigh"
  description = "[warning] The artifact volume is at least 85 percent full."
  stream_type = "metrics"
  stream_name = "olympus_artifact_volume_size"

  query_condition {
    type = "sql"
    sql  = "SELECT min(CASE WHEN state = 'used' THEN value END) / max(CASE WHEN state = 'capacity' THEN value END) AS ratio FROM \"olympus_artifact_volume_size\" HAVING min(CASE WHEN state = 'used' THEN value END) / max(CASE WHEN state = 'capacity' THEN value END) >= 0.85"
  }

  trigger_condition {
    period         = 10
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

resource "openobserve_alert" "olympus_artifact_volume_full" {
  count = var.olympus_alerts_enabled ? 1 : 0

  name        = "OlympusArtifactVolumeFull"
  description = "[critical] The artifact volume is at least 95 percent full."
  stream_type = "metrics"
  stream_name = "olympus_artifact_volume_size"

  query_condition {
    type = "sql"
    sql  = "SELECT min(CASE WHEN state = 'used' THEN value END) / max(CASE WHEN state = 'capacity' THEN value END) AS ratio FROM \"olympus_artifact_volume_size\" HAVING min(CASE WHEN state = 'used' THEN value END) / max(CASE WHEN state = 'capacity' THEN value END) >= 0.95"
  }

  trigger_condition {
    period         = 1
    frequency      = 1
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

resource "openobserve_alert" "olympus_backup_stale" {
  count = var.olympus_alerts_enabled ? 1 : 0

  name        = "OlympusBackupStale"
  description = "[critical] The newest backup set is older than 25 hours. Check the olympus-backup CronJob."
  stream_type = "metrics"
  stream_name = "olympus_backup_age"

  query_condition {
    type = "sql"
    sql  = "SELECT max(value) AS v FROM \"olympus_backup_age\" HAVING max(value) > 90000"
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

resource "openobserve_alert" "olympus_backup_missing" {
  count = var.olympus_alerts_enabled ? 1 : 0

  name        = "OlympusBackupMissing"
  description = "[critical] No readable backup marker. Check the olympus-backup CronJob and the backup volume."
  stream_type = "metrics"
  stream_name = "olympus_backup_present"

  query_condition {
    type = "sql"
    sql  = "SELECT max(value) AS v FROM \"olympus_backup_present\" HAVING max(value) = 0"
  }

  trigger_condition {
    period         = 5
    frequency      = 1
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

# The backup alerts above read the local marker, which a failed Azure copy leaves fresh. The CronJob's
# last success does not move then (kube-state-metrics, scraped every 5 minutes). The series appears only
# after a first success, so T12 checks the first scheduled run by hand. The limit is one day, the 1 h
# late start and the 2 h run deadline.
resource "openobserve_alert" "olympus_backup_not_succeeding" {
  count = var.olympus_alerts_enabled ? 1 : 0

  name        = "OlympusBackupNotSucceeding"
  description = "[critical] The olympus-backup CronJob has not succeeded for 27 hours, so the off-node copy may be old. Check the last Job log and the Azure SAS expiry."
  stream_type = "metrics"
  stream_name = "kube_cronjob_status_last_successful_time"

  query_condition {
    type = "sql"
    sql  = "SELECT max(_timestamp) / 1000000 - max(value) AS age FROM \"kube_cronjob_status_last_successful_time\" WHERE namespace = 'olympus' AND cronjob = 'olympus-backup' HAVING max(_timestamp) / 1000000 - max(value) > 97200"
  }

  trigger_condition {
    period         = 15
    frequency      = 15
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
