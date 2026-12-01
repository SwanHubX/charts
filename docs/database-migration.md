# Database migrations

How the `self-hosted` chart applies PostgreSQL schema migrations, and what operators
must know before installing, upgrading, or rolling back a release.

Applies to chart `0.8.0` and later. The previous behavior — migrating from the
`swanlab-server` container command on every Pod start — is gone.

- [1. Why migrations left the container](#1-why-migrations-left-the-container)
- [2. Execution model](#2-execution-model)
- [3. Configuration](#3-configuration)
- [4. Installing](#4-installing)
- [5. Upgrading](#5-upgrading)
- [6. Rolling back](#6-rolling-back)
- [7. Migration file constraints](#7-migration-file-constraints)
- [8. Troubleshooting](#8-troubleshooting)
- [9. Known limitations](#9-known-limitations)
- [10. Command reference](#10-command-reference)

## 1. Why migrations left the container

Running `prisma migrate deploy` from the container command has three failure modes on
large databases:

1. Multiple replicas start at the same time and race for Prisma's advisory lock
   (`72707369`, 10-second acquire timeout): while one replica runs a long migration,
   other replicas time out waiting for the lock and crash-loop.
2. A Pod restart, eviction, or timeout mid-migration leaves an unfinished record in
   `_prisma_migrations` (`P3009`), causing subsequent Pod starts to fail repeatedly.
3. The container is considered ready before it listens on its port, so traffic reaches
   an application that is still migrating.

The chart therefore runs migrations once per release in a dedicated Job, keeps
application containers free of migration work, and gates Pod readiness on the schema.

## 2. Execution model

### 2.1 Where the Job runs

| Scenario | Job form | Name | Hook |
|:--|:--|:--|:--|
| Upgrade | hook | `<fullname>-server-migrate-r<revision>` | `pre-upgrade` |
| Fresh install, external PostgreSQL | hook | `<fullname>-server-migrate-r<revision>` | `pre-install` |
| Fresh install, chart-managed PostgreSQL | regular resource | `<fullname>-server-migrate-init` | none |

- Hooks run **before** any application Deployment is updated, so the previous version
  keeps serving traffic for the whole migration.
- The regular resource for chart-managed PostgreSQL exists because a `pre-install`
  hook cannot reach a database that is created by the same release, while a
  `post-install` hook only runs after resources are ready — which the schema gate
  prevents. As a normal resource it is created together with PostgreSQL, so
  `helm install --wait` terminates.
- Job names carry the release revision, so a retried upgrade always creates a new Job
  and never patches or replaces the previous attempt. `before-hook-creation` is not
  used: deleting a Job does not stop the DDL it started.
- `backoffLimit: 0` — a failed migration is never replayed automatically.
- Successful hook Jobs are deleted (`hook-succeeded`); failed ones are kept for
  inspection for 24 hours (`ttlSecondsAfterFinished: 86400`).
- The init Job of a chart-managed PostgreSQL install carries
  `helm.sh/resource-policy: keep`, so a later upgrade or uninstall cannot delete it
  while its DDL is still running. The same 24-hour TTL removes it.

### 2.2 What the Job does

```text
wait-for-postgres (init container, port probe)
  └── migrate
       ├── non-blocking pre-check on Prisma advisory lock 72707369 (pg_try_advisory_lock)
       ├── tag DATABASE_URL with per-Pod application_name (for SIGTERM cleanup)
       ├── prisma migrate deploy       (verbatim SQL execution + Prisma advisory lock 72707369)
       ├── prisma migrate status       (verification)
       └── node migrate.js             (data migrations)
```

The Job executes `swanlab-server`'s migrations verbatim via `prisma migrate deploy` —
it does not parse or match SQL, does not rewrite statements, and does not override
PostgreSQL connection timeout options (`statement_timeout` / `lock_timeout`). Schema
and locking behavior are owned by the server's migration SQL and database connection
configuration. `VERSION` is set from the chart's `appVersion` for `migrate.js`.

Data migrations run **once per release**, not on every Pod start as before. They must
be idempotent.

Prisma's built-in PostgreSQL advisory lock (`72707369`) serializes schema migrations.
Before invoking `prisma migrate deploy`, the Job runs a non-blocking
`pg_try_advisory_lock(72707369)` check and aborts immediately if another Job already
holds the lock — avoiding a blocking `pg_advisory_lock` wait that could otherwise form
a VirtualXID deadlock against an active `CREATE INDEX CONCURRENTLY` within
PostgreSQL's 1-second `deadlock_timeout`. Prisma's PostgreSQL engine splits migration
files into individual statements executed via simple queries, so non-transactional
statements such as `CREATE INDEX CONCURRENTLY` and `DROP INDEX CONCURRENTLY` work
natively in `prisma migrate deploy`.

Every migration command runs in its own process group with a per-Pod `application_name`
(`swanlab-migration-<pod-uid>`). If the Job receives `SIGTERM` or `SIGINT` (for
example when `activeDeadlineSeconds` expires or the Pod is evicted), the signal trap
terminates the local process group and calls `pg_terminate_backend` only for that
Pod's active PostgreSQL backends within the 60-second `terminationGracePeriodSeconds`
window, preventing orphaned DDL from continuing after the Pod exits.

### 2.3 Connection timeouts

The chart does not inject `statement_timeout` or `lock_timeout` into `DATABASE_URL`:

- If a migration intentionally acquires a lock or needs a custom `lock_timeout` /
  `statement_timeout`, declare it explicitly inside the server's `migration.sql` (for
  example `SET statement_timeout = 0;` / `RESET statement_timeout;`) or configure it on
  the database role / `primaryUrl`.
- If a managed PostgreSQL role enforces a short default `statement_timeout`, ensure
  long-running index builds either override it in SQL or connect with an appropriate
  timeout in `primaryUrl`.

### 2.4 Schema gate and probes

- The `wait-for-schema` init container polls `prisma migrate status` every 5 seconds
  with no timeout of its own: a Pod stays in `Init` during a long migration instead of
  restarting. It prints `prisma migrate status` output whenever the status changes and
  logs `Waiting for database migration...` while waiting.
- The gate is always rendered, including when `migration.enabled=false`.
- `prisma migrate status` also exits `0` when the database is **ahead** of the image
  (extra applied migrations), which is what makes application rollback work.
- `startupProbe` / `readinessProbe` / `livenessProbe` call `GET /api/health`
  (process health, not database health).

## 3. Configuration

```yaml
service:
  server:
    migration:
      enabled: true                  # default
      activeDeadlineSeconds: 7200    # default, 2 hours for the whole Job
      resources: {}                  # optional CPU/memory requests and limits
```

| Key | Default | Notes |
|:--|:--|:--|
| `enabled` | `true` | `false` removes the Job only. The schema gate stays, so the schema must be migrated externally. Migrations are **not** restored to container startup. |
| `activeDeadlineSeconds` | `7200` | Bounds the whole Job, including waiting for PostgreSQL. Must stay below `helm --timeout`. Minimum `60`. |
| `resources` | `{}` | Optional Kubernetes `requests`/`limits` for the `migrate` container. Recommended in clusters with strict `LimitRange` or memory pressure so long migrations are not evicted as BestEffort Pods. |

No other migration keys are accepted by `values.schema.json`; there is no separate
`priorityClassName` setting. The Job inherits the server's image pull Secrets,
security context, node selector, and tolerations.

## 4. Installing

### 4.1 External PostgreSQL

```bash
helm install swanlab-self-hosted swanlab/self-hosted -n self-hosted -f values.yaml \
  --wait --timeout 30m
```

The database, its credentials Secret, and image pull Secrets must already exist. The
migration Job runs as a `pre-install` hook, before anything else is created.

### 4.2 Chart-managed PostgreSQL

```bash
helm install swanlab-self-hosted swanlab/self-hosted -n self-hosted -f values.yaml \
  --wait --wait-for-jobs --timeout 30m
```

The init Job is a regular resource, so `--wait` waits for the application Deployments
(which wait for the schema), and `--wait-for-jobs` waits for the Job directly.

With the default `integrations.postgres.enabled=false` the chart runs PostgreSQL as a
single-replica Deployment (`strategy: Recreate`) backed by one PVC: no failover, no
replica, and a short outage whenever its Pod is replaced.

Without `--wait`, `helm install` returns before the migration finishes and reports
`deployed` even if the migration later fails. Check the Job:

```bash
kubectl -n self-hosted get jobs -l app.kubernetes.io/component=self-hosted-server-migrate
```

### 4.3 Render-and-apply (GitOps)

`helm template` renders the init Job for chart-managed PostgreSQL with a fixed name.
`kubectl apply` does not understand Helm hooks, so GitOps controllers must either
preserve the hook ordering themselves or run the migration separately. Re-applying a
completed Job fails on immutable fields; delete it first.

## 5. Upgrading

### 5.1 Before you start

1. Take a PostgreSQL snapshot or logical backup.
2. Point `primaryUrl` at the primary directly, not at a transaction pooler: Prisma's
   session advisory lock (`72707369`) requires a direct session connection.
3. Leave free disk space of roughly the largest index being built.
4. Close long-running transactions — `CREATE INDEX CONCURRENTLY` waits for every
   transaction that can still see the table:

   ```sql
   SELECT pid, state, now() - xact_start AS age, left(query, 80)
   FROM pg_stat_activity
   WHERE xact_start IS NOT NULL AND now() - xact_start > interval '5 min';
   ```

5. Set `--timeout` above `activeDeadlineSeconds` (2 hours by default), and run the
   release from a session that will not be killed by a CI runner limit.

The 2-hour default is a safety net, not a target: when a single statement runs longer,
the Job is stopped mid-DDL and a `CREATE INDEX CONCURRENTLY` can leave an `INVALID`
index behind. If one index build is expected to exceed it, raise
`activeDeadlineSeconds` and `--timeout` together before the upgrade, or build that
index manually outside the release.

### 5.2 Run the upgrade

```bash
helm upgrade swanlab-self-hosted swanlab/self-hosted -n self-hosted -f values.yaml \
  --timeout 3h
```

The previous version keeps serving until the new Pods become ready:

```text
pre-upgrade Job ──▶ Deployments roll ──▶ new Pods: ping ─▶ wait-for-schema ─▶ app ─▶ /api/health
                              └── old Pods keep receiving traffic until a new Pod is Ready
```

Do **not** pass `--atomic` (Helm 4: `--rollback-on-failure`) for an upgrade that
contains DDL: Helm rolls back workloads, not the schema. Rollback relies on the
previous image being able to run against the new schema.

### 5.3 Watch it

```bash
kubectl -n self-hosted get jobs -l app.kubernetes.io/component=self-hosted-server-migrate
kubectl -n self-hosted logs job/swanlab-self-hosted-server-migrate-r4 -c migrate -f
```

If Helm times out, the Job may still be running. Check it before retrying. A retry
creates a new revision Job, but the advisory lock makes it exit before executing DDL
while the previous migration is active. Wait for the previous Job to finish and inspect
its result before retrying.

## 6. Rolling back

`helm rollback` does not run the migration Job. The database keeps the newer schema and
the older image must tolerate it (see section 7). The new Pods pass `wait-for-schema`
because `prisma migrate status` exits `0` when the database is ahead of the image.

## 7. Migration file constraints

For migrations that ship with the server image:

- Every migration must stay compatible with the version that is still running during
  the upgrade: add tables, add nullable columns, build/drop indexes concurrently. No
  destructive renames or drops in the same release as the code change.
- For large tables, use non-blocking DDL (`CREATE [UNIQUE] INDEX CONCURRENTLY`,
  `DROP INDEX CONCURRENTLY`) and avoid long blocking `ALTER TABLE` or `UPDATE`
  backfills in schema migrations; `migrate.js` runs after the schema with the same
  deadline.
- If a migration needs specific session timeouts (such as `SET statement_timeout = 0;`
  for a long index build or `SET lock_timeout = '5s';` for sensitive DDL), set and
  `RESET` them explicitly in the migration SQL rather than relying on the chart.

## 8. Troubleshooting

### 8.1 Read the state first

```bash
kubectl -n self-hosted get jobs -l app.kubernetes.io/component=self-hosted-server-migrate
kubectl -n self-hosted logs job/<job-name> -c migrate --tail=50
kubectl -n self-hosted get pods -l app.kubernetes.io/service=server
```

`self-hosted-server-migrate` is `<chartName>-server-migrate`; it changes with
`nameOverride`.

### 8.2 Decision table

| Symptom | Action |
|:--|:--|
| Helm/CI timed out, Job still `Running` | Wait for the Job. When it completes, rerun the upgrade with a longer `--timeout`; recorded migrations are skipped. |
| Job failed on `statement_timeout` | The PostgreSQL server, role, or proxy enforces a statement timeout. Connect directly, set `statement_timeout=0` in `primaryUrl`'s `options=`, or override it inside the migration SQL. |
| Job failed with `P3009` (failed migrations found) | Verify the migration left no partial structure (or `INVALID` index), then run `prisma migrate resolve --rolled-back <name>` (8.3) and retry. |
| Interrupted index build left an `INVALID` index | Inspect it, `DROP INDEX CONCURRENTLY <index>`, resolve the failed record (`--rolled-back`), then retry. The chart never drops indexes. |
| Job failed with `Another migration is already running` / `P1002` (advisory lock `72707369`) | Another migration Job is still running, usually the previous attempt after a Helm timeout. Wait for it to finish, then retry; do not delete it. |
| Job stopped on `SIGTERM` / `activeDeadlineSeconds` | The Job terminated its PostgreSQL backends before exiting. Check `pg_stat_activity` if cleanup logged incomplete, clean up any `INVALID` index and `P3009` record, then raise `activeDeadlineSeconds` / `--timeout` before retrying. |
| New Pods stuck in `Init`, old Pods serving | The schema is not current. Inspect `wait-for-schema` and migration Job logs; the gate releases as soon as `migrate status` succeeds. |

### 8.3 One-off repair commands

Run with the target release's server image. `kubectl run` avoids depending on a local
Prisma installation:

```bash
# Clear an unresolved failed migration record (P3009)
kubectl -n self-hosted run swanlab-migrate-repair --rm -i --restart=Never \
  --image=<swanlab-server image> \
  --env="DATABASE_URL=<primary connection string>" \
  -- npx --no-install prisma migrate resolve --rolled-back <migration_name>

# Baseline a database that has no _prisma_migrations table
kubectl -n self-hosted run swanlab-migrate-baseline --rm -i --restart=Never \
  --image=<swanlab-server image> \
  --env="DATABASE_URL=<primary connection string>" \
  -- bash -c '
    set -euo pipefail
    BASELINE="<last migration directory name>"
    for dir in $(ls -1 prisma/migrations | sort); do
      [ -d "prisma/migrations/${dir}" ] || continue
      npx --no-install prisma migrate resolve --applied "${dir}"
      [ "${dir}" = "${BASELINE}" ] && break
    done
  '
```

With `migration.enabled=false`, schema and data migrations are yours to run; the chart
still gates Pods on a current schema.

## 9. Known limitations

- Successful hook Jobs are deleted as soon as they finish (`hook-succeeded`), so their
  logs are gone; a failed run keeps its logs for 24 hours, and the init Job of a
  chart-managed install keeps them for the same period. If you need an audit trail,
  collect the Pod logs before the next upgrade.
- The init Job of a chart-managed PostgreSQL install survives `helm uninstall` until
  its TTL expires.
- No automatic handling of `INVALID` indexes and no `priorityClassName`.
- The schema gate only checks `prisma migrate status`. With `migration.enabled=false`
  or during a chart-managed fresh install, it cannot tell whether `migrate.js` has
  completed.
- Rollback is workload-only. Database rollback is not supported.
- Prisma's advisory lock (`72707369`) covers `prisma migrate deploy` only; `migrate.js`
  runs afterward and must remain idempotent.

## 10. Command reference

| Task | Command |
|:--|:--|
| List migration Jobs | `kubectl -n <ns> get jobs -l app.kubernetes.io/component=<chartName>-server-migrate` |
| Follow a run | `kubectl -n <ns> logs job/<job> -c migrate -f` |
| Migration status (in a server Pod) | `kubectl -n <ns> exec deploy/<fullname>-server -- npx --no-install prisma migrate status` |
| Recorded migrations | `psql "$DATABASE_URL" -c 'select migration_name, finished_at, rolled_back_at from _prisma_migrations order by migration_name;'` |
| Long transactions | `psql "$DATABASE_URL" -c "select pid, now()-xact_start, left(query,80) from pg_stat_activity where xact_start is not null and now()-xact_start > interval '5 min';"` |
| Invalid indexes | `psql "$DATABASE_URL" -c "select c.relname from pg_index i join pg_class c on c.oid=i.indexrelid where not i.indisvalid;"` |
