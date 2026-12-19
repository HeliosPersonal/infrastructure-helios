# One-time adoption of the objects that were created by hand in the
# OpenObserve UI on 2026-12-19. After the first successful apply of this
# module these blocks have no effect; delete the file in that pull request.
#
# Alert ids are the ones shown by the alert list (GET /api/v2/default/alerts).

import {
  to = openobserve_alert_template.telegram
  id = "${var.openobserve_org}/telegram-alert"
}

import {
  to = openobserve_alert_destination.telegram
  id = "${var.openobserve_org}/telegram-olympus"
}

import {
  to = openobserve_alert.node_disk_low
  id = "${var.openobserve_org}/3NbECm9ixkee7xywp3GqVYihOVq"
}

import {
  to = openobserve_alert.node_memory_low
  id = "${var.openobserve_org}/3NbE9y15s2K10j2wWYDRoskWGjh"
}

import {
  to = openobserve_alert.overflow_webapp_logs_missing
  id = "${var.openobserve_org}/3NbtcLbLO0SLUaSHto37tsZzmfJ"
}

import {
  to = openobserve_alert.overflow_webapp_pods_not_ready
  id = "${var.openobserve_org}/3NgxpQx69ZTljOJ4hxFFKslJcEx"
}

import {
  to = openobserve_alert.platform_metrics_missing
  id = "${var.openobserve_org}/3NbE9yHnIq65LkLho13T7uRB87v"
}

import {
  to = openobserve_alert.pod_restart_loop
  id = "${var.openobserve_org}/3NbE9zgOm6132fCetj965DElAd2"
}
