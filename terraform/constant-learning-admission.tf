# ====================================================================================
# CONSTANT LEARNING WORKLOAD ADMISSION (constant-learning-poc T19, ARCH-49)
# ====================================================================================
# Disabled by default: with constant_learning_admission_enabled = false nothing is
# created. Installation on the live cluster belongs to T14 and the owner.
# The policy limits what the release ServiceAccount may change on the Deployment
# constant-learning: the image digest and the release annotations, nothing else.
# This file has no dependency on the rest of the root module, so the tests evaluate
# it alone. The field lists are checked against the Kubernetes v1.30 API schema.
# ====================================================================================

variable "constant_learning_admission_enabled" {
  description = "Create the Constant Learning release admission policy. When false nothing is created."
  type        = bool
  default     = false
}

locals {
  constant_learning_admission_name = "constant-learning-release-workload"

  constant_learning_spec_fields = sort([
    "minReadySeconds", "paused", "progressDeadlineSeconds", "replicas", "revisionHistoryLimit",
    "selector", "strategy",
  ])

  constant_learning_pod_spec_fields = sort([
    "activeDeadlineSeconds", "affinity", "automountServiceAccountToken", "dnsConfig", "dnsPolicy",
    "enableServiceLinks", "ephemeralContainers", "hostAliases", "hostIPC", "hostNetwork", "hostPID",
    "hostUsers", "hostname", "hostnameOverride", "imagePullSecrets", "initContainers", "nodeName", "nodeSelector", "os",
    "overhead", "preemptionPolicy", "priority", "priorityClassName", "readinessGates", "resourceClaims",
    "resources", "restartPolicy", "runtimeClassName", "schedulerName", "schedulingGates", "securityContext",
    "serviceAccount", "serviceAccountName", "setHostnameAsFQDN", "shareProcessNamespace", "subdomain",
    "terminationGracePeriodSeconds", "tolerations", "topologySpreadConstraints", "volumes",
  ])

  constant_learning_container_fields = sort([
    "args", "command", "env", "envFrom", "imagePullPolicy", "lifecycle", "livenessProbe", "name",
    "ports", "readinessProbe", "resizePolicy", "resources", "restartPolicy", "restartPolicyRules", "securityContext",
    "startupProbe", "stdin", "stdinOnce", "terminationMessagePath", "terminationMessagePolicy", "tty",
    "volumeDevices", "volumeMounts", "workingDir",
  ])

  constant_learning_template_metadata_fields = sort([
    "creationTimestamp", "deletionGracePeriodSeconds", "deletionTimestamp", "finalizers", "generateName",
    "generation", "labels", "managedFields", "name", "namespace", "ownerReferences", "resourceVersion",
    "selfLink", "uid",
  ])

  # Property names that are reserved words in CEL.
  constant_learning_cel_names = { namespace = "__namespace__" }

  # Rules whose field the v1.30 type checker does not know: overhead, and fields added in later
  # versions. They are read through dyn(), so one policy is free of warnings on every version.
  constant_learning_untyped_rules = [
    "template.spec.hostnameOverride", "template.spec.overhead", "template.spec.resources",
    "container.restartPolicyRules",
  ]

  # Fields that must not change, as rule name => path below object and oldObject.
  constant_learning_unchanged_fields = concat(
    [for f in local.constant_learning_spec_fields : { rule = "spec.${f}", path = "spec.${f}" }],
    [for f in local.constant_learning_pod_spec_fields : {
      rule = "template.spec.${f}", path = "spec.template.spec.${f}"
    }],
    [for f in local.constant_learning_container_fields : {
      rule = "container.${f}", path = "spec.template.spec.containers[0].${f}"
    }],
    [for f in local.constant_learning_template_metadata_fields : {
      rule = "template.metadata.${f}"
      path = "spec.template.metadata.${lookup(local.constant_learning_cel_names, f, f)}"
    }],
  )

  constant_learning_protected_metadata_fields = [
    for f in ["labels", "ownerReferences", "finalizers"] : { rule = "metadata.${f}", path = "metadata.${f}" }
  ]

  # Annotations a release may add or change.
  constant_learning_release_annotations = "'constant-learning.github.io/commit', 'olympus.dev/approval-id', 'olympus.dev/operation-key'"
  # Written by the legacy release route. A release may only remove it.
  constant_learning_run_number_annotation = "'constant-learning.github.io/run-number'"
  # Written by client-side kubectl apply on the Deployment.
  constant_learning_last_applied_annotation = "'kubectl.kubernetes.io/last-applied-configuration'"

  # CEL roots per unchanged field: dyn() where the typed schema has no such property.
  constant_learning_field_roots = {
    for field in local.constant_learning_unchanged_fields : field.rule => (
      contains(local.constant_learning_untyped_rules, field.rule)
      ? { new = "dyn(object)", old = "dyn(oldObject)" }
      : { new = "object", old = "oldObject" }
    )
  }

  constant_learning_validations = concat(
    [
      {
        rule       = "containers"
        expression = "object.spec.template.spec.containers.size() == 1 && oldObject.spec.template.spec.containers.size() == 1 && object.spec.template.spec.containers[0].name == 'constant-learning' && oldObject.spec.template.spec.containers[0].name == 'constant-learning'"
      },
      {
        rule       = "image"
        expression = "object.spec.template.spec.containers.all(c, c.image.matches(r'^ghcr\\.io/heliospersonal/constant-learning@sha256:[0-9a-f]{64}$'))"
      },
    ],
    [for field in local.constant_learning_unchanged_fields : {
      rule       = field.rule
      expression = "has(${local.constant_learning_field_roots[field.rule].old}.${field.path}) == has(${local.constant_learning_field_roots[field.rule].new}.${field.path}) && (!has(${local.constant_learning_field_roots[field.rule].new}.${field.path}) || ${local.constant_learning_field_roots[field.rule].new}.${field.path} == ${local.constant_learning_field_roots[field.rule].old}.${field.path})"
    }],
    [
      {
        rule       = "template.metadata.annotations"
        expression = "variables.newTemplateAnnotations.all(k, k in [${local.constant_learning_release_annotations}] || (k in variables.oldTemplateAnnotations && variables.oldTemplateAnnotations[k] == variables.newTemplateAnnotations[k])) && variables.oldTemplateAnnotations.all(k, k in [${local.constant_learning_release_annotations}, ${local.constant_learning_run_number_annotation}] || k in variables.newTemplateAnnotations)"
      },
      {
        rule       = "metadata.annotations"
        expression = "variables.newAnnotations.all(k, k in [${local.constant_learning_release_annotations}, ${local.constant_learning_last_applied_annotation}] || (k in variables.oldAnnotations && variables.oldAnnotations[k] == variables.newAnnotations[k])) && variables.oldAnnotations.all(k, k in [${local.constant_learning_release_annotations}, ${local.constant_learning_last_applied_annotation}, ${local.constant_learning_run_number_annotation}] || k in variables.newAnnotations)"
      },
    ],
    [for field in local.constant_learning_protected_metadata_fields : {
      rule       = field.rule
      expression = "has(oldObject.${field.path}) == has(object.${field.path}) && (!has(object.${field.path}) || object.${field.path} == oldObject.${field.path})"
    }],
  )

  constant_learning_admission_objects = {
    policy = {
      apiVersion = "admissionregistration.k8s.io/v1"
      kind       = "ValidatingAdmissionPolicy"
      metadata   = { name = local.constant_learning_admission_name }
      spec = {
        failurePolicy = "Fail"
        matchConstraints = {
          resourceRules = [{
            apiGroups   = ["apps"]
            apiVersions = ["v1"]
            resources   = ["deployments"]
            operations  = ["UPDATE"]
          }]
        }
        matchConditions = [
          { name = "request-name", expression = "request.name == 'constant-learning'" },
          {
            name       = "release-identity"
            expression = "request.userInfo.username == 'system:serviceaccount:apps-production:constant-learning-release'"
          },
        ]
        variables = [
          {
            name       = "newTemplateAnnotations"
            expression = "has(object.spec.template.metadata.annotations) ? object.spec.template.metadata.annotations : {}"
          },
          {
            name       = "oldTemplateAnnotations"
            expression = "has(oldObject.spec.template.metadata.annotations) ? oldObject.spec.template.metadata.annotations : {}"
          },
          {
            name       = "newAnnotations"
            expression = "has(object.metadata.annotations) ? object.metadata.annotations : {}"
          },
          {
            name       = "oldAnnotations"
            expression = "has(oldObject.metadata.annotations) ? oldObject.metadata.annotations : {}"
          },
        ]
        validations = [for v in local.constant_learning_validations : {
          expression = v.expression
          message    = "constant-learning release policy: ${v.rule} is outside the release contract"
        }]
      }
    }

    binding = {
      apiVersion = "admissionregistration.k8s.io/v1"
      kind       = "ValidatingAdmissionPolicyBinding"
      metadata   = { name = local.constant_learning_admission_name }
      spec = {
        policyName        = local.constant_learning_admission_name
        validationActions = ["Deny"]
        matchResources = {
          namespaceSelector = {
            matchLabels = { "kubernetes.io/metadata.name" = "apps-production" }
          }
        }
      }
    }
  }

  constant_learning_admission_manifests = {
    for k, v in local.constant_learning_admission_objects : k => v if var.constant_learning_admission_enabled
  }
}

resource "kubernetes_manifest" "constant_learning_admission" {
  for_each = local.constant_learning_admission_manifests

  manifest = each.value
}
