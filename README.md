# Terraria containers and Helm chart

Versioned vanilla Terraria and TShock containers, with a Helm chart in this repository. The supported baseline is **Terraria 1.4.4.7 / TShock 5.0.0**. Later full releases are tracked explicitly; prereleases are excluded. Full TShock 5.x releases are explicitly included.

`versions.json` is the compatibility source of truth. A TShock version identifies the TShock release, not the Terraria version. Each entry pins the upstream artifact and SHA-256, Terraria compatibility, runtime, architecture, configuration profile, and image revision.

The registry destination is `ghcr.io/solarmicrobe/terraria-containers`; this checkout prepares builds and release automation. A manifest entry or a generated Dockerfile does **not** establish that its image has been published or runtime-tested. Publish images before distributing a chart that references them.

## Compatibility

<!-- BEGIN COMPATIBILITY -->

| Flavor | Image version | Terraria | Configuration profile | Immutable tag |
|---|---|---|---|---|
| vanilla | 1.4.4.7 | 1.4.4.7 | `vanilla-1.4.4.7` | `vanilla-1.4.4.7-r2` |
| vanilla | 1.4.4.8 | 1.4.4.8 | `vanilla-1.4.4.8` | `vanilla-1.4.4.8-r2` |
| vanilla | 1.4.4.8.1 | 1.4.4.8.1 | `vanilla-1.4.4.8.1` | `vanilla-1.4.4.8.1-r2` |
| vanilla | 1.4.4.9 | 1.4.4.9 | `vanilla-1.4.4.9` | `vanilla-1.4.4.9-r2` |
| vanilla | 1.4.5.5 | 1.4.5.5 | `vanilla-1.4.5.5` | `vanilla-1.4.5.5-r2` |
| vanilla | 1.4.5.6 | 1.4.5.6 | `vanilla-1.4.5.6` | `vanilla-1.4.5.6-r2` |
| vanilla | 1.4.5.7 | 1.4.5.7 | `vanilla-1.4.5.7` | `vanilla-1.4.5.7-r2` |
| vanilla | 1.4.5.8 | 1.4.5.8 | `vanilla-1.4.5.8` | `vanilla-1.4.5.8-r2` |
| vanilla | 1.4.6 | 1.4.6 | `vanilla-1.4.6` | `vanilla-1.4.6-r2` |
| tshock | 5.0.0 | 1.4.4.7 | `tshock-5.0.0` | `tshock-5.0.0-r1` |
| tshock | 5.1.1 | 1.4.4.8 | `tshock-5.1.1` | `tshock-5.1.1-r1` |
| tshock | 5.1.2 | 1.4.4.8.1 | `tshock-5.1.2` | `tshock-5.1.2-r1` |
| tshock | 5.1.3 | 1.4.4.9 | `tshock-5.1.3` | `tshock-5.1.3-r1` |
| tshock | 5.2.0 | 1.4.4.9 | `tshock-5.2.0` | `tshock-5.2.0-r1` |
| tshock | 5.2.1 | 1.4.4.9 | `tshock-5.2.1` | `tshock-5.2.1-r1` |
| tshock | 5.2.2 | 1.4.4.9 | `tshock-5.2.2` | `tshock-5.2.2-r1` |
| tshock | 5.2.3 | 1.4.4.9 | `tshock-5.2.3` | `tshock-5.2.3-r1` |
| tshock | 5.2.4 | 1.4.4.9 | `tshock-5.2.4` | `tshock-5.2.4-r1` |
| tshock | 6.0.0 | 1.4.5.5 | `tshock-6.0.0` | `tshock-6.0.0-r1` |
| tshock | 6.1.0 | 1.4.5.6 | `tshock-6.1.0` | `tshock-6.1.0-r1` |
| tshock | 6.2.1 | 1.4.5.8 | `tshock-6.2.1` | `tshock-6.2.1-r1` |

<!-- END COMPATIBILITY -->

Images use tags such as `vanilla-1.4.4.7-r2` and `tshock-5.0.0-r1`. The revision suffix changes when packaging changes without an upstream version change. Deployment defaults use a specific revision; they do not follow `latest`. Initial supported container architecture is `linux/amd64`.

Historical generated directories below the baseline may remain in Git. Only entries in `versions.json` belong to the current supported build matrix.

## Containers

Generate and build a selected version locally:

```sh
python3 bin/01-update-images
./bin/03-build-images --flavor vanilla --version 1.4.4.7
```

Run the built image with persistent data and unattended world creation:

```sh
docker run --name terraria -it --rm \
  --platform linux/amd64 \
  --mount type=volume,source=terraria-data,target=/config \
  -p 7777:7777 \
  ghcr.io/solarmicrobe/terraria-containers:vanilla-1.4.4.7-r2 \
  -world /config/worlds/world.wld -autocreate 1
```

For TShock, build with `--flavor tshock --version 5.0.0` and use `tshock-5.0.0-r1`. Vanilla uses `/config/serverconfig.txt`; TShock uses `/config/config.json`. Keep worlds and database state on persistent storage. The legacy `world` environment variable remains available for an existing world under `/config`.

## Helm

The chart is developed alongside the containers but has its own semantic version and release cycle. Install from the checkout after publishing or making the selected image available to your cluster:

```sh
helm dependency build charts/terraria
helm install terraria ./charts/terraria \
  --set flavor=vanilla --set-string version=1.4.4.7
```

For TShock:

```sh
helm install terraria ./charts/terraria \
  --set flavor=tshock --set-string version=5.0.0
```

The default database mode is SQLite on the persistent volume. TShock also supports an optional bundled MariaDB chart or an external MySQL endpoint with credentials supplied by an existing Kubernetes Secret. Your [Vitess operator chart](https://github.com/solarmicrobe/vitess-operator-helm-charts) provisions Vitess separately; the Terraria chart connects to VTGate. Vitess SQL/schema compatibility requires its own integration verification and is not implied by support for the MySQL protocol.

See [chart usage](docs/chart.md) and [release instructions](docs/releasing.md) for configuration, database examples, persistence, and verification limitations. Use backups when changing server versions; changing an image tag does not reverse world or database migrations.

## Validation and releases

```sh
python3 bin/01-update-images --check
python3 -m unittest discover -s tests/containers -v
python3 -m unittest discover -s tests/ci -v
helm dependency build charts/terraria
python3 -m unittest discover -s tests/chart -v
python3 bin/02-update-readme
```

Pull requests validate the manifest, generated files, configuration profiles, chart renderings, and changed container builds. Relevant changes also test the bundled MariaDB configuration with baseline and newer TShock runtimes. Container builds run a startup/save/restart smoke check before publication. The external Vitess test is available as a separate manual workflow. The [full manifest regression suite](docs/regression.md) provides an opt-in all-version, actual Vitess operator, and forward-migration workflow. See [verification evidence and limitations](docs/verification.md); these checks do not replace gameplay testing or database upgrade testing.

Publishing a non-prerelease GitHub release triggers the corresponding workflow:

| GitHub release tag | Published artifact |
|---|---|
| `image-vanilla-1.4.4.7-r2` | One exact vanilla manifest entry |
| `image-tshock-5.0.0-r1` | One exact TShock manifest entry |
| `chart-v0.1.1` | Helm chart `0.1.1` at `oci://ghcr.io/solarmicrobe/charts/terraria` |

Release jobs refuse to replace an existing image revision or chart version. Registry authentication and network failures stop publication. A new GHCR package can return an authorization error instead of a missing-manifest response: if that happens, resolve package access/bootstrap explicitly before retrying; do not bypass the existence check. Chart publication also checks that the default rendered images exist.

The scheduled discovery workflow produces a downloadable upstream-candidate report. It never commits changes or publishes discovered versions. Review artifact checksums, compatibility, runtime requirements, and configuration changes before adding an entry and releasing it.

## Upstream and license

- [Vanilla Terraria](https://terraria.org/) and [TShock releases](https://github.com/Pryaxis/TShock/releases).
- Container packaging originated in [Bearded.io's Terraria repository](https://github.com/beardedio/terraria). The repository's [MIT license](LICENSE) applies to its packaging; bundled upstream software retains its own licenses.
