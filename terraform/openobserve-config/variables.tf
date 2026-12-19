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
  description = "Telegram bot token of the alert destination, read from Infisical (/openobserve-config). Sensitive; it ends up in the Terraform state like the other secrets."
  type        = string
  sensitive   = true

  # Refuses the placeholder that Infisical holds until the owner pastes the real token.
  validation {
    condition     = can(regex("^[0-9]{6,}:[A-Za-z0-9_-]{30,}$", var.telegram_bot_token))
    error_message = "telegram_bot_token does not look like a Telegram bot token (digits:letters). Paste the token from BotFather into TELEGRAM_BOT_TOKEN in Infisical, path /openobserve-config."
  }
}

variable "telegram_chat_id" {
  description = "Telegram chat id that receives the alerts, read from Infisical (/openobserve-config)"
  type        = string

  validation {
    condition     = can(regex("^-?[0-9]+$", var.telegram_chat_id))
    error_message = "telegram_chat_id must be a number such as -1001234567890."
  }
}
