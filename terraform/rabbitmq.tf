# ====================================================================================
# RABBITMQ MESSAGE BROKER
# ====================================================================================
# Deploys a single shared RabbitMQ instance for all environments
# Applications create their own vhosts and users within this instance
# Handles asynchronous messaging between microservices
# ====================================================================================

# Shared RabbitMQ instance for all environments
# Applications create separate vhosts for staging/production isolation
resource "helm_release" "rabbitmq" {
  name       = "rabbitmq"
  namespace  = kubernetes_namespace.infra_production.metadata[0].name
  repository = "oci://registry-1.docker.io/cloudpirates"
  chart      = "rabbitmq"
  # Held at the last chart carrying RabbitMQ 4.2.x (0.21.2 = 4.2.5): 4.3/4.4 need a
  # documented feature-flag/stepwise upgrade of the persisted data first.
  version = "0.21.2"

  depends_on = [kubernetes_namespace.infra_production]

  set = [
    # Admin authentication for management
    {
      name  = "auth.username"
      value = "admin"
    },
    # Persistent storage for message queues
    {
      name  = "persistence.size"
      value = var.rabbit_persistence_size
    },
    # Enable shovel plugin for moving/forwarding messages between brokers or queues
    # Chart uses "additionalPlugins" (list), not "extraPlugins"
    {
      name  = "additionalPlugins[0]"
      value = "rabbitmq_shovel"
    },
    {
      name  = "additionalPlugins[1]"
      value = "rabbitmq_shovel_management"
    },
    # Resource limits
    {
      name  = "resources.requests.memory"
      value = "128Mi"
    },
    {
      name  = "resources.requests.cpu"
      value = "100m"
    },
    {
      name  = "resources.limits.memory"
      value = "512Mi"
    },
    {
      name  = "resources.limits.cpu"
      value = "500m"
    },
  ]

  set_sensitive = [
    {
      name  = "auth.password"
      value = var.rabbit_password
    },
  ]
}

