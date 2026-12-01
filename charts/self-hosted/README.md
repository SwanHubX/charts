# Self-Hosted

A Helm chart for deploying self-hosted swanlab.

You can install the chart with the command:

```bash
helm repo add swanlab https://helm.swanlab.cn
helm install swanlab-self-hosted swanlab/self-hosted
```

## Database migrations

Schema migrations run in a dedicated Helm hook Job using the server image:

- Upgrades: `pre-upgrade`, before any business Deployment is updated.
- Fresh installs with external PostgreSQL: `pre-install`. The database, its existing
  credentials Secret, and image pull Secrets must already be available.
- Fresh installs with chart-managed PostgreSQL: a regular (non-hook) Job named
  `<fullname>-migrate-init`, created together with PostgreSQL. Because it is a normal
  resource and not a `post-install` hook, `helm install --wait` (and `--wait-for-jobs`)
  waits for it instead of deadlocking against the schema gate. It is not rendered on
  upgrades, and `helm.sh/resource-policy: keep` prevents an upgrade (or an uninstall)
  from deleting it while its DDL is still running; the 7-day TTL removes it afterwards.

Set a Helm timeout longer than `service.server.migration.activeDeadlineSeconds`
(default: 14400 seconds / 4 hours for the entire Job, not each SQL file):

```bash
helm upgrade swanlab-self-hosted swanlab/self-hosted \
  -n self-hosted -f values.yaml --timeout 5h
```

The Job deadline counts waiting for PostgreSQL and every SQL file together, and it
is bounded by the Helm timeout as well: raise both for a database with huge tables.
A Helm rollback reverts workloads, not the schema, so do not use `--atomic` for an
upgrade that contains DDL -- the previous image must run against the new schema.

Only two migration settings are exposed:

```yaml
service:
  server:
    migration:
      enabled: true
      activeDeadlineSeconds: 14400
```

The Job compares directories in the image's `prisma/migrations/` with successful
records in `_prisma_migrations` (including databases with no migration history).
It executes pending SQL files in order with `prisma db execute`, then records each
success using `prisma migrate resolve --applied`. It does not parse the CLI's
human-readable status output, change migration SQL, detect schema drift, or replay
manual changes outside the migration directory.

Each statement is executed with the connection options it needs, so a migration
never blocks the Pods that are still serving traffic:

- A file whose entire content is a single `CREATE [UNIQUE] INDEX CONCURRENTLY`
  statement runs with `statement_timeout=0`; a multi-hour index build is not
  cancelled by a role or proxy timeout.
- Every other statement keeps the server's `statement_timeout` but adds
  `lock_timeout=5s`: if an `ALTER TABLE` cannot get its lock immediately, the Job
  fails within seconds instead of queueing behind it and stalling application queries.

If `primaryUrl` already carries `options=`, the Job does not add a second one. That
URL then owns both timeouts and must set `statement_timeout=0` itself for concurrent
index builds.

After verifying the schema status, `node migrate.js` performs application data migrations with the chart's `appVersion`
in `VERSION`; this step always runs when the migration Job is enabled.

Server containers only start the application. A `wait-for-schema` initContainer
always checks `prisma migrate status`, including when the Job is disabled or hooks
are skipped. It keeps waiting without a separate timeout: the Pod stays in Init
until the schema is ready, rather than restarting its initContainer during a long
migration. If a migration fails or is skipped, inspect the Job and perform the
required migrations; the server will not start on an outdated schema.
Startup, readiness, and liveness probes use `/api/health` (process health,
not database health). The schema gate does not check completion of data migrations.
If `service.server.migration.enabled=false`, run schema and data migrations externally
before updating business services; disabling the hook does not restore startup-time
migrations. GitOps controllers must preserve the hook ordering or orchestrate the
migration Job separately.

### Before upgrading

1. Take a PostgreSQL snapshot or logical backup. An interrupted index build is
   recoverable, an interrupted `ALTER TABLE` is not always.
2. Point `primaryUrl` at the primary directly, not at a transaction pooler. Poolers
   rewrite or drop `options=`, which is what carries `statement_timeout=0` for
   concurrent index builds.
3. Leave free disk space of roughly the largest index being built, so
   `CREATE INDEX CONCURRENTLY` does not run out of space and leave an invalid index.
4. Close long-running transactions. `CREATE INDEX CONCURRENTLY` waits for every
   transaction that can still see the table, and a forgotten `idle in transaction`
   session stalls the build for as long as it lives:

   ```sql
   SELECT pid, state, now() - xact_start AS age, left(query, 80)
   FROM pg_stat_activity
   WHERE xact_start IS NOT NULL AND now() - xact_start > interval '5 min';
   ```

### Failure handling

Failed Jobs are retained (7 days, then removed by TTL); successful Jobs are deleted.
The Job is named after the release revision, so every attempt has its own Job:

```bash
kubectl -n self-hosted get jobs -l app.kubernetes.io/component=self-hosted-server-migrate
kubectl -n self-hosted logs job/swanlab-self-hosted-server-migrate-r1 -c migrate
```

The first install of a release with chart-managed PostgreSQL uses `...-migrate-init`
instead of a revision-suffixed name.

The fixed `backoffLimit: 0` prevents automatic DDL retries. Before retrying a release:

- A Helm timeout does not necessarily stop the Job. Check its status and logs first.
  Do not rerun an upgrade while it is still migrating: a new attempt creates a new
  revision-suffixed Job, so it would migrate concurrently with the running one.
  If the Job finished successfully, retry the same target version with a longer
  Helm timeout; recorded migrations are skipped.
- Repair unresolved failed Prisma records manually. The Job refuses to proceed while
  any such record exists.
- If an interrupted concurrent index build left an INVALID index, inspect and drop
  that index with `DROP INDEX CONCURRENTLY` before retrying. The chart never drops
  indexes on its own.
- If a non-index migration fails with `canceling statement due to lock timeout`, an
  open transaction is holding a conflicting lock. Find and end it, then retry; the
  Job deliberately fails fast instead of waiting behind it.
- If SQL succeeded but recording it failed, run `prisma migrate resolve --applied
  <migration-name>` manually **before** rerunning the Job; do not replay that SQL.
  SQL execution and migration bookkeeping are separate operations, not an atomic pair.

Do not run concurrent migration/release processes. Long-running migrations require
an uninterrupted release runner instead of a CI job with a short timeout. The Job
inherits the server's image pull Secrets, security context, node selector, and
tolerations. It has no separate priority or resource settings.
Upgrades run migrations while old Pods remain active, so migration SQL
must be backward-compatible with the currently running application.
