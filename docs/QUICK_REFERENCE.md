# Quick Reference: Shared Infrastructure

Connection details for consuming apps. Passwords come from `terraform.secret.tfvars` locally or GitHub Secrets in CI. Output names for `terraform_remote_state` are in `terraform/outputs.tf`.

Hostnames below use `<base_domain>` for the public domain (`base_domain`).

## Internal Endpoints

| Service | Address (in cluster) | Credentials |
|---------|----------------------|-------------|
| PostgreSQL | `postgres.infra-production.svc.cluster.local:5432` | user `postgres`, `pg_password` |
| RabbitMQ (AMQP) | `rabbitmq.infra-production.svc.cluster.local:5672` | user `admin`, `rabbit_password` |
| Redis | `redis.infra-production.svc.cluster.local:6379` | `redis_password` |
| Typesense | `http://typesense.infra-production.svc.cluster.local:8108` | `typesense_api_key` |
| Keycloak | `http://keycloak.infra-production.svc.cluster.local:8080` | admin user `keycloak_admin_user`, `keycloak_admin_password` |
| Ollama | `http://ollama.infra-production.svc.cluster.local:11434` | none |
| Alloy OTLP | gRPC `grafana-alloy.monitoring.svc.cluster.local:4317`, HTTP `http://grafana-alloy.monitoring.svc.cluster.local:4318` | none |

## Connection Strings

```
postgres://postgres:PASSWORD@postgres.infra-production.svc.cluster.local:5432/staging_myapp
amqp://admin:PASSWORD@rabbitmq.infra-production.svc.cluster.local:5672/staging
redis://:PASSWORD@redis.infra-production.svc.cluster.local:6379/0
http://typesense.infra-production.svc.cluster.local:8108
```

Redis: always DB `0`. Isolate with key prefixes, not DB numbers.

## Public Management UIs

| UI | URL |
|----|-----|
| Keycloak | `https://keycloak.<base_domain>` |
| RabbitMQ management | `https://rabbit.<base_domain>` |
| Typesense dashboard | `https://typesense.<base_domain>` |
| Typesense API (public) | `https://typesense-api.<base_domain>` |
| Redis Insight | `https://redisinsight.<base_domain>` |
| Headlamp | `https://k8s.<base_domain>` |

## Naming Conventions

| Resource | Pattern | Example |
|----------|---------|---------|
| PostgreSQL DB | `{env}_{app}` | `staging_devoverflow` |
| RabbitMQ vhost | `staging` / `production` or `{env}-{app}` | `staging-devoverflow` |
| Redis key prefix | `{env}:{app}:` | `staging:overflow:` |
| Typesense collection | `{env}_{app}_{name}` | `staging_devoverflow_questions` |

Apps create their own databases, vhosts and collections. They never reuse another app's names.

## Secrets in Application Namespaces

```bash
kubectl create secret generic postgres-password -n apps-staging --from-literal=password='...'
kubectl create secret generic rabbitmq-password -n apps-staging --from-literal=password='...'
kubectl create secret generic redis-password    -n apps-staging --from-literal=password='...'
kubectl create secret generic typesense-api-key -n apps-staging --from-literal=api-key='...'
```

Use the same pattern in `apps-production`.
