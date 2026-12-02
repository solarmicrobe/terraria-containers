# Releases

Container releases and chart releases are independent. `versions.json` is the
source of truth for supported flavor/version combinations, artifact checksums,
runtime requirements, config profiles, and image revisions. The minimum is vanilla
1.4.4.7 and TShock 5.0.0 for Terraria 1.4.4.7. Exclude upstream prereleases.

Before adding a version, verify its official download, checksum, architecture,
matching Terraria version, runtime, and configuration fields. Regenerate contexts
with `bin/01-update-images` and the README with `bin/02-update-readme`. Update
`charts/terraria/files/releases.json` with the corresponding manifest fields and
verify the version's field profile against its exact upstream sources or bundled
vanilla `serverconfig.txt`. Profile additions require review; an upstream version
number does not by itself establish configuration compatibility.

Run the container, chart, and CI test suites and check generated files before
opening a release. Runtime verification must cover world creation, readiness,
save-on-stop, and restart persistence. SQL changes additionally require real schema
creation/upgrade and account/character persistence tests. Maintain explicit evidence
for each supported architecture. Local emulation is not native amd64 proof.

For container publication, create a GitHub release with a tag such as
`image-tshock-5.0.0-r1` using the repository's release workflow contract. Images use revisioned tags such
as `vanilla-1.4.4.7-r1` and `tshock-5.0.0-r1` under
`ghcr.io/solarmicrobe/terraria-containers`. Increase the image revision for rebuilt
packaging or runtime changes. Do not overwrite an existing revisioned image.
Follow `.github/workflows/release.yml` for the exact accepted tag and publishing
checks; publication is separate from generating build contexts.

For a chart release, bump `charts/terraria/Chart.yaml` independently, keep the
dependency lock current, and create a GitHub release tagged `chart-v<chart version>`
(for example `chart-v0.1.0`). The workflow checks the tag against `Chart.yaml`, tests
and packages the chart, verifies referenced default images exist, and publishes
to `oci://ghcr.io/solarmicrobe/charts/terraria`. A chart-only change does not require
rebuilding every container. A container change does not require a chart release
unless a chart default, configuration profile, or supported-version list changes.

Publication checks fail closed if registry inspection cannot establish whether a
tag exists. The first GHCR publication can return an authorization error rather
than a missing-manifest response. Resolve package initialization/permissions
explicitly; do not bypass immutable-tag checks to force a first publication.

Discovery automation proposes updates for review; it must not independently
promote an untested upstream release into supported/published versions.
Back up worlds, configuration, and database data before deploying an upgrade.
Restore matching backups if rolling back across a world-format or schema change.
See [chart operations](chart.md) for persistence and database migration boundaries.
