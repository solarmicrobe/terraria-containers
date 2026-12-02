# Deploying Terraria and TShock

The chart lives in `charts/terraria` and releases independently from the containers.
The initial baseline is Terraria **1.4.4.7**, paired with TShock **5.0.0**.
TShock 5.x is an explicitly accepted project baseline. Prereleases are excluded.
The complete supported combinations are in `versions.json`; the packaged chart
contains a matching subset in `files/releases.json`.

Build dependencies before using the source chart:

```sh
helm dependency build charts/terraria
helm install game charts/terraria --namespace terraria --create-namespace
```

The default installs vanilla 1.4.4.7, creates a small normal-difficulty world,
requests an 8Gi persistent volume, and exposes an internal TCP service on 7777.
The game images currently support **linux/amd64**. The chart selects amd64 nodes.
Images must have been published before installing from a registry; this checkout
does not imply that the new Solarmicrobe tags are already available.

For TShock, select its version rather than the Terraria version:

```yaml
flavor: tshock
version: "5.0.0"
world:
  name: community
  autoCreate: 2
  difficulty: 1
  seed: "our-world"
server:
  maxPlayers: 16
config:
  tshock:
    ServerName: Community
    UseServerName: true
    AutoSave: true
    BackupInterval: 10
    BackupKeepFor: 1440
    SpawnProtection: true
    SpawnProtectionRadius: 20
  ssc:
    Enabled: true
```

Use `helm upgrade --install game charts/terraria -f values.yaml -n terraria`.
World names are safe basenames (letters, digits, underscore, hyphen; no spaces or
path separators). World settings apply when a world is created. Changing a name selects a different
world file; changing a seed or size does not regenerate an existing world.
`world.autoCreate: 0` requires an existing `/config/worlds/<name>.wld`.
An external database stores TShock account and character data, **not world files**;
world persistence remains necessary with every database mode.

Vanilla's launcher applies `worldpath=/config/worlds` through a private runtime
configuration copy so older servers also save generated worlds on the volume.
The original `serverconfig.txt` is retained. Vanilla 1.4.6 additionally uses the
two missing OpenSSL compatibility libraries from the checksum-pinned official
1.4.6.1 archive; its server executable remains 1.4.6.

Expose the server with `service.type: LoadBalancer` or `NodePort` as appropriate
for your cluster. `service.port` controls the service port; `server.port` controls
the game process. Public access, DNS, and load balancer allocation are the cluster
operator's responsibility. REST API exposure is not enabled by this chart.

## Configuration and credentials

`config.vanilla` and `config.tshock` accept a deliberately limited set of fields
checked against the selected release. `config.ssc` handles TShock server-side
characters. See `charts/terraria/files/profiles.json` for field names, types, and
source provenance. A field introduced by a later version is rejected for an older
profile. Server port, player limit, password, world selection, and database fields
have dedicated chart values and cannot be overridden through these field maps.
Changing `image.digest` still requires a supported version and matching profile;
the operator is responsible for using a digest for that exact version.

Unconfigured fields on the persistent volume are retained. On startup, explicitly
configured fields and dedicated chart values override their persisted counterparts.
Removing an optional field from values leaves its persisted value in place; set an
explicit replacement value to reset it. The chart does not migrate settings between
versions. Changed files get one private `.pre-chart` backup before replacement.
This backup is not a substitute for a complete backup before an upgrade.

TShock rewrites its own configuration, so the chart prepares writable files under
`/config`; it never mounts a ConfigMap directly over TShock's config files.
Credentials are read from Kubernetes Secrets during the init container and stored
in mode-0600 configuration files on the data volume. Protect that volume and its
backups. Pod service account token mounting is disabled.

Use an existing Secret for a server password:

```yaml
server:
  passwordSecret: game-password
  passwordKey: password
```

The Secret must exist in the release namespace. A missing Secret/key prevents
startup. Without a password Secret, the managed server password is empty.
Secret edits do not automatically restart the Pod: restart the Deployment after
rotating credentials, coordinating SQL password changes with the database.

For advanced configuration outside the validated subset, set
`config.existingSecret` to a Secret containing `serverconfig.txt` for vanilla or
`config.json` for TShock. TShock JSON must contain a `Settings` object. This bypasses
field validation for that file and cannot be combined with `config.vanilla` or
`config.tshock`. The chart still manages server connection and database fields.
SSC settings can be configured independently through `config.ssc`.

## Database modes

SQLite is the default and requires no other service:

```yaml
database:
  mode: sqlite
```

For an optional bundled SQL database, this chart depends on **CloudPirates MariaDB
0.17.0**, pinned in `Chart.lock`. It uses the official MariaDB **11.8.10 LTS** image
pinned by digest rather than the dependency's rolling default. The upstream chart
provides the database StatefulSet and persistence; this repository does not maintain
a second database implementation. [Chart source](https://github.com/CloudPirates-io/helm-charts/tree/main/charts/mariadb),
[MariaDB support periods](https://mariadb.org/about/).

Create a Secret with `mariadb-root-password` and `mariadb-password` keys, then use:

```yaml
flavor: tshock
version: "5.0.0"
database:
  mode: bundled
mariadb:
  enabled: true
  auth:
    database: tshock
    username: tshock
    existingSecret: database-credentials
  persistence:
    size: 8Gi
```

TShock and the database read the same user password key. MariaDB initializes the
database and user on its first start. Changing provisioning values later does not
change credentials or create databases on an existing database volume. Keep those
values consistent with the actual database. Start with one standalone MariaDB;
Galera is outside this chart's tested configuration.

For an external database, including a separately deployed Vitess VTGate:

```yaml
flavor: tshock
version: "5.0.0"
database:
  mode: external
  external:
    host: vtgate.database.svc.cluster.local
    port: 15306
    name: tshock
    username: tshock
    existingSecret: vtgate-credentials
    passwordKey: password
mariadb:
  enabled: false
```

Provision the database/keyspace, account, and permissions separately. For Vitess,
use your `solarmicrobe/vitess-operator-helm-charts` installation independently.
This chart consumes an endpoint and does not install an operator or Vitess cluster.
TShock needs schema creation and upgrade permissions for its own tables. A MySQL
endpoint alone does not establish Vitess SQL/schema compatibility; deployment and
schema/persistence integration tests must pass before claiming Vitess support.
TLS/authentication options also need verification against the exact TShock driver
and server configuration; this chart currently exposes the host/port credential
interface, not a general connection-string interface.

The init container waits up to 300 seconds for a SQL TCP endpoint. TShock performs
authentication and schema setup. A reachable endpoint may still be initializing;
Kubernetes retries a failed game process. Diagnose authentication or migration
errors rather than treating TCP availability as database readiness.
Switching database modes does **not** copy data between databases.

## Persistence, upgrades, and verification

One game process owns a world. The Deployment uses one replica and `Recreate`
updates so two Pods cannot write the same world during rollout. On termination the
container asks the server to save and exit. The Pod allows 120 seconds for shutdown.
Large worlds and slow storage may require a longer grace period. The chart sets
the container's `SHUTDOWN_TIMEOUT` ten seconds below that grace period; verify
save-on-stop in your environment.
There is no liveness probe that could kill the process during world generation.

Back up the entire game volume and the SQL database, if used, before upgrades.
Keep backups coordinated when using server-side characters. Test restoration on
a separate world/database. Newer servers can upgrade world formats and schema;
Helm rollback does not reverse those data changes. A downgrade may require restoring
the matching pre-upgrade backups.

The chart-created game PVC has `helm.sh/resource-policy: keep`; uninstalling leaves
it for explicit retention/deletion decisions. Set `persistence.existingClaim` when
you manage the claim separately. Database PVC lifecycle follows the pinned MariaDB
chart. `persistence.enabled: false` uses disposable game storage.

Local checks:

```sh
helm dependency build charts/terraria
helm lint charts/terraria
python3 -m unittest discover -s tests/chart -v
```

These checks cover rendered supported versions, invalid combinations, database
wiring, profile validation, writable configuration, and credential escaping.
They do not establish successful gameplay, SQL compatibility, or a successful
Kubernetes rollout. Those require runtime tests with the selected image and database.

The reproducible SQL smoke test uses the rendered chart settings and the game
image's configuration bootstrap, then creates the schema, adds an account through
the TShock console, and checks account persistence after a graceful game restart:

```sh
python3 tests/integration/database.py --image terraria-test:tshock-5.0.0
python3 tests/integration/database.py --backend vitess --image terraria-test:tshock-5.0.0
```

MariaDB uses the bundled chart's resolved service and credentials; Vitess uses the
external database interface and an isolated, unsharded VTGate fixture. Both are
digest pinned in the test. Relevant pull requests run MariaDB checks for TShock
5.0.0 and 6.2.1. The separate External database integration workflow runs Vitess
on demand. These tests do not deploy the Vitess operator or a Kubernetes cluster,
exercise a real player's SSC inventory, or verify production TLS/authentication.

For standalone Docker, allow the supervisor time to save: use
`docker stop --time 45 <container>` with its default 30-second internal timeout.
Increase both timeouts for larger worlds or slow storage.
