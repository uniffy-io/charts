# Uniffy Helm chart

This chart installs [Uniffy](https://uniffy.io) into one namespace of a Kubernetes cluster. It runs the backend, the workers, the browser app, Valkey and, if you turn on calls, LiveKit. For small installations it can also run PostgreSQL, object storage and Meilisearch.

The [installation guide](https://uniffy.io/docs/deployment/install-kubernetes/) describes every step in detail. This page is a short version with the reference for the chart.

## Requirements

- Kubernetes 1.30 or later with a storage class
- Helm 3.8 or later
- Uniffy 0.0.10 or later
- A Gateway with an HTTPS listener for your hostname
- A DNS record that points the hostname at the Gateway
- PostgreSQL 18, S3 compatible object storage and Meilisearch, or the [data stores of this chart](#data-stores)

## Install

1. Prepare your [data stores](https://uniffy.io/docs/deployment/install-kubernetes/#1-prepare-the-data-stores), or let the chart run them. See [Small installation](#small-installation).

2. Create a Secret named `uniffy-secret` with the keys from [Secrets](#secrets).

3. Create a `values.yaml`:

   ```yaml
   hostname: uniffy.example.com

   gateway:
     parentRef: { name: public, namespace: gateways }

   postgres:
     external:
       host: postgres-rw.data.svc

   storage:
     external:
       endpoint: https://s3.eu-central-1.amazonaws.com
       region: eu-central-1
       bucket: acme-uniffy

   search:
     external:
       url: http://meilisearch.data.svc:7700

   config:
     UNIFFY_ALLOW_PUBLIC_REGISTRATION: "false"
     UNIFFY_ALLOW_ORG_CREATION: "operators_only"
     UNIFFY_TRUSTED_PROXY_HOPS: "1"

   networkPolicy:
     gateway:
       peers: [{ namespaceSelector: { matchLabels: { kubernetes.io/metadata.name: gateways } } }]
   ```

4. Install the chart and run its tests:

   ```bash
   helm upgrade --install uniffy oci://ghcr.io/uniffy-io/charts/uniffy \
     -n uniffy -f values.yaml
   helm test uniffy -n uniffy
   ```

### Small installation

The chart can run every data store. This suits tests, labs and small teams, up to about two organizations with 20 people together. It needs 4 processors, 8 GB of memory and 120 GB of disk space.

```bash
kubectl create namespace uniffy
kubectl -n uniffy create secret generic uniffy-secret \
  --from-literal=UNIFFY_MASTER_KEY="$(openssl rand -base64 32)" \
  --from-literal=UNIFFY_JWT_SECRET_KEY="$(openssl rand -hex 32)"
```

```yaml
hostname: uniffy.example.com

gateway:
  parentRef: { name: public, namespace: gateways }

postgres: { enabled: true }
storage: { enabled: true }
search: { enabled: true }
calls: { enabled: true }

config:
  UNIFFY_ALLOW_PUBLIC_REGISTRATION: "false"
  UNIFFY_ALLOW_ORG_CREATION: "operators_only"
  UNIFFY_TRUSTED_PROXY_HOPS: "1"
```

The chart generates all other passwords. Each store is one pod with one volume, without a second copy and without backups. Read [Backups](#backups) before you keep data there that you need.

## Configuration

[values.yaml](values.yaml) describes every value. The installation stops if a value is wrong or unknown, and the message names the value.

Application settings go under `config`. See [Environment variables](https://uniffy.io/docs/deployment/configure/). A change restarts the app.

### Gateway

The chart creates an `HTTPRoute` on the Gateway in `gateway.parentRef`. The Gateway must use HTTP/2 to the backend, forward responses without buffering, and keep idle connections open.

The chart is tested with Envoy Gateway 1.10, Traefik 3.8 and NGINX Gateway Fabric 2.9. [Gateway configuration](https://uniffy.io/docs/deployment/install-kubernetes/#gateway-configuration) contains the manifests for Traefik on k3s and for NGINX.

To create your own routes, set `gateway.enabled: false` and use [httproute.yaml](templates/routing/httproute.yaml) as a reference.

### Data stores

For each store, use your own server under `external`, or set `enabled: true`. Setting both stops the installation.

| Values | Runs | Settings under `config` |
|---|---|---|
| `postgres` | PostgreSQL 18 | Parameters of `postgresql.conf` |
| `storage` | RustFS | Environment variables of RustFS |
| `search` | Meilisearch | Environment variables of Meilisearch |

The chart creates the database, the bucket, the search key and one login for each process. [files/storage](files/storage) contains the rights at the object storage. You can use them as a template for your own.

Every start sets the logins and rights again. Nobody can reach a store from outside the release, and the connections inside the cluster are not encrypted. The administrators of PostgreSQL and RustFS exist only inside their pods.

To give a store more room, change its settings and its resources together:

```yaml
postgres:
  enabled: true
  config:
    max_connections: 800
    shared_buffers: 1GB
  resources:
    requests: { cpu: 500m, memory: 2Gi }
    limits: { memory: 4Gi }
storage:
  enabled: true
  persistence: { size: 200Gi }
```

- `max_connections` must cover 100 connections for each pod of the API, core and egress.
- Keep `MEILI_MAX_INDEXING_MEMORY` at a third of the memory limit of Meilisearch.
- Choose the size of a volume before the installation. The chart cannot change it later.
- A change restarts the store, and the app is not available for a few seconds.

Open `psql` as the superuser:

```bash
kubectl -n uniffy exec -it uniffy-postgres-0 -c postgres -- psql uniffy
```

### Backups

The chart creates no backups. Save the database, the files and `UNIFFY_MASTER_KEY`, and store them outside the cluster:

```bash
kubectl -n uniffy exec uniffy-postgres-0 -c postgres -- \
  pg_dump -Fc uniffy > uniffy.dump
kubectl -n uniffy exec uniffy-storage-0 -c storage -- \
  tar -C /data -cf - uniffy-files > uniffy-files.tar
```

To restore, stop the backend and the workers first. The first command replaces the whole database:

```bash
kubectl -n uniffy exec -i uniffy-postgres-0 -c postgres -- \
  pg_restore --clean --if-exists --create --exit-on-error --dbname=postgres < uniffy.dump
kubectl -n uniffy exec -i uniffy-storage-0 -c storage -- \
  tar -C /data -xf - < uniffy-files.tar
kubectl -n uniffy rollout restart statefulset uniffy-storage
```

The search index needs no backup. Uniffy builds it again from PostgreSQL.

To move to your own PostgreSQL later, create the four users there, restore the dump and switch to `postgres.external`.

### Calls

Calls are off by default. Turn them on and open port 443/udp:

```yaml
calls:
  enabled: true
```

Audio and video go directly to the Service `uniffy-livekit-media`, not through your Gateway. Browsers find it by the hostname of the app. If this Service has a different public address than your Gateway, create a DNS record for it and set the hostname:

```yaml
calls:
  enabled: true
  hostname: calls.example.com
```

[Calls](https://uniffy.io/docs/deployment/calls/) describes AWS and other cloud providers, MetalLB, node ports, networks that block UDP, several LiveKit pods, and your own TURN or LiveKit server.

Instead of a hostname you can set a fixed IPv4 address in `calls.media.externalIP`. Browsers then connect to LiveKit without its relay. This works with one replica only, and the value must be changed when the address changes. For a private address, also set `calls.media.udpPort: 7882`, because browsers refuse port 443 on private addresses.

### Existing services

- **Valkey.** Set `valkey.enabled: false` and `valkey.external`. Version 9.1 or later is required for separate logins. [files/valkey](files/valkey) contains the users.
- **LiveKit.** Set `livekit.enabled: false` and `livekit.external`.
- **Single logins.** Set `credentials: shared` under `external` for a store that offers only one login. Use the Secret key without the process name, for example `UNIFFY_POSTGRES_PASSWORD`. All processes then have the same access to this store.

### Replicas and resources

Each workload accepts `replicas`, `resources`, `nodeSelector`, `tolerations`, `affinity`, `podLabels` and `podAnnotations`. Set `replicas: null` if an autoscaler controls the number of pods.

## Secrets

Create `uniffy-secret` in the namespace of the release. Use only letters and digits in the passwords for PostgreSQL and Valkey.

| Key | Required |
|---|---|
| `UNIFFY_MASTER_KEY` | Always. Create it with `openssl rand -base64 32` |
| `UNIFFY_JWT_SECRET_KEY` | Always. Create it with `openssl rand -hex 32` |
| `UNIFFY_POSTGRES_MIGRATION_PASSWORD`, `UNIFFY_POSTGRES_PASSWORD_API`, `UNIFFY_POSTGRES_PASSWORD_CORE`, `UNIFFY_POSTGRES_PASSWORD_EGRESS` | With your own PostgreSQL |
| `UNIFFY_S3_ACCESS_KEY_*` and `UNIFFY_S3_SECRET_KEY_*` for `API`, `CORE`, `EGRESS`, `MEDIA`, `MIGRATE` | With your own object storage |
| `UNIFFY_MEILISEARCH_API_KEY`, `UNIFFY_MEILISEARCH_MASTER_KEY` | With your own Meilisearch |
| `UNIFFY_INITIAL_ADMIN_PASSWORD`, `UNIFFY_INITIAL_PLATFORM_ADMIN_PASSWORD` | To create the first accounts without the setup page |
| `UNIFFY_SMTP_PASSWORD` | With `config.UNIFFY_SMTP_USERNAME` |
| `UNIFFY_TURN_SHARED_SECRET` | With `calls.turn.urls` |
| `UNIFFY_LIVEKIT_API_SECRET` | With your own LiveKit |
| `UNIFFY_VALKEY_PASSWORD_API`, `UNIFFY_VALKEY_PASSWORD_CORE`, `UNIFFY_VALKEY_PASSWORD_EGRESS`, `UNIFFY_VALKEY_PASSWORD_MEDIA` | With your own Valkey |
| `UNIFFY_LIVEKIT_VALKEY_PASSWORD` | With calls and your own Valkey |
| `UNIFFY_GOOGLE_CALENDAR_CLIENT_SECRET`, `UNIFFY_MICROSOFT_CALENDAR_CLIENT_SECRET` | With the client ID under `config` |
| `UNIFFY_STRIPE_API_KEY`, `UNIFFY_STRIPE_WEBHOOK_SECRET` | With `config.UNIFFY_BILLING_PROVIDER: stripe` |

> [!CAUTION]
> Back up `UNIFFY_MASTER_KEY` outside the cluster. Stored secrets cannot be decrypted without it.

### Generated secrets

The chart generates the passwords that only its own pods use, and keeps them across upgrades:

- `uniffy-valkey` contains `UNIFFY_VALKEY_PASSWORD_API`, `UNIFFY_VALKEY_PASSWORD_CORE`, `UNIFFY_VALKEY_PASSWORD_EGRESS` and `UNIFFY_VALKEY_PASSWORD_MEDIA`.
- `uniffy-livekit` contains `UNIFFY_LIVEKIT_API_SECRET` and `UNIFFY_LIVEKIT_VALKEY_PASSWORD`. It exists only with calls.
- `uniffy-postgres` contains `UNIFFY_POSTGRES_MIGRATION_PASSWORD`, `UNIFFY_POSTGRES_PASSWORD_API`, `UNIFFY_POSTGRES_PASSWORD_CORE` and `UNIFFY_POSTGRES_PASSWORD_EGRESS`. It exists only with `postgres.enabled`.
- `uniffy-storage` contains `UNIFFY_S3_SECRET_KEY_API`, `UNIFFY_S3_SECRET_KEY_CORE`, `UNIFFY_S3_SECRET_KEY_EGRESS`, `UNIFFY_S3_SECRET_KEY_MEDIA` and `UNIFFY_S3_SECRET_KEY_MIGRATE`. It exists only with `storage.enabled`.
- `uniffy-search` contains `UNIFFY_MEILISEARCH_MASTER_KEY` and `UNIFFY_MEILISEARCH_API_KEY`. It exists only with `search.enabled`.

To create new passwords, delete the Secret and run `helm upgrade` again.

Argo CD renders the chart without access to the cluster and would generate new passwords with every sync. Create these Secrets yourself and set `existingSecret` under `valkey`, `livekit`, `postgres`, `storage` and `search`.

Meilisearch derives the key for the app from the master key. Calculate it with this command:

```bash
printf %s 6b1f5c1e-7f0a-4d5c-9a53-0c6f3b8f2a11 | openssl dgst -sha256 -hmac "$UNIFFY_MEILISEARCH_MASTER_KEY"
```

### Change a password

Kubernetes does not restart pods when a Secret changes. Restart them:

```bash
kubectl -n uniffy rollout restart deployment,statefulset \
  -l app.kubernetes.io/instance=uniffy
```

## Security

Each process has its own service account, logins and network rules. A container receives only the Secret keys that it needs.

| | PostgreSQL | Valkey | Object storage | Search | Other secrets | Network |
|---|---|---|---|---|---|---|
| API | `uniffy_api` | `uniffy-api` | own key | limited key | master key, JWT key, LiveKit, TURN, Stripe webhook | stores, LiveKit |
| Core | `uniffy_core` | `uniffy-core` | own key | limited key | master key, JWT key, LiveKit, SMTP | stores, LiveKit, mail |
| Egress | `uniffy_egress` | `uniffy-egress` | own key | limited key | master key, Stripe, calendar apps | stores, internet without private networks |
| Media | none | `uniffy-media`, its own queue only | own key | none | none | Valkey, object storage |
| Migrate | `uniffy_owner` | none | own key | master key | master key, first passwords | stores except Valkey |
| Browser app | none | none | none | none | none | none |
| LiveKit | none | `livekit`, its own database and channels only | none | none | its API secret | Valkey, API, other LiveKit pods |

[files/process-access.yaml](files/process-access.yaml) defines this access for the processes of the app.

All pods run without root, with a read only file system and without additional capabilities. The namespace can enforce the Pod Security level `restricted`.

### Network policies

The network policies are on by default. They work only if your network plugin enforces them.

An empty list of peers allows every address on that port. Set the peers under `networkPolicy`. After the installation, the chart lists the peers that are still empty.

- Use the port of the pod, not of the Service. Set `port` if the two differ.
- Object storage with a public address has no fixed peers. The media worker can then connect to every address on port 443.
- If each node runs a DNS cache, set `networkPolicy.dns.peers` to its address.
- The egress worker connects to private networks only if you list them in `config.UNIFFY_OUTBOUND_ALLOWED_PRIVATE_NETWORKS`.

### Operator API

`operatorApi.allowedCIDRs` limits the API of the platform operators to your networks. It requires Envoy Gateway. See [Operator API](https://uniffy.io/docs/deployment/hardening/) for other Gateways.

## Upgrade

Create a database dump before every upgrade. A Job updates the database schema, and the new pods wait for it. See [Upgrades](https://uniffy.io/docs/deployment/upgrades/).

Turning calls on or off restarts Valkey once.

## Uninstall

```bash
helm uninstall uniffy -n uniffy
```

The volumes of Valkey and the data stores are kept. A new installation with the same name uses them again.

> [!CAUTION]
> This deletes all data that the chart stores, including the uploaded files:

```bash
kubectl -n uniffy delete pvc -l app.kubernetes.io/instance=uniffy
```
