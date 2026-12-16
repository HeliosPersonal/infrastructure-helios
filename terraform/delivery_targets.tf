locals {
  delivery_target_constant_learning = jsondecode(file("${path.module}/delivery/constant-learning-production.json"))
}
