# Alert template and destination of the single production route
# (ARCH-37 ruling 3). All text is English.

resource "openobserve_alert_template" "telegram" {
  name       = "telegram-alert"
  type       = "http"
  is_default = true

  # {alert_url} is a relative path, so the public host is prepended.
  # {rows} holds the matching rows of the alert query through its row template.
  body = chomp(<<-EOT
    {"chat_id": "${var.telegram_chat_id}", "text": "[{alert_status}] {alert_name}\n{alert_description}\n{rows}\nTime: {alert_trigger_time_str} UTC\nOpen: ${var.openobserve_web_url}{alert_url}"}
  EOT
  )
}

resource "openobserve_alert_destination" "telegram" {
  name     = "telegram-olympus"
  type     = "http"
  method   = "post"
  url      = "https://api.telegram.org/bot${var.telegram_bot_token}/sendMessage"
  template = openobserve_alert_template.telegram.name

  headers = {
    "Content-Type" = "application/json"
  }
}
