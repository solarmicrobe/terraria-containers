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
