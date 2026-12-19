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
  namespace  = kubernetes_namespace_v1.infra_production.metadata[0].name
  repository = "oci://registry-1.docker.io/cloudpirates"
  chart      = "rabbitmq"
  # 0.21.31 = RabbitMQ 4.3.6, the last chart on the 4.3.x line. Upgrade stepwise: the next
  # step is 0.21.32+ (RabbitMQ 4.4.0). Before each step check every feature flag is enabled
  # (`rabbitmqctl list_feature_flags`) and read the release notes. 4.3 specifics: Mnesia and
  # partition handling are gone, non-durable non-exclusive queues are denied by default, and
  # CQv1 args (x-queue-mode, x-queue-version=1) are rejected. Verified none are used here.
  version = "0.21.31"

  depends_on = [kubernetes_namespace_v1.infra_production]

  set = [
    # Enable the rabbitmq_prometheus plugin (metrics on port 15692)
    {
      name  = "metrics.enabled"
      value = "true"
    },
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
    # Keep RabbitMQ's publisher alarm below the Kubernetes 512Mi limit.
    {
      name  = "config.memoryHighWatermark.enabled"
      value = "true"
    },
    {
      name  = "config.memoryHighWatermark.type"
      value = "absolute"
    },
    {
      name  = "config.memoryHighWatermark.value"
      value = "256MiB"
    },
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

