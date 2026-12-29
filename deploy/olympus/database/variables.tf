variable "port" {
  description = "Loopback port forwarded to the PostgreSQL instance."
  type        = number
  ephemeral   = true
}

variable "admin_password" {
  description = "PostgreSQL administrator password."
  type        = string
  sensitive   = true
  ephemeral   = true
}

variable "role_passwords" {
  description = "Olympus role passwords sourced from Infisical."
  type = object({
    olympus_migrator = string
    olympus_app      = string
    olympus_backup   = string
  })
  sensitive = true
  ephemeral = true
}

variable "role_password_versions" {
  description = "Increase a role's version when rotating its Infisical password."
  type = object({
    olympus_migrator = string
    olympus_app      = string
    olympus_backup   = string
  })
  default = {
    olympus_migrator = "1"
    olympus_app      = "1"
    olympus_backup   = "1"
  }
}
