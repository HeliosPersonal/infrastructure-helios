# ====================================================================================
# OLYMPUS CONTROL PLANE (constant-learning-poc T11)
# ====================================================================================
# Disabled by default: with olympus_enabled = false nothing is created. The switch and
# the image digests are set in olympus.auto.tfvars.json (T12).
# Objects are one JSON template per file in olympus/.
#
# Terraform holds no secret value. The owner creates these Secrets in namespace olympus
# from Infisical project "olympus", environment "production" (key in brackets):
#   olympus-secrets: database-url (OLYMPUS_DATABASE_URL), migrator-database-url
#     (OLYMPUS_MIGRATOR_DATABASE_URL, migrate Job only), oidc-client-secret, cf-access-aud,
#     agent-token-key, github-webhook-secret, github-app-id, github-app-private-key
#     (orchestrator only), github-pins, owner-claim-subject,
#     openobserve-auth (each key is the OLYMPUS_ name in upper case)
#   olympus-backup: database-url (OLYMPUS_BACKUP_DATABASE_URL), age-recipient (OLYMPUS_BACKUP_AGE_RECIPIENT),
#     azure-sas-url (OLYMPUS_BACKUP_AZURE_SAS_URL: container SAS with read, create and write)
# The Infisical operator (infisical.tf) creates this one by itself from path /telegram:
#   olympus-telegram: bot-token (Infisical path /telegram, key OLYMPUS_TELEGRAM_BOT_TOKEN),
#     owner-channel-key (OLYMPUS_OWNER_CHANNEL_KEY)
# ====================================================================================

variable "olympus_enabled" {
  description = "Create the Olympus control plane. When false no Olympus object exists."
  type        = bool
  default     = false
}

variable "olympus_api_image" {
  description = "Digest pinned api image."
  type        = string
  default     = ""

  validation {
    condition     = !(var.olympus_enabled) || (can(regex("^ghcr\\.io/[a-z0-9._-]+/[a-z0-9._/-]+@sha256:[0-9a-f]{64}$", var.olympus_api_image)))
    error_message = "olympus_api_image must be a digest pinned image reference when olympus_enabled is true."
  }
}

variable "olympus_orchestrator_image" {
  description = "Digest pinned orchestrator image."
  type        = string
  default     = ""

  validation {
    condition     = !(var.olympus_enabled) || (can(regex("^ghcr\\.io/[a-z0-9._-]+/[a-z0-9._/-]+@sha256:[0-9a-f]{64}$", var.olympus_orchestrator_image)))
    error_message = "olympus_orchestrator_image must be a digest pinned image reference when olympus_enabled is true."
  }
}

variable "olympus_telegram_image" {
  description = "Digest pinned telegram image."
  type        = string
  default     = ""

  validation {
    condition     = !(var.olympus_enabled) || (can(regex("^ghcr\\.io/[a-z0-9._-]+/[a-z0-9._/-]+@sha256:[0-9a-f]{64}$", var.olympus_telegram_image)))
    error_message = "olympus_telegram_image must be a digest pinned image reference when olympus_enabled is true."
  }
}

variable "olympus_backup_image" {
  description = "Digest pinned backup image."
  type        = string
  default     = ""

  validation {
    condition     = !(var.olympus_enabled) || (can(regex("^ghcr\\.io/[a-z0-9._-]+/[a-z0-9._/-]+@sha256:[0-9a-f]{64}$", var.olympus_backup_image)))
    error_message = "olympus_backup_image must be a digest pinned image reference when olympus_enabled is true."
  }
}

variable "olympus_control_plane_enabled" {
  description = "Start the API and orchestrator only after bootstrap backup and first migration complete."
  type        = bool
  default     = false
}

variable "olympus_backup_suspended" {
  description = "Suspend the Olympus backup CronJob while backup storage is being prepared."
  type        = bool
  default     = true
}

variable "olympus_proxy_image" {
  description = "Digest pinned proxy image."
  type        = string
  default     = ""

  validation {
    condition     = !(var.olympus_enabled) || (can(regex("^[a-z0-9][a-z0-9./_:-]*@sha256:[0-9a-f]{64}$", var.olympus_proxy_image)))
    error_message = "olympus_proxy_image must be a digest pinned image reference when olympus_enabled is true."
  }
}

variable "olympus_agent_image" {
  description = "Digest pinned agent Job image."
  type        = string
  default     = ""

  validation {
    condition     = !(var.olympus_enabled) || (can(regex("^ghcr\\.io/[a-z0-9._-]+/[a-z0-9._/-]+@sha256:[0-9a-f]{64}$", var.olympus_agent_image)))
    error_message = "olympus_agent_image must be a digest pinned ghcr.io image when olympus_enabled is true."
  }
}

variable "olympus_telegram_enabled" {
  description = "Run one Telegram gateway replica instead of none."
  type        = bool
  default     = false
}

variable "olympus_telegram_bot_username" {
  description = "Telegram bot username, given to the API when the gateway runs."
  type        = string
  default     = ""

  validation {
    condition     = !(var.olympus_enabled && var.olympus_telegram_enabled) || (can(regex("^[A-Za-z0-9_]{5,32}$", var.olympus_telegram_bot_username)))
    error_message = "olympus_telegram_bot_username is required when the Telegram gateway is enabled."
  }
}

variable "olympus_keycloak_realm" {
  description = "Realm of the Olympus OIDC client."
  type        = string
  default     = "master"
}

variable "olympus_cf_team_domain" {
  description = "Cloudflare Zero Trust team name."
  type        = string
  default     = ""

  validation {
    condition     = !(var.olympus_enabled) || (can(regex("^[a-z0-9-]+$", var.olympus_cf_team_domain)))
    error_message = "olympus_cf_team_domain is required when olympus_enabled is true."
  }
}

variable "olympus_storage_class" {
  description = "Storage class of the Olympus PVCs."
  type        = string
  default     = "local-path"
}

variable "olympus_openobserve_url" {
  description = "OpenObserve base URL for release observation. Empty disables it."
  type        = string
  default     = ""
}

variable "olympus_k8s_api_cidrs" {
  description = "Where the orchestrator reaches the Kubernetes API."
  type        = list(string)
  default     = ["10.43.0.1/32", "10.12.15.60/32"]
}

variable "olympus_trusted_proxy_cidrs" {
  description = "Networks whose forwarded headers the API trusts: the addresses of the ingress proxy only."
  type        = list(string)
  default     = []

  # Every entry is an IPv4 CIDR that does not contain the pod range 10.42.0.0/16 and,
  # inside that range, is /24 or narrower.
  validation {
    condition = !(var.olympus_enabled) || (length(var.olympus_trusted_proxy_cidrs) > 0 && alltrue([
      for c in var.olympus_trusted_proxy_cidrs : can(cidrnetmask(c)) ? (
        tonumber(split("/", c)[1]) <= 16
        ? cidrhost(c, 0) != cidrhost("10.42.0.0/${split("/", c)[1]}", 0)
        : tonumber(split("/", c)[1]) >= 24 || cidrhost("${cidrhost(c, 0)}/16", 0) != "10.42.0.0"
      ) : false
    ]))
    error_message = "olympus_trusted_proxy_cidrs must list IPv4 CIDRs when olympus_enabled is true, none containing the pod range 10.42.0.0/16 and none broader than /24 inside it."
  }
}

variable "olympus_agent_api_ip" {
  description = "Fixed ClusterIP of the API service."
  type        = string
  default     = ""

  validation {
    condition     = !(var.olympus_enabled) || (can(cidrnetmask("${var.olympus_agent_api_ip}/32")))
    error_message = "olympus_agent_api_ip must be an IPv4 address when olympus_enabled is true."
  }
}

variable "olympus_agent_proxy_ip" {
  description = "Fixed ClusterIP of the egress proxy service."
  type        = string
  default     = ""

  validation {
    condition     = !(var.olympus_enabled) || (can(cidrnetmask("${var.olympus_agent_proxy_ip}/32")) && var.olympus_agent_proxy_ip != var.olympus_agent_api_ip)
    error_message = "olympus_agent_proxy_ip must be an IPv4 address distinct from olympus_agent_api_ip."
  }
}

variable "olympus_github_app_installation_id" {
  description = "GitHub App installation id."
  type        = string
  default     = ""

  validation {
    condition     = !(var.olympus_enabled) || (can(regex("^[1-9][0-9]*$", var.olympus_github_app_installation_id)))
    error_message = "olympus_github_app_installation_id must be a positive number when olympus_enabled is true."
  }
}

variable "olympus_github_repositories" {
  description = "Comma separated owner/name allowlist."
  type        = string
  default     = ""

  validation {
    condition     = !(var.olympus_enabled) || (can(regex("^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+(,[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+)*$", var.olympus_github_repositories)))
    error_message = "olympus_github_repositories must be a comma separated owner/name list when olympus_enabled is true."
  }
}

locals {
  # Inserted inside JSON strings, so each value is JSON escaped without its quotes.
  olympus_strings = {
    base_domain                = var.base_domain
    oly_host                   = "olympus.${var.base_domain}"
    hook_host                  = "olympus-hooks.${var.base_domain}"
    api_image                  = var.olympus_api_image
    orchestrator_image         = var.olympus_orchestrator_image
    telegram_image             = var.olympus_telegram_image
    backup_image               = var.olympus_backup_image
    proxy_image                = var.olympus_proxy_image
    agent_image                = var.olympus_agent_image
    realm                      = var.olympus_keycloak_realm
    cf_team_domain             = var.olympus_cf_team_domain
    storage_class              = var.olympus_storage_class
    openobserve_url            = var.olympus_openobserve_url
    agent_api_ip               = var.olympus_agent_api_ip
    agent_proxy_ip             = var.olympus_agent_proxy_ip
    github_app_installation_id = var.olympus_github_app_installation_id
    github_repositories        = var.olympus_github_repositories
    telegram_bot_username      = var.olympus_telegram_bot_username
    trusted_proxy_cidrs        = join(",", var.olympus_trusted_proxy_cidrs)
  }

  # Extra env entries. A template appends them to an env list, so each starts with a comma.
  olympus_telegram_env = [
    jsonencode({ name = "OLYMPUS_TELEGRAM_BOT_USERNAME", value = var.olympus_telegram_bot_username }),
    jsonencode({ name = "OLYMPUS_OWNER_CHANNEL_KEY", valueFrom = { secretKeyRef = { name = "olympus-telegram", key = "owner-channel-key" } } }),
  ]
  olympus_openobserve_env = jsonencode({ name = "OLYMPUS_OPENOBSERVE_AUTH", valueFrom = { secretKeyRef = { name = "olympus-secrets", key = "openobserve-auth" } } })

  olympus_vars = merge(
    { for name, value in local.olympus_strings : name => trimsuffix(trimprefix(jsonencode(value), "\""), "\"") },
    {
      k8s_api_peers_json                = jsonencode([for c in var.olympus_k8s_api_cidrs : { ipBlock = { cidr = c } }])
      backup_suspended_json             = jsonencode(var.olympus_backup_suspended)
      control_plane_replicas            = var.olympus_control_plane_enabled ? 1 : 0
      telegram_replicas                 = var.olympus_telegram_enabled ? 1 : 0
      api_telegram_env_json             = var.olympus_telegram_enabled ? ",${join(",", local.olympus_telegram_env)}" : ""
      orchestrator_openobserve_env_json = var.olympus_openobserve_url != "" ? ",${local.olympus_openobserve_env}" : ""
    },
  )
}

resource "kubernetes_namespace_v1" "olympus" {
  count = var.olympus_enabled ? 1 : 0

  metadata {
    name = "olympus"
    labels = {
      "layer"                              = "application"
      "olympus.dev/role"                   = "control-plane"
      "pod-security.kubernetes.io/enforce" = "baseline"
    }
  }
}

resource "kubernetes_namespace_v1" "olympus_agents" {
  count = var.olympus_enabled ? 1 : 0

  metadata {
    name = "olympus-agents"
    labels = {
      "olympus.dev/role"                   = "agent-jobs"
      "pod-security.kubernetes.io/enforce" = "restricted"
    }
  }
}

resource "kubernetes_priority_class_v1" "olympus_control_plane" {
  count = var.olympus_enabled ? 1 : 0

  metadata {
    name = "olympus-control-plane"
  }
  value       = -100
  description = "Olympus control plane, below the applications."
}

resource "kubernetes_priority_class_v1" "olympus_agent_job" {
  count = var.olympus_enabled ? 1 : 0

  metadata {
    name = "olympus-agent-job"
  }
  value       = -200
  description = "Olympus agent Jobs, below the control plane."
}

resource "kubernetes_secret_v1" "cloudflare_origin_olympus" {
  count = var.olympus_enabled ? 1 : 0

  metadata {
    name      = "cloudflare-origin"
    namespace = kubernetes_namespace_v1.olympus[0].metadata[0].name
  }

  type = "kubernetes.io/tls"

  binary_data = {
    "tls.crt" = filebase64("${path.module}/certs/origin.crt")
    "tls.key" = filebase64("${path.module}/certs/origin.key")
  }
}

resource "kubernetes_manifest" "olympus" {
  for_each = var.olympus_enabled ? fileset("${path.module}/olympus", "*.json.tftpl") : toset([])

  manifest = jsondecode(templatefile("${path.module}/olympus/${each.key}", local.olympus_vars))

  depends_on = [
    kubernetes_namespace_v1.olympus,
    kubernetes_namespace_v1.olympus_agents,
    kubernetes_priority_class_v1.olympus_control_plane,
    kubernetes_priority_class_v1.olympus_agent_job,
  ]
}
