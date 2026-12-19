variable "openobserve_endpoint" {
  description = "OpenObserve API base URL. The default is a local kubectl port-forward: kubectl -n monitoring port-forward svc/openobserve 5080:5080"
  type        = string
  default     = "http://127.0.0.1:5080"
}

variable "openobserve_org" {
  description = "OpenObserve organization"
  type        = string
  default     = "default"
}

variable "openobserve_username" {
  description = "OpenObserve root user (key ZO_ROOT_USER_EMAIL of the secret openobserve-root in the monitoring namespace)"
  type        = string
  sensitive   = true
}

variable "openobserve_password" {
  description = "OpenObserve root password (key ZO_ROOT_USER_PASSWORD of the secret openobserve-root)"
  type        = string
  sensitive   = true
}

variable "openobserve_web_url" {
  description = "Public URL of OpenObserve. The notification text appends the alert path to it, because OpenObserve returns a relative link."
  type        = string
  default     = "https://observe.devoverflow.org"
}

variable "telegram_bot_token" {
  description = "Telegram bot token of the alert destination. Sensitive; it ends up in the Terraform state like the other secrets."
  type        = string
  sensitive   = true
}

variable "telegram_chat_id" {
  description = "Telegram chat id that receives the alerts"
  type        = string
}
