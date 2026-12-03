"""Local contracts; actual reconcile/chart restart evidence comes from suite execution."""
import json
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

from .kubernetes import Kubernetes, chart_values
from .operator import CHART_REVISION, FIXTURES, OperatorEnvironment, cluster_resource
from .runtime import Release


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


if __name__ == "__main__":
    unittest.main()
