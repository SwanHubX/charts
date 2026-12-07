SwanLab Official Open Source Helm Repository. 
[Helm](https://helm.sh/) is required to use and operate these charts. You can add the SwamLab Helm Repository like below:

```bash
helm repo add swanlab https://helm.swanlab.cn
```

Documentation and the default values.yaml can be found in relevant chart repository:

- [Traefik Proxy](https://github.com/SwanHubX/charts/tree/main/charts/traefik-proxy): A Helm chart for deploying [Traefik Proxy](https://github.com/traefik/traefik/).
- [Self Hosted](https://github.com/SwanHubX/charts/tree/main/charts/self-hosted): A Helm chart for deploying self-hosted swanlab.
  Its [database migration guide](https://github.com/SwanHubX/charts/blob/main/docs/database-migration.md) describes how schema migrations are applied during install, upgrade, and rollback.