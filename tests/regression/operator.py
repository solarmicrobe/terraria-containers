"""Provision the user's pinned Vitess operator chart and exercise its reconciliation."""
import dataclasses
import hashlib
import json
import os
from pathlib import Path
import secrets
import socket
import time

from .kubernetes import Kubernetes, restart_chart

CHART_REPOSITORY = "https://github.com/solarmicrobe/vitess-operator-helm-charts.git"
CHART_REVISION = "9fcc1639efead327e1f5db1d879a9e6030527ae5"
UPSTREAM_REVISION = "8c4942b499db68333090651e2b9cce2da2446e42"
NODE_IMAGE = "kindest/node:v1.35.8@sha256:07b2536e30b803ed61d1677a79df6115f798ce64c80f9e22f6ed45afd09323c0"
VITESS_IMAGE = "vitess/lite:v24.0.3-mysql80"
FIXTURES = Path(__file__).with_name("operator-fixtures")


def cluster_resource(image=VITESS_IMAGE):
    """Unsharded, authenticated primary/replica cluster using upstream v2.17.1 API."""
    resources = {"requests": {"cpu": "100m", "memory": "128Mi"}, "limits": {"memory": "256Mi"}}
    return {"apiVersion": "planetscale.com/v2", "kind": "VitessCluster",
            "metadata": {"name": "regression"}, "spec": {
                "images": {"vtctld": image, "vtgate": image, "vttablet": image,
                           "vtorc": image, "vtbackup": image,
                           "mysqld": {"mysql80Compatible": image},
                           "mysqldExporter": "prom/mysqld-exporter:v0.14.0"},
                "backup": {"engine": "xtrabackup", "locations": [{"volume": {
                    "persistentVolumeClaim": {"claimName": "vitess-backups"}}}]},
                "cells": [{"name": "zone1", "gateway": {
                    "replicas": 1, "resources": resources,
                    "authentication": {"static": {"secret": {"name": "vitess-auth", "key": "users.json"}}},
                    "extraFlags": {"ddl_strategy": "direct", "tablet_refresh_interval": "5s",
                                   "mysql_server_version": "8.0.43-Vitess"}}}],
                "vitessDashboard": {"cells": ["zone1"], "replicas": 1, "resources": resources},
                "keyspaces": [{"name": "tshock", "durabilityPolicy": "none", "turndownPolicy": "Immediate",
                    "vitessOrchestrator": {"resources": resources,
                                           "extraFlags": {"instance-poll-time": "3s"}},
                    "partitionings": [{"equal": {"parts": 1, "shardTemplate": {
                        "databaseInitScriptSecret": {"name": "vitess-auth", "key": "init_db.sql"},
                        "tabletPools": [{"cell": "zone1", "type": "replica", "replicas": 2,
                            "vttablet": {"resources": resources, "extraFlags": {"db_charset": "utf8mb4"}},
                            "mysqld": {"resources": {"requests": {"cpu": "100m", "memory": "512Mi"},
                                                       "limits": {"memory": "1536Mi"}}},
                            "dataVolumeClaimTemplate": {"accessModes": ["ReadWriteOnce"],
                                "resources": {"requests": {"storage": "2Gi"}}}}]}}}]}],
                "updateStrategy": {"type": "Immediate"}}}


def unused_port():
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        return listener.getsockname()[1]


def _reset_backend(backend, evidence=None):
    """Clear only the isolated operator keyspace between independent scenarios."""
    from .fixtures import connect
    if backend.kind != "operator" or not backend.name.startswith("terraria-regression-") or backend.database != "tshock":
        raise ValueError("Refusing to reset a backend not owned by this regression")
    with connect(backend) as connection:
        with connection.cursor() as cursor:
            cursor.execute("SHOW TABLES")
            names = [row[0] for row in cursor.fetchall()]
            if evidence is not None and names:
                backup = {}
                for name in names:
                    quoted = "`" + name.replace("`", "``") + "`"
                    cursor.execute("SHOW CREATE TABLE " + quoted)
                    ddl = cursor.fetchone()[1]
                    cursor.execute("SELECT * FROM " + quoted)
                    backup[name] = {"ddl": ddl, "columns": [c[0] for c in cursor.description],
                                    "rows": cursor.fetchall()}
                evidence.artifact("private/operator-reset-" + secrets.token_hex(8) + ".json", backup)
            for name in names:
                cursor.execute("DROP TABLE `" + name.replace("`", "``") + "`")
        connection.commit()


def resolve_image(evidence, image):
    evidence.docker("pull", "--platform", "linux/amd64", image)
    info = json.loads(evidence.docker("image", "inspect", image).stdout)[0]
    digests = info.get("RepoDigests", [])
    if not digests or not all("@sha256:" in digest for digest in digests):
        raise RuntimeError("Registry did not provide an immutable digest for " + image)
    evidence.artifact("operator-images/" + image.replace("/", "_").replace(":", "_") + ".json",
                      {"requested": image, "digests": digests, "id": info["Id"], "architecture": info["Architecture"]})
    return digests[0]


@dataclasses.dataclass
class OperatorEnvironment:
    kube: Kubernetes
    backend: object
    namespace_uid: str
    cluster_uid: str

    def reset_database(self):
        if not self.kube.owned:
            raise RuntimeError("Cannot reset an environment whose owned cluster has been closed")
        namespace = self.kube.get("namespace/" + self.kube.namespace)["metadata"]
        cluster = self.kube.get("vitesscluster/regression")["metadata"]
        if (namespace["uid"] != self.namespace_uid or cluster["uid"] != self.cluster_uid
                or any(metadata.get("labels", {}).get("terraria-regression-owner") != self.kube.cluster
                       for metadata in (namespace, cluster))):
            raise RuntimeError("Owned namespace/VitessCluster identity changed; refusing database reset")
        _reset_backend(self.backend, self.kube.evidence)

    def close(self):
        self.kube.close()


def failure_status_summary(pods, cluster, events):
    """Public diagnostics contain only typed values and fixed enums, never API text."""
    def integer(value):
        return value if type(value) is int else None

    def enum(value, allowed):
        return value if isinstance(value, str) and value in allowed else "other"

    reasons = {"Completed", "Error", "OOMKilled", "ContainerCreating", "PodInitializing",
               "CrashLoopBackOff", "ImagePullBackOff", "ErrImagePull", "CreateContainerConfigError",
               "CreateContainerError", "RunContainerError", "InvalidImageName", "StartError"}
    result = {"schema": 1, "pods": [], "cluster": {}, "events": []}
    for pod in pods.get("items", []):
        status = pod.get("status", {})
        item = {"phase": enum(status.get("phase"), {"Pending", "Running", "Succeeded", "Failed", "Unknown"}),
                "conditions": [], "containers": []}
        for condition in status.get("conditions", []):
            item["conditions"].append({"type": enum(condition.get("type"),
                {"PodScheduled", "Initialized", "ContainersReady", "Ready", "PodReadyToStartContainers"}),
                "status": enum(condition.get("status"), {"True", "False", "Unknown"})})
        for container in status.get("initContainerStatuses", []) + status.get("containerStatuses", []):
            states = {}
            for field in ("state", "lastState"):
                for state, details in container.get(field, {}).items():
                    if state in {"running", "waiting", "terminated"}:
                        states[field] = {"state": state, "reason": enum(details.get("reason"), reasons),
                                         "exitCode": integer(details.get("exitCode"))}
            item["containers"].append({"ready": container.get("ready") is True,
                "restartCount": integer(container.get("restartCount")), **states})
        result["pods"].append(item)
    status = cluster.get("status", {})
    keyspace = status.get("keyspaces", {}).get("tshock", {})
    result["cluster"] = {"generation": integer(cluster.get("metadata", {}).get("generation")),
        "observedGeneration": integer(status.get("observedGeneration")),
        "readyShards": integer(keyspace.get("readyShards")), "readyTablets": integer(keyspace.get("readyTablets"))}
    event_reasons = {"FailedScheduling", "FailedMount", "FailedAttachVolume", "FailedCreate",
                     "Failed", "BackOff", "Unhealthy", "Killing", "Pulling", "Pulled", "Created",
                     "Started", "Scheduled", "Provisioning", "ProvisioningSucceeded", "FailedProvisioning"}
    for event in events.get("items", []):
        result["events"].append({"type": enum(event.get("type"), {"Normal", "Warning"}),
            "reason": enum(event.get("reason"), event_reasons), "count": integer(event.get("count"))})
    return result


def collect_operator_failure(kube):
    """Capture private pre-cleanup evidence with a two-minute/64-command budget."""
    evidence = kube.evidence
    deadline = time.monotonic() + 120
    commands = 0
    errors = 0

    def capture(name, *args):
        nonlocal commands, errors
        remaining = deadline - time.monotonic()
        if remaining <= 0 or commands >= 64:
            return None
        commands += 1
        try:
            result = kube.kubectl(*args, check=False, private=True, timeout=min(8, remaining))
            evidence.artifact("private/operator-failure/" + name, result.stdout)
            if result.returncode:
                errors += 1
                return None
            return result.stdout
        except Exception:
            errors += 1
            return None

    def capture_json(name, *args):
        value = capture(name, "get", *args, "-o", "json")
        try:
            return json.loads(value) if value is not None else {}
        except (ValueError, TypeError):
            return {}

    pods = capture_json("pods.json", "pods")
    cluster = capture_json("cluster.json", "vitesscluster/regression")
    events = capture_json("events.json", "events")
    capture_json("resources.json", "pvc,services,vitesskeyspaces,vitessshards")
    capture_json("nodes.json", "nodes")
    capture_json("system-pods.json", "pods", "-n", "kube-system")
    capture_json("system-events.json", "events", "-n", "kube-system")
    for index, pod in enumerate(pods.get("items", [])[:20]):
        containers = pod.get("spec", {}).get("initContainers", []) + pod.get("spec", {}).get("containers", [])
        for number, container in enumerate(containers[:8]):
            for previous in (False, True):
                args = ("--previous",) if previous else ()
                capture(f"pod-{index}-container-{number}-{'previous' if previous else 'current'}.log",
                        "logs", pod["metadata"]["name"], "-c", container["name"], "--tail=1000",
                        "--limit-bytes=1048576", "--timestamps=true", *args)
    summary = failure_status_summary(pods, cluster, events)
    summary["capture"] = {"commands": commands, "errors": errors,
                          "budgetExhausted": commands >= 64 or time.monotonic() >= deadline}
    evidence.artifact("operator-status-summary.json", summary)


def provision(harness, args):
    """Caller retains this environment through matrix and migration tests, then closes it."""
    from .fixtures import Backend, connect
    evidence = harness.evidence
    source = Path(getattr(args, "operator_source", None) or evidence.path / "operator-source")
    if not source.exists():
        evidence.command("git", "clone", CHART_REPOSITORY, str(source))
        evidence.command("git", "-C", str(source), "checkout", "--detach", CHART_REVISION)
    actual = evidence.command("git", "-C", str(source), "rev-parse", "HEAD").stdout.strip()
    if actual != CHART_REVISION:
        raise RuntimeError("Operator source does not match the pinned Git revision")
    if evidence.command("git", "-C", str(source), "status", "--porcelain").stdout.strip():
        raise RuntimeError("Operator source has unreviewed local modifications")
    chart = source / "charts/vitess-operator"
    crds = {file.name: hashlib.sha256(file.read_bytes()).hexdigest() for file in (chart / "crds").glob("*.yaml")}
    expected_crds = json.loads((FIXTURES / "crds-v2.17.1.sha256.json").read_text())
    if crds != expected_crds:
        raise AssertionError("Pinned chart CRD hashes do not match upstream v2.17.1")
    evidence.artifact("operator-source.json", {"repository": CHART_REPOSITORY, "revision": actual,
        "upstream_revision": UPSTREAM_REVISION, "chart": "0.16.0", "operator": "v2.17.1", "crds": crds,
        "node_image": NODE_IMAGE, "vitess_image": VITESS_IMAGE,
        "compatibility_note": "v2.17.1 emits vtorc --cell; Vitess 23 rejects it, so this fixture uses Vitess 24 where the flag was introduced"})
    name = "terraria-regression-" + secrets.token_hex(4)
    kube = Kubernetes(evidence, name, evidence.path / "kubeconfig")
    try:
        kube.create(getattr(args, "kind_node_image", None) or NODE_IMAGE)
        os.chmod(kube.kubeconfig, 0o600)
        operator_image = resolve_image(evidence, "planetscale/vitess-operator:v2.17.1")
        vitess_image = resolve_image(evidence, VITESS_IMAGE)
        kube.helm("upgrade", "--install", "vitess-operator", str(chart),
                  "--set-string", "image.tag=v2.17.1@" + operator_image.split("@", 1)[1],
                  "--wait", "--timeout", "5m")
        kube.kubectl("rollout", "status", "deployment/vitess-operator", "--timeout=3m")
        password = secrets.token_urlsafe(30)
        evidence.secrets.append(password)
        kube.apply({"apiVersion": "v1", "kind": "Secret", "metadata": {"name": "vitess-auth"},
            "stringData": {"users.json": json.dumps({"tshock": [{"UserData": "tshock", "Password": password}]}),
                           "init_db.sql": (FIXTURES / "init_db.sql").read_text()}}, private=True)
        kube.apply({"apiVersion": "v1", "kind": "Secret", "metadata": {"name": "game-database"},
                    "stringData": {"password": password, "mariadb-password": password,
                                   "mariadb-root-password": secrets.token_urlsafe(30)}}, private=True)
        kube.apply({"apiVersion": "v1", "kind": "PersistentVolumeClaim", "metadata": {"name": "vitess-backups"},
                    "spec": {"accessModes": ["ReadWriteOnce"],
                             "resources": {"requests": {"storage": "1Gi"}}}})
        resource = cluster_resource(vitess_image)
        resource["metadata"]["labels"] = {"terraria-regression-owner": kube.cluster}
        kube.apply(resource)
        deadline = time.monotonic() + 900
        gateway = None
        while time.monotonic() < deadline:
            cluster = kube.get("vitesscluster/regression")
            status = cluster.get("status", {})
            gateway_name = status.get("gatewayServiceName")
            services = kube.get("services")["items"]
            gateways = [s for s in services if s["metadata"]["name"] == gateway_name]
            if len(gateways) == 1:
                gateway = gateways[0]
                pods = kube.get("pods")["items"]
                tablets = [p for p in pods if any(c["name"] == "vttablet" for c in p["spec"]["containers"])]
                keyspace = status.get("keyspaces", {}).get("tshock", {})
                reconciled = (status.get("observedGeneration") == cluster["metadata"]["generation"]
                              and keyspace.get("readyShards") == 1 and keyspace.get("readyTablets") == 2)
                if reconciled and len(tablets) == 2 and all(any(c["type"] == "Ready" and c["status"] == "True"
                                               for c in p.get("status", {}).get("conditions", [])) for p in tablets):
                    break
            time.sleep(5)
        else:
            raise TimeoutError("Operator did not reconcile two ready tablets and VTGate within 15m")
        service_name = gateway["metadata"]["name"]
        kube.apply({"apiVersion": "v1", "kind": "Service", "metadata": {"name": "vitess-mysql"},
                    "spec": {"type": "NodePort", "selector": gateway["spec"]["selector"],
                             "ports": [{"name": "mysql", "port": 3306, "targetPort": 3306}]}})
        service = kube.get("service/vitess-mysql")
        node_port = service["spec"]["ports"][0]["nodePort"]
        nodes = kube.get("nodes")["items"]
        node_ip = next(a["address"] for a in nodes[0]["status"]["addresses"] if a["type"] == "InternalIP")
        port = unused_port()
        kube.forward("service/vitess-mysql", port, 3306)
        backend = Backend(kind="operator", name=name, game_host=node_ip, game_port=node_port,
                          sql_host="127.0.0.1", sql_port=port, database="tshock", username="tshock",
                          password=password, network="kind", container="")
        # Actual routing, elected primary, DDL and DML must work before releasing endpoint.
        deadline = time.monotonic() + 180
        while True:
            try:
                with connect(backend) as connection:
                    with connection.cursor() as cursor:
                        cursor.execute("CREATE TABLE IF NOT EXISTS regression_operator_probe (id INT PRIMARY KEY, value VARCHAR(64))")
                        cursor.execute("REPLACE INTO regression_operator_probe VALUES (1, 'reconciled')")
                        cursor.execute("SELECT value FROM regression_operator_probe WHERE id=1")
                        if cursor.fetchone()[0] != "reconciled":
                            raise AssertionError("VTGate did not route the SQL probe")
                        cursor.execute("DROP TABLE regression_operator_probe")
                    connection.commit()
                break
            except Exception as error:
                evidence.artifact("operator-sql-probe-error.json", {"type":type(error).__name__, "error":str(error)})
                if time.monotonic() >= deadline:
                    raise
                time.sleep(3)
        private = evidence.path / "operator-endpoint.private.json"
        fd = os.open(private, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "w") as file:
            json.dump(dataclasses.asdict(backend), file)
        evidence.artifact("operator-endpoint.json", {"kind": "operator", "game_host": node_ip,
            "game_port": node_port, "database": "tshock", "username": "tshock",
            "secret_refs": ["vitess-auth/users.json", "game-database/password"], "vtgate_service": service_name})
        kube.snapshot("operator-reconciled")
        evidence.artifact("kubernetes-version.json", json.loads(kube.kubectl("version", "-o", "json").stdout))
        evidence.record("operator-reconciliation", "passed", cluster=name, primary_route=True, replica_count=2)
        harness.operator_backend = backend
        return OperatorEnvironment(kube, backend,
                                   kube.get("namespace/" + kube.namespace)["metadata"]["uid"],
                                   kube.get("vitesscluster/regression")["metadata"]["uid"])
    except BaseException:
        try:
            collect_operator_failure(kube)
        except Exception as error:
            evidence.record("operator-failure-diagnostics", "failed", error_type=type(error).__name__)
        try:
            kube.close()
        except Exception as error:
            evidence.record("operator-cleanup", "failed", error=str(error))
        raise


def run(harness, releases, args):
    environment = provision(harness, args)
    try:
        selected = [r for r in releases if r.flavor == "tshock"]
        chart = Path(__file__).resolve().parents[2] / "charts/terraria"
        for release in selected[:1] + selected[-1:] if len(selected)>1 else selected:
            environment.reset_database()
            restart_chart(environment.kube, release, chart, environment.backend)
        vanilla = [r for r in releases if r.flavor == "vanilla"]
        if vanilla:
            restart_chart(environment.kube, vanilla[-1], chart)
        if selected:
            restart_chart(environment.kube, selected[-1], chart, bundled=True)
        environment.reset_database()
        return environment
    except BaseException:
        environment.close()
        raise
