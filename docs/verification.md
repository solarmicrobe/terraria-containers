# Verification

The full manifest regression passed on a disposable native Linux amd64 VM on
2026-12-03 at source `81a47c9a6ad21a77e70a56df10e85e473baef79d`. One uninterrupted
`all` run started at 13:51:17 UTC and finished at 15:23:55 UTC with exit code 0.
Its coverage report records `scope: complete`, 182 expected and 182 passed cases,
with no missing or failed cases. Every expected name occurs once; the additional
`suite/all` record is a summary, not a 183rd required case.

| Passing cases | Scope |
|---|---|
| 21 builds | Nine vanilla and twelve TShock manifest images, all revision 2 |
| 21 containers | Fresh worlds, clean stop, restart, world identity, TShock SQLite state |
| 48 databases | All twelve TShock releases with MySQL, MariaDB, standalone Vitess, and operator-managed Vitess |
| 63 upgrades | Eight adjacent vanilla upgrades and eleven TShock upgrades on each of five backends |
| 24 backend moves | Each TShock release: SQLite → MySQL → operator-managed Vitess |
| 5 operator/chart cases | Operator reconciliation and baseline/latest game chart scenarios, including bundled MariaDB |

The run reused 21 images through `--reuse-images-from matrix-builds-r2.json`.
The nine vanilla images were built at `98eed142ddf99b16242b2374788f23e2d9efc4da` and the twelve TShock images at
`c7f4e8670272ba47935b4cd9d96eead9fd58ccd5`. Reuse required identical build-context
bytes, matching source labels and local image IDs, and amd64 architecture.
Independent final verification checked all 21 image IDs, 33 recorded source-file
hashes, the exact tested revision, and zero remaining owned containers, volumes,
networks, or kind clusters. All 61 local unit checks also passed.

Additional focused evidence includes all twelve TShock images opening GeoIP
assets with all Linux capabilities dropped; a controlled reproduction of the
old Vitess listener/client-port collision followed by six successful starts on
ports 15300–15303; the legacy Vitess integration check; and the current fixture
lifecycle and regression unit checks at the tested revision. The actual Vitess
tablet `mysqld --version` reported 8.0.43 independently of the explicit VTGate
compatibility banner.

Earlier full attempts failed and remain separate evidence. Their partial passes
were not combined into this result. One exposed overlapping Vitess listener and
ephemeral client ports. Another was interrupted by an automatic package update
re-executing systemd during container startup. The successful run used temporary
runtime masks for the four automatic APT timer/service units on the disposable
VM. The CI guard records prior states, waits for active updates without killing
them, and restores scheduling after evidence upload. Its lint and Python syntax
checks passed; this native VM result does not establish a GitHub Actions run.

The private evidence retains `full/coverage.json`, `expected-cases.json`,
`results.json`, selection and source receipts, `full-execution.json`, image-build
provenance, and `independent-final-proof.json`. Raw evidence includes generated
credentials and database backups; use only the public summary allowlist described
in [the regression guide](regression.md#ci-and-evidence).

## Scope limits

Account and group rows came from TShock console commands. Server-side character
and inventory rows were synthetic SQL fixtures; this run does not prove client
login, gameplay, or real player inventory fidelity. Vitess used an isolated,
unsharded keyspace with a primary route and two tablets. Backend transfers stopped
writers and restored only owned disposable fixtures. Production TLS, hardened
authentication, credential rotation, failover, sharded topology, and backward
downgrades remain unverified.

## Earlier packaging checks

Initial Apple Silicon checks covered selected TShock versions under amd64
emulation. Native testing subsequently corrected vanilla persistent-world config
handling and supplied the two missing OpenSSL libraries for vanilla 1.4.6 from
the checksum-pinned official 1.4.6.1 archive. Revision 2 TShock images normalize
extracted asset ownership while preserving modes so restricted containers can
read and write their runtime assets. All current revision 2 images and chart
0.1.2 scenarios are covered by the native result above. GitHub CI, release, and
registry publication status must be verified separately.
