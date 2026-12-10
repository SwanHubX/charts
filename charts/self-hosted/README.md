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

## Console (optional)

`console` is the optional SwanLab admin console sidecar, built from
[SwanHubX/SwanLab-Console](https://github.com/SwanHubX/SwanLab-Console) with the
`self-hosted` build target. It is deployed in the same release and namespace, and is
disabled by default; installing or upgrading with the defaults does not change the
rendered resources.

The Console is a management UI, not a second source of truth: all business changes go
through the existing SwanLab APIs, and no SwanLab data is stored locally. It runs as a
single replica and keeps sessions in process memory.

### Enable it

```yaml
console:
  enabled: true
  image:
    repository: repo.swanlab.cn/self-hosted/swanlab-console
    tag: 0.1.0-self-hosted          # published self-hosted image tag
  publicUrl: https://console.example.com
```

You must set at least one of:

| Value | Required when | Meaning |
|:--|:--|:--|
| `console.publicUrl` | Ingress disabled | Externally reachable origin, used for the session cookie scope and the activation redirect. |
| `console.ingress.host` | Ingress enabled | Dedicated host; `publicUrl` is derived as `<scheme>://<host>`. |

`console.image.tag` must be a published image tag built from the Console `self-hosted`
target (the reference rule is `<version>-self-hosted`). The Console has its own version
line, so it never inherits `appVersion`.

To expose the Console with an Ingress, use a host that is **not** the gateway host:

```yaml
console:
  ingress:
    enabled: true
    host: console.example.com
    className: nginx
    tls:
      - secretName: console-tls
        hosts:
          - console.example.com
    annotations: {}
```

### What it does and does not get

- **No Kubernetes permissions.** The chart creates no ServiceAccount, Role or
  RoleBinding for the Console, mounts no SA token (`automountServiceAccountToken:
  false`) and no kubeconfig. The Console never calls the Kubernetes API.
- **No injected credentials.** No super-admin API key, Admin Token or cluster
  credential is put into env vars or Secrets. The instance super-admin enters their own
  key at login; it is kept in process memory only.
- **Gateway relationship.** API calls go to the gateway internal entrypoint of this
  release (`http://<fullname>.<namespace>.svc.<clusterDomain>:<internal port>`), not
  directly to Server, Auth or House. The Console is not routed through the gateway at
  all, so it never hits the gateway `identify` middleware: it has its own session layer
  and its own host.
- **`/metrics` relationship.** The self-hosted Console's service status page reads the
  `/metrics` endpoint of the SwanLab Services directly (no Prometheus, no headless
  monitor Service, no Kubernetes API). Targets come from `console.metrics.targets`,
  defaulting to this release's Server, House and Auth Services. Values are reference
  values; multi-replica Services are polled through the Service VIP.
- **No self-upgrade.** The Console cannot upgrade itself or the release. Upgrades and
  rollbacks are done with `helm upgrade` / `helm rollback` on this chart. The Console
  pod restarts on upgrade and existing sessions are invalidated.

### Service-level metrics targets

The status page reads `/metrics` from the endpoints injected as
`CONSOLE_METRICS_TARGETS`. By default it points at this release's Server, House and
Auth Services (same namespace):

```yaml
console:
  metrics:
    enabled: true            # false: do not inject CONSOLE_METRICS_TARGETS
    targets: []              # empty: derive all three endpoints from chart fullnames
```

With the defaults, the rendered value is:

```json
[
  {"name": "Server", "url": "http://<fullname>-server:3000/metrics"},
  {"name": "House", "url": "http://<fullname>-house:3000/metrics"},
  {"name": "Auth", "url": "http://<fullname>-auth:3000/metrics"}
]
```

Each target is `{ name, url }`; `name` is unique and `url` must be an absolute
`http(s)` URL. Use `console.metrics.targets` to point at external Services, custom
ports or a subset of services:

```yaml
console:
  metrics:
    targets:
      - name: Server
        url: http://swanlab-server.monitoring.svc:3000/metrics
```

Set `console.metrics.enabled: false` to leave the variable unset; the status page then
shows "metrics endpoints not configured". It is a display-only setting: probes do not
depend on it, and an invalid value surfaces as a configuration error on the status page
rather than blocking readiness. Multi-replica Services are polled through the Service
VIP, so values are reference values, not exact aggregates.

### Probes and security

The container listens on port 3000 with `/healthz` (liveness) and `/readyz`
(readiness). It runs as non-root UID/GID 1001 with a read-only root filesystem, all
capabilities dropped, and writable `emptyDir` mounts for `/app/.next/cache` and `/tmp`.
`console.livenessProbe` / `console.readinessProbe` replace the default probe objects
entirely; keep the `httpGet` block when adjusting timings.

