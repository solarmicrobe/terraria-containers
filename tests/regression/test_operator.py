"""Local contracts; actual reconcile/chart restart evidence comes from suite execution."""
import json
import contextlib
import hashlib
import io
from pathlib import Path
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

from .kubernetes import Kubernetes, chart_values
from .operator import (CHART_REVISION, FIXTURES, OperatorEnvironment, cluster_resource,
                       collect_operator_failure, failure_status_summary, provision)
from .runtime import Evidence, Release


class OperatorContracts(unittest.TestCase):
    def test_fixture_is_unsharded_authenticated_and_has_two_electable_tablets(self):
        resource = cluster_resource("vitess/lite@sha256:" + "a" * 64)
        spec = resource["spec"]
        self.assertEqual(spec["keyspaces"][0]["name"], "tshock")
        partition = spec["keyspaces"][0]["partitionings"][0]["equal"]
        self.assertEqual(partition["parts"], 1)
        pool = partition["shardTemplate"]["tabletPools"][0]
        self.assertEqual((pool["type"], pool["replicas"]), ("replica", 2))
        self.assertIn("vitessOrchestrator", spec["keyspaces"][0])
        gateway = spec["cells"][0]["gateway"]
        self.assertEqual(gateway["authentication"]["static"]["secret"]["name"], "vitess-auth")
        self.assertEqual(gateway["extraFlags"]["ddl_strategy"], "direct")
        self.assertRegex(gateway["extraFlags"]["mysql_server_version"], r"^8\.0\.\d+-Vitess$")
        self.assertNotIn("Password", json.dumps(resource))
        self.assertEqual(len(CHART_REVISION), 40)
        self.assertIn("CREATE USER 'vt_app'", (FIXTURES / "init_db.sql").read_text())

    def test_chart_external_credentials_only_reference_secret(self):
        release = Release("tshock", "6.2.0", {"imageRevision": 1})
        backend = SimpleNamespace(database="tshock", username="tshock", password="must-not-render")
        values = chart_values(release, backend)
        self.assertEqual(values["database"]["external"]["existingSecret"], "game-database")
        self.assertNotIn(backend.password, json.dumps(values))
        self.assertEqual(values["image"]["pullPolicy"], "Never")

    def test_preexisting_kind_cluster_is_never_adopted_or_deleted(self):
        evidence = Mock()
        evidence.command.return_value.stdout = "existing\n"
        kube = Kubernetes(evidence, "existing", "/tmp/not-used")
        with self.assertRaisesRegex(RuntimeError, "reuse"):
            kube.create("pinned-node")
        kube.close()
        self.assertFalse(kube.owned)
        self.assertEqual(evidence.command.call_count, 1)

    def test_reset_requires_live_verified_namespace_and_cluster_identity(self):
        kube = Mock(owned=True, cluster="terraria-regression-unit", namespace="regression")
        namespace = {"uid": "ns", "labels": {"terraria-regression-owner": kube.cluster}}
        cluster = {"uid": "db", "labels": {"terraria-regression-owner": kube.cluster}}
        kube.get.side_effect = [{"metadata": namespace}, {"metadata": cluster}]
        env = OperatorEnvironment(kube, object(), "ns", "db")
        with patch("regression.operator._reset_backend") as reset:
            env.reset_database()
            reset.assert_called_once_with(env.backend, kube.evidence)
        kube.get.side_effect = [{"metadata": namespace}, {"metadata": {**cluster, "uid": "replacement"}}]
        with patch("regression.operator._reset_backend") as reset:
            with self.assertRaisesRegex(RuntimeError, "identity changed"):
                env.reset_database()
            reset.assert_not_called()
        kube.owned = False
        with self.assertRaisesRegex(RuntimeError, "closed"):
            env.reset_database()

    def test_kubectl_always_uses_owned_context_and_kubeconfig(self):
        evidence = Mock()
        kube = Kubernetes(evidence, "owned", "/tmp/private-config")
        kube.kubectl("get", "pods")
        evidence.command.assert_called_once_with("kubectl", "--kubeconfig", "/tmp/private-config",
                                                 "--context", "kind-owned", "-n", "regression", "get", "pods")

    def test_public_failure_summary_drops_all_free_text(self):
        secret = "credential-in-untrusted-api-field"
        pods = {"items": [{"metadata": {"name": secret}, "spec": {"env": secret}, "status": {
            "phase": secret, "conditions": [{"type": "Ready", "status": "False", "message": secret}],
            "containerStatuses": [{"name": secret, "ready": False, "restartCount": 3,
                "state": {"waiting": {"reason": "CrashLoopBackOff", "message": secret}},
                "lastState": {"terminated": {"reason": "OOMKilled", "exitCode": 137}}}]}}]}
        cluster = {"metadata": {"name": secret, "generation": 1}, "status": {
            "message": secret, "observedGeneration": 1, "keyspaces": {"tshock": {"readyTablets": 0}}}}
        events = {"items": [{"reason": "FailedScheduling", "type": "Warning", "message": secret, "count": 4},
                              {"reason": secret, "type": secret, "count": secret}]}
        summary = failure_status_summary(pods, cluster, events)
        self.assertNotIn(secret, json.dumps(summary))
        self.assertEqual(summary["pods"][0]["containers"][0]["lastState"]["reason"], "OOMKilled")
        self.assertEqual(summary["events"][0], {"reason": "FailedScheduling", "type": "Warning", "count": 4})
        self.assertEqual(summary["events"][1], {"reason": "other", "type": "other", "count": None})

    def test_failure_capture_keeps_current_previous_logs_private(self):
        with tempfile.TemporaryDirectory() as directory:
            evidence = Evidence(directory)
            pods = {"items": [{"metadata": {"name": "owned-pod"}, "spec": {
                "containers": [{"name": "vttablet"}]}, "status": {"phase": "Pending"}}]}
            def command(*args, **kwargs):
                self.assertTrue(kwargs["private"])
                self.assertLessEqual(kwargs["timeout"], 8)
                output = json.dumps(pods if args[1] == "pods" else {}) if args[0] == "get" else "private-log-secret"
                return SimpleNamespace(stdout=output, returncode=0)
            kube = Mock(evidence=evidence)
            kube.kubectl.side_effect = command
            collect_operator_failure(kube)
            logs = [call for call in kube.kubectl.call_args_list if call.args[0] == "logs"]
            self.assertEqual(len(logs), 2)
            self.assertNotIn("--previous", logs[0].args)
            self.assertIn("--previous", logs[1].args)
            files = list((Path(directory) / "private/operator-failure").glob("*.log"))
            self.assertEqual(len(files), 2)
            self.assertTrue(all(file.stat().st_mode & 0o777 == 0o600 for file in files))
            self.assertNotIn("private-log-secret", (Path(directory) / "operator-status-summary.json").read_text())

    def test_diagnostic_failure_preserves_original_exception_and_cleanup(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            crds = root / "charts/vitess-operator/crds"
            crds.mkdir(parents=True)
            (crds / "fixture.yaml").write_bytes(b"test")
            (root / "crds-v2.17.1.sha256.json").write_text(json.dumps({
                "fixture.yaml": hashlib.sha256(b"test").hexdigest()}))
            evidence = Mock()
            evidence.path = root
            evidence.command.side_effect = lambda *args: SimpleNamespace(
                stdout=CHART_REVISION if "rev-parse" in args else "")
            kube = Mock()
            original = TimeoutError("original-provision-failure")
            kube.create.side_effect = original
            with patch("regression.operator.FIXTURES", root), patch("regression.operator.Kubernetes", return_value=kube), \
                 patch("regression.operator.collect_operator_failure", side_effect=RuntimeError("diagnostics-failed")):
                with self.assertRaises(TimeoutError) as caught:
                    provision(SimpleNamespace(evidence=evidence), SimpleNamespace(operator_source=root))
            self.assertIs(caught.exception, original)
            kube.close.assert_called_once()
            evidence.record.assert_called_once_with("operator-failure-diagnostics", "failed", error_type="RuntimeError")

    def test_focused_cli_withholds_exception_and_cleanup_text(self):
        workflow = (Path(__file__).resolve().parents[2] / ".github/workflows/operator-diagnostic.yml").read_text()
        source = workflow.split("<<'PYDIAGNOSE'\n", 1)[1].split("\n          PYDIAGNOSE", 1)[0]
        source = "\n".join(line[10:] for line in source.splitlines())
        with tempfile.TemporaryDirectory() as directory:
            harness = Mock()
            harness.cleanup.side_effect = RuntimeError("private-cleanup-secret")
            output, errors = io.StringIO(), io.StringIO()
            with patch.dict("os.environ", {"RUNNER_TEMP": directory}), \
                 patch("regression.runtime.Harness", return_value=harness), \
                 patch("regression.runtime.Evidence.command", return_value=SimpleNamespace(stdout="")) as command, \
                 patch("regression.operator.provision", side_effect=RuntimeError("private-provision-secret")), \
                 contextlib.redirect_stdout(output), contextlib.redirect_stderr(errors):
                with self.assertRaises(SystemExit) as caught:
                    exec(compile(source, "operator-diagnostic-workflow", "exec"), {})
            self.assertEqual(caught.exception.code, 1)
            self.assertEqual(output.getvalue() + errors.getvalue(), "")
            self.assertEqual(command.call_count, 2)
            self.assertTrue(all(call.kwargs["private"] for call in command.call_args_list))
            result = json.loads((Path(directory) / "operator-diagnostic/operator-diagnostic-execution.json").read_text())
            self.assertEqual(result["failure"], "provision-failed")
            self.assertEqual(result["cleanupErrors"], 1)
            self.assertEqual(result["remainingNewKindClusters"], 0)
            self.assertNotIn("secret", json.dumps(result))


if __name__ == "__main__":
    unittest.main()
