# Initial verification

Local verification used Docker on an Apple Silicon host. All game images target
linux/amd64, so the game processes ran under amd64 emulation. No artifacts were
published and no existing Kubernetes cluster was changed.

- All 21 reviewed upstream archive checksums and generated build contexts were checked.
- Container, chart, and release-selection tests passed; Helm lint/package and actionlint passed.
- TShock 5.0.0 and 6.2.1 passed unattended world creation, readiness, graceful save,
  persistent world restart, and clean shutdown tests.
- Both TShock versions passed the rendered bundled-MariaDB configuration test with
  official MariaDB 11.8.10: schema creation, TShock console account creation,
  graceful game restart, and persisted account lookup. SSC tables were created;
  real player inventory persistence was not exercised.
- TShock 5.0.0 and 6.2.1 passed the external VTGate test with stable Vitess 24.0.3
  (`vitess/vttestserver:v24.0.3-mysql80`, digest
  `sha256:230586284ba936139d0f9afb3e7ef8d2494e0fc752cc6ed3f243bcc5082ef485`).
  This covers schema creation, TShock account writes and game restart persistence
  in one unsharded keyspace. It does not establish sharded-keyspace compatibility
  or deployment through the user's Vitess operator chart.
- Vanilla 1.4.4.7 built, but its embedded Mono runtime crashed under local amd64
  emulation before managed startup. Native amd64 CI must establish runtime success.
- Other matrix entries have checked artifacts and generated contexts; they still
  require their native amd64 CI builds and smoke tests before publication.

Kubernetes rollout, gameplay, database upgrades, backup restoration, production
TLS/authentication, and deployment through the Vitess operator remain unverified.
The chart's validated configuration maps intentionally cover a limited set of
version-checked fields. An advanced configuration Secret covers other fields.

## Vanilla CI corrections

The first native amd64 run exposed two packaging defects:

- Vanilla 1.4.4.x accepts `worldpath` in the config file, not as a launch argument.
  The launcher now appends the persistent directory to a private runtime copy of
  the config, retaining the original file. Regression checks cover both new and
  existing configurations and preserve quoted arguments.
- The 1.4.6 archive's networking library requires `libssl.so.1.1` and
  `libcrypto.so.1.1`, which its Linux package omitted. Only those two libraries
  are extracted from the official 1.4.6.1 hotfix archive, with its SHA256 pinned
  in `versions.json`. The 1.4.6 executable and configuration profile remain
  unchanged. The corrected image builds and passes `ldd` dependency resolution;
  the build now rejects unresolved networking-library dependencies.

Vanilla revisions advance to `r2`, and chart 0.1.1 selects those revisions.
The smoke test now requires the completed `Server started` message rather than
the earlier listening-socket message. Native amd64 CI must verify full runtime
creation/save/restart behavior; local Mono execution remains blocked by ARM
emulation.
