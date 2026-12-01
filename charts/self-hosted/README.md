# Self-Hosted

A Helm chart for deploying self-hosted swanlab.

```bash
helm repo add swanlab https://helm.swanlab.cn
helm install swanlab-self-hosted swanlab/self-hosted
```

## Database migrations

Schema migrations run once per release in a dedicated Job built from the server image,
before any application Deployment is updated. The previous version keeps serving while
it runs, and application containers only start the app and wait for a current schema.

| Scenario | Job | Trigger |
|:--|:--|:--|
| Upgrade | `<fullname>-server-migrate-r<revision>` | `pre-upgrade` hook |
| Fresh install, external PostgreSQL | `<fullname>-server-migrate-r<revision>` | `pre-install` hook |
| Fresh install, chart-managed PostgreSQL | `<fullname>-server-migrate-init` | regular resource |

```yaml
service:
  server:
    migration:
      enabled: true                  # false: migrations are managed externally
      activeDeadlineSeconds: 7200    # keep helm --timeout above this
      resources: {}                  # optional CPU/memory requests and limits
```

Full documentation — execution model, timeouts, install/upgrade/rollback,
migration guidelines, and failure handling:
[docs/database-migration.md](https://github.com/SwanHubX/charts/blob/main/docs/database-migration.md).

Do not use `--atomic` (Helm 4: `--rollback-on-failure`) for an upgrade that contains
DDL: Helm rolls back workloads, not the schema.
