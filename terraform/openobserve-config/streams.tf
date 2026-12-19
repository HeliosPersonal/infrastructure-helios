# Per-stream retention, in days. Metrics streams inherit the cluster-wide
# default (ZO_COMPACT_DATA_RETENTION_DAYS = 7 in openobserve-values.yaml), so
# only the streams that differ or must stay pinned are declared here.
# Applying a stream resource adopts the existing stream; no import is needed.

resource "openobserve_stream" "logs_default" {
  name           = "default"
  stream_type    = "logs"
  data_retention = 30
}

resource "openobserve_stream" "traces_default" {
  name           = "default"
  stream_type    = "traces"
  data_retention = 7
}
