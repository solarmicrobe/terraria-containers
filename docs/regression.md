# Full manifest regression

`tests/regression/run.py all` builds and exercises every release in `versions.json`, provisions the actual [Vitess operator chart](https://github.com/solarmicrobe/vitess-operator-helm-charts), and checks forward version and database moves on isolated disposable state. The suite fails on missing prerequisites, failed cases, or missing expected results. Adding a manifest release expands the matrix automatically.

The full 182-case selection passed on a disposable native amd64 VM at source `81a47c9a6ad21a77e70a56df10e85e473baef79d` on 2026-12-03. See [verification evidence and limits](verification.md). Later runtime changes require their own successful report; unit tests, builds, and partial runs establish only their respective scopes.

## Coverage

The current manifest contains nine vanilla and twelve TShock releases. A full selection expects 182 named cases:

| Cases | Scope |
|---|---|
| 21 builds | Exact generated manifest build contexts, `linux/amd64` |
| 21 container cases | Fresh world creation, clean stop, restart, stable world identity; TShock SQLite state |
| 48 external database cases | Every TShock release with MySQL, MariaDB, standalone Vitess, and actual operator-managed Vitess |
| 63 adjacent version upgrades | Eight vanilla edges and eleven TShock edges on each of SQLite, MySQL, MariaDB, standalone Vitess, and operator-managed Vitess |
| 24 backend moves | Every TShock release: SQLite → MySQL → operator-managed Vitess |
| 5 operator/chart cases | Operator reconciliation, baseline/latest TShock, latest vanilla, and latest TShock with bundled MariaDB |

Each container case generates a fresh world. External database cases may reuse a verified world-only template from that same release; each still initializes fresh database state, writes account/group and synthetic SSC fixtures, and checks reload persistence. The result records the world origin and template hash.

The standalone Vitess fixture and the actual operator fixture are separate cases. SQLite is covered by container and migration scenarios; it is not an extra external database case. The full command uses all five backends. Changing `--versions`, `--backends`, or the suite narrows coverage and produces a partial report.

Account and group rows originate in TShock console commands. Representative server-side character and inventory rows are synthetic SQL fixtures. Docker game cases drop all capabilities and prevent privilege escalation to match the chart security context. The suite exposed foreign archive ownership on TShock runtime assets; revision 2 normalizes extracted ownership while preserving modes.

World identity, selected SQL state, restart persistence, transfer row verification, and backup/restore checks do not establish client login, gameplay, real player inventory fidelity, or backward downgrade safety. Migration scenarios stop writers and only restore databases and volumes created by the harness; this is not a production migration command.

## Reproduce

Use a disposable Linux amd64 host with Docker, Git, Python 3 with `venv`, network access to the pinned upstream fixtures, at least 16 GiB RAM, and at least 40 GiB free Docker storage. Install kind **0.33.0**, kubectl **1.35.8**, and Helm **4.3.2** using the checksum-verified installation steps in [the workflow](../.github/workflows/regression.yml). The runner provisions its own kind cluster and private kubeconfig; it does not use an existing Kubernetes context. Run from the repository root:

```sh
python3 -m venv /tmp/terraria-regression-venv
/tmp/terraria-regression-venv/bin/python -m pip install --require-hashes -r tests/regression/requirements.txt
helm dependency build charts/terraria
python3 bin/01-update-images --check
PYTHONPATH=tests /tmp/terraria-regression-venv/bin/python -m unittest discover -s tests/regression -t tests -v
/tmp/terraria-regression-venv/bin/python tests/regression/run.py all --evidence /tmp/terraria-regression-evidence
```

Use a new evidence directory for each run. Build image tags are local `terraria-regression:*` tags; this command does not publish images. A run builds its images before executing cases. For diagnostics after a successful build, select a suite and manifest versions explicitly, for example:

```sh
/tmp/terraria-regression-venv/bin/python tests/regression/run.py container \
  --versions tshock:5.0.0 tshock:6.2.1 --evidence /tmp/terraria-regression-shard
```

The `build` suite produces builds only. `container`, `database`, `migrations`, and `operator` expect selected local images already built. `--reuse-images-from PATH` is an optional prebuild provenance input for `all` or `build`; it requires successful records, identical source build contexts, matching local image IDs, amd64 architecture, and matching source revision labels. Arbitrary existing image tags do not satisfy this check.

The default run cleans up its owned Docker containers, networks, volumes, port forwards, and kind cluster, including on failure. Evidence and local images remain. `--keep-cluster` intentionally retains the generated cluster for diagnosis; remove that exact owned cluster with `kind delete cluster --name NAME` when finished. Avoid interrupts that prevent cleanup, and inspect any remaining `terraria-regression-*` resources before deleting them. Never point this harness at production data.

## CI and evidence

Pull requests run regression unit contracts in the existing Validate workflow, alongside existing image/chart checks. Full runtime coverage is manual: select **Full manifest regression** in GitHub Actions, choose the intended ref, and run it. The [workflow](../.github/workflows/regression.yml) builds all images from that checkout, runs the full selection, and has a six-hour limit. It uses a disposable GitHub-hosted `ubuntu-24.04` VM with read-only repository permissions and no registry credentials. The workflow records automatic APT scheduling, stops its timers, waits up to 15 minutes for an active update to finish without killing it, and applies temporary runtime masks. It uploads the safe summaries before restoring the prior scheduling state as the final step; this prevents an automatic systemd re-execution from interrupting the test or evidence upload.

[GitHub documents](https://docs.github.com/en/actions/reference/runners/github-hosted-runners) 4 CPUs and 16 GB RAM for this public-repository runner, but only 14 GB guaranteed storage. The workflow reclaims unused preinstalled SDKs and fails early unless 40 GiB is free for Docker. Capacity and elapsed-time sufficiency for the complete suite remain runtime checks; resource failure is a failed run, not a skipped matrix. Private repositories have different runner resources and need a suitable disposable host.

A successful `all` run must exit zero and have `coverage.json` with `scope: complete`, no missing or failed cases, and its passed count equal to its expected count. Inspect `expected-cases.json` and `results.json` with `selection.json`, `source-revision.json`, and `source-files.json` to tie the report to the selected manifest, source revision, and file hashes. A failure before coverage collection may have no `coverage.json`; never interpret that as success. A dirty checkout is recorded and needs its file hashes and diff preserved privately to reproduce it.

The CI artifact uploads those six regression JSON summaries under `regression-evidence/` plus `regression-update-state.json` at the artifact root, with 14-day retention. The seventh file contains only automatic-update unit states and the runtime masks attempted; it contains no credentials. Raw local evidence also includes redacted command records, image IDs, fixture provenance, world metadata, Kubernetes observations, and private working files. **Do not upload the evidence directory wholesale.** Credentials, account password hashes, full SQL backups, SQLite exports, kubeconfig, `.env` files, init SQL, private endpoint descriptors, and Secret bodies belong to private evidence. Review any extra evidence before sharing it; game logs and raw Kubernetes specifications are not on the upload allowlist.

## Pinned fixture boundaries

- `fixtures.lock.json` pins MySQL, MariaDB, and standalone Vitess images by digest; Python requirements are version and hash locked.
- The actual operator chart is `solarmicrobe/vitess-operator-helm-charts` revision `9fcc1639efead327e1f5db1d879a9e6030527ae5`, chart `0.16.0`, operator `v2.17.1`. Its upstream CRD/init provenance is recorded under `tests/regression/operator-fixtures/`. This suite adds no Terraria operator.
- Actual provisioning exposed a stale upstream tagged example: operator `v2.17.1` emits VTOrc `--cell`, which Vitess 23 rejects. The fixture selects Vitess `24.0.3-mysql80`, where that flag was introduced; source links are retained in fixture provenance. This pairing passed runtime reconciliation in the full native amd64 run.
- The fixture explicitly sets VTGate `mysql_server_version=8.0.43-Vitess`: the operator otherwise derives a malformed handshake banner from a digest-only mysqld image reference. MySQL 8.0.43 was observed in the fixture; the explicit banner was checked with authenticated DDL/DML.
- kind uses a pinned Kubernetes `1.35.8` node digest. Operator/Vitess runtime images are resolved to registry digests before deployment and retained in local evidence.
- The operator fixture uses an isolated unsharded keyspace, a primary route, and two tablets. It verifies the user-owned chart reconciliation and representative Terraria Helm restarts. It does not cover every Vitess topology, shard migration, failover, backup service, or production capacity policy.
- The MySQL 8.4 fixture enables `mysql_native_password` compatibility for historical TShock clients. Production TLS, hardened authentication, and credentials rotation remain unverified.
