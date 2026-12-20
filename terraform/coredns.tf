# K3s imports these optional files on every CoreDNS reload. Empty files keep
# its default DNS behavior while preventing repeated missing-glob warnings.
resource "kubernetes_config_map_v1" "coredns_custom" {
  metadata {
    name      = "coredns-custom"
    namespace = "kube-system"
  }

  data = {
    "empty.override" = "# No custom CoreDNS directives.\n"
    "empty.server"   = "# No custom CoreDNS server blocks.\n"
  }
}
