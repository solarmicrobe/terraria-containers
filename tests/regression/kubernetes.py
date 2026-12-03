"""Owned kind context and real Helm deployment regression helpers (stdlib only)."""
import json
import subprocess
import time


class Kubernetes:
    def __init__(self, evidence, cluster, kubeconfig, namespace="regression"):
        self.evidence = evidence
        self.cluster = cluster
        self.kubeconfig = str(kubeconfig)
        self.namespace = namespace
        self.owned = False
        self.forwards = []

    def kubectl(self, *args, **kwargs):
        return self.evidence.command("kubectl", "--kubeconfig", self.kubeconfig,
                                     "--context", "kind-" + self.cluster,
                                     "-n", self.namespace, *args, **kwargs)

    def get(self, resource, *args):
        return json.loads(self.kubectl("get", resource, *args, "-o", "json").stdout)

    def apply(self, resource, private=False):
        return self.kubectl("apply", "-f", "-", input=json.dumps(resource), private=private)

    def helm(self, *args, **kwargs):
        return self.evidence.command("helm", "--kubeconfig", self.kubeconfig,
                                     "--kube-context", "kind-" + self.cluster,
                                     "--namespace", self.namespace, *args, **kwargs)

    def create(self, node_image):
        existing = self.evidence.command("kind", "get", "clusters").stdout.split()
        if self.cluster in existing:
            raise RuntimeError("Refusing to reuse an existing kind cluster: " + self.cluster)
        # Set ownership before creation so a partially created cluster can be removed.
        self.owned = True
        self.evidence.command("kind", "create", "cluster", "--name", self.cluster,
                              "--image", node_image, "--kubeconfig", self.kubeconfig,
                              "--wait", "180s")
        self.kubectl("create", "namespace", self.namespace)
        self.kubectl("label", "namespace", self.namespace, "terraria-regression-owner=" + self.cluster)

    def forward(self, resource, local_port, remote_port):
        log = open(self.evidence.path / ("port-forward-%s.log" % local_port), "w")
        process = subprocess.Popen(["kubectl", "--kubeconfig", self.kubeconfig,
                                    "--context", "kind-" + self.cluster,
                                    "-n", self.namespace, "port-forward", "--address", "127.0.0.1",
                                    resource, "%s:%s" % (local_port, remote_port)],
                                   stdout=log, stderr=subprocess.STDOUT)
        self.forwards.append((process, log))
        import socket
        deadline = time.monotonic() + 45
        while time.monotonic() < deadline:
            if process.poll() is not None:
                raise RuntimeError("kubectl port-forward exited; inspect its artifact")
            try:
                with socket.create_connection(("127.0.0.1", local_port), 1):
                    return
            except OSError:
                time.sleep(.5)
        raise TimeoutError("kubectl port-forward did not become ready")

    def snapshot(self, name):
        # Secret bodies are deliberately excluded from public evidence.
        resources = self.get("pods,pvc,services,vitessclusters,vitesskeyspaces,vitessshards")
        self.evidence.artifact(name + ".json", resources)
        return resources

    def close(self):
        for process, log in self.forwards:
            process.terminate()
            try:
                process.wait(timeout=10)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()
            log.close()
        self.forwards.clear()
        if self.owned:
            self.evidence.command("kind", "delete", "cluster", "--name", self.cluster)
            self.owned = False


def chart_values(release, backend=None, bundled=False):
    values = {"flavor": release.flavor, "version": release.version,
              "fullnameOverride": "game", "image": {"repository": "terraria-regression",
              "pullPolicy": "Never", "tag": release.image.split(":",1)[1]}, "world": {"name": "regression", "seed": "73129"},
              "persistence": {"size": "1Gi"},
              "resources": {"requests": {"cpu": "100m", "memory": "256Mi"},
                            "limits": {"memory": "2Gi"}}}
    if backend:
        values["database"] = {"mode": "external", "external": {
            "host": "vitess-mysql", "port": 3306, "name": backend.database,
            "username": backend.username, "existingSecret": "game-database", "passwordKey": "password"}}
    if bundled:
        values["database"] = {"mode": "bundled"}
        values["mariadb"] = {"enabled": True, "auth": {"existingSecret": "game-database"},
                             "persistence": {"size": "1Gi"}}
    return values


def wait_game(kube, timeout=600):
    deadline = time.monotonic()+timeout
    while time.monotonic()<deadline:
        pods = kube.get("pods", "-l", "app.kubernetes.io/instance=game,app.kubernetes.io/name=terraria")["items"]
        if len(pods)==1:
            pod = pods[0]
            logs = kube.kubectl("logs", pod["metadata"]["name"], "-c", "game", check=False).stdout
            statuses = pod.get("status",{}).get("containerStatuses",[])
            if any(c.get("state",{}).get("terminated") for c in statuses):
                raise RuntimeError("Chart game terminated before ready: "+logs[-3000:])
            if "Server started" in logs:
                return
        time.sleep(2)
    raise TimeoutError("Chart game did not report Server started")


def restart_chart(kube, release, chart, backend=None, bundled=False):
    """Prove chart world/PVC continuity and SQL writes across a real pod replacement."""
    kube.evidence.command("kind", "load", "docker-image", "--name", kube.cluster, release.image)
    values = chart_values(release, backend, bundled)
    kube.helm("upgrade", "--install", "game", str(chart), "-f", "-", "--wait", "--timeout", "12m",
              input=json.dumps(values))
    wait_game(kube)
    if bundled:
        import base64
        from .fixtures import Backend
        services = kube.get("services", "-l", "app.kubernetes.io/name=mariadb")["items"]
        if len(services) != 1:
            raise AssertionError("Expected one bundled MariaDB service")
        service = services[0]["metadata"]["name"]
        secret = kube.kubectl("get", "secret", "game-database", "-o", "json", private=True)
        password = base64.b64decode(json.loads(secret.stdout)["data"]["mariadb-password"]).decode()
        from .operator import unused_port
        port = unused_port()
        kube.forward("service/" + service, port, 3306)
        backend = Backend("mariadb", database="tshock", username="tshock", password=password, sql_port=port)
    pod = kube.get("pods", "-l", "app.kubernetes.io/instance=game,app.kubernetes.io/name=terraria")["items"]
    if len(pod) != 1:
        raise AssertionError("Expected one chart game pod")
    old_uid = pod[0]["metadata"]["uid"]
    claims = {p["metadata"]["name"]: p["metadata"]["uid"] for p in kube.get("pvc")["items"]}
    # Read Terraria's stable world identity, excluding mutable save-time fields.
    # Use the same validated binary parser as the Docker regression cases.
    from .runtime import parse_world_identity
    import inspect
    identity_script = ("import pathlib,struct,json\n" + inspect.getsource(parse_world_identity) +
                       "\nprint(json.dumps(parse_world_identity(pathlib.Path('/config/worlds/regression.wld').read_bytes())))")
    def identity():
        return json.loads(kube.kubectl("exec", "deployment/game", "-c", "game", "--", "python3", "-c",
                                      identity_script).stdout)
    before = identity()
    # The writable mounted world is already present before restarting; SQL sentinel
    # comes from the actual TShock schema, rather than an unrelated synthetic database.
    sql_before = None
    if backend:
        from .fixtures import connect
        with connect(backend) as connection:
            with connection.cursor() as cursor:
                cursor.execute("SHOW COLUMNS FROM `GroupList`")
                columns = [row[0] for row in cursor.fetchall()]
                if "GroupName" not in columns:
                    raise AssertionError("TShock failed to initialize its SQL schema")
                quoted = ["`" + name.replace("`", "``") + "`" for name in columns]
                source = ["%s" if name == "GroupName" else quoted[index]
                          for index, name in enumerate(columns)]
                cursor.execute("INSERT INTO `GroupList` (" + ",".join(quoted) + ") SELECT " +
                               ",".join(source) + " FROM `GroupList` LIMIT 1", ("regression_kube",))
                cursor.execute("SELECT * FROM `GroupList` WHERE GroupName=%s", ("regression_kube",))
                sql_before = cursor.fetchone()
                if not sql_before:
                    raise AssertionError("SQL state fixture was not written")
            connection.commit()
    kube.kubectl("rollout", "restart", "deployment/game")
    kube.kubectl("rollout", "status", "deployment/game", "--timeout=12m")
    wait_game(kube)
    after = identity()
    new_pod = kube.get("pods", "-l", "app.kubernetes.io/instance=game,app.kubernetes.io/name=terraria")["items"][0]
    if new_pod["metadata"]["uid"] == old_uid or before != after:
        raise AssertionError("Game restart did not replace pod and retain world identity")
    current = {p["metadata"]["name"]: p["metadata"]["uid"] for p in kube.get("pvc")["items"]}
    if any(current.get(name) != uid for name, uid in claims.items()):
        raise AssertionError("PVC identity changed on game restart")
    if backend:
        with connect(backend) as connection:
            with connection.cursor() as cursor:
                cursor.execute("SELECT * FROM `GroupList` WHERE GroupName=%s", ("regression_kube",))
                if cursor.fetchone() != sql_before:
                    raise AssertionError("SQL state changed on game restart")
    kube.evidence.record("chart-%s-%s%s" % (release.flavor, release.version, "-bundled" if bundled else ""),
                         "passed", world=after, pvc_uids=claims, pod_before=old_uid,
                         pod_after=new_pod["metadata"]["uid"], sql_group=sql_before)
    kube.helm("uninstall", "game", "--wait", "--timeout", "3m")
    # Only chart-owned PVCs; operator database PVCs must survive representative cases.
    for name in claims:
        if name == "game" or name.startswith("data-game-"):
            kube.kubectl("delete", "pvc", name, "--wait=true")
