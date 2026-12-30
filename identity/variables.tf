variable "keycloak_url" {
  description = "Base URL of Keycloak as seen by the runner."
  type        = string
}

variable "keycloak_terraform_client_secret" {
  description = "Secret of the terraform service client in realm master."
  type        = string
  sensitive   = true
}
