# OpenObserve cutover record

Evidence skeleton for platform-foundation/T8. The owner approves each live step; sections are filled with UTC timestamps and counts only. No secret, token or credential appears here.

## Cutoff

## Scopes

## Routes

## Heartbeat

## Capacity

## Rollback drill

## Holds

- Held scope `constant-learning` (signals S07 traces, S08 metrics, S09 logs): incumbent-only. They still go to Grafana until T9. `openobserve_fanout_scopes` does not admit this scope, and no producer sets `olympus.scope` for them. Admitting it needs a later card with its own coverage evidence. Constant Learning pod logs are not held: they join scope `overflow-apps`.
- Dedicated OpenObserve ingest user: later hardening. Alloy keeps the OpenObserve root credential (Secret `openobserve-root`) for now (owner decision of 2026-12-17).
