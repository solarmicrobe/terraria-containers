#!/usr/bin/env python3
"""Run chart-generated TShock configuration against an isolated SQL fixture.

Requires Docker. Creates only uniquely named resources and removes them on exit.
This tests the SQL connection contract, not Kubernetes or operator provisioning.
"""
import argparse
import json
from pathlib import Path
import re
import secrets
import subprocess
import tempfile
import time
import uuid

ROOT = Path(__file__).resolve().parents[2]
VITESS_BASE_PORT = 15300
VITESS_MYSQL_PORT = VITESS_BASE_PORT + 3
MARIADB = "mariadb:11.8.10@sha256:73c35e8483b56390cc98f8d6d9840244bd03c929aea7109490641b9389a18088"
VITESS = "vitess/vttestserver:v24.0.3-mysql80@sha256:230586284ba936139d0f9afb3e7ef8d2494e0fc752cc6ed3f243bcc5082ef485"


def command(*args, check=True):
    result = subprocess.run(args, text=True, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    if check and result.returncode:
        raise RuntimeError(result.stdout)
    return result


def docker(*args, **kwargs):
    return command("docker", *args, **kwargs)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--image", default="terraria-test:tshock-5.0.0")
    parser.add_argument("--version", default="5.0.0")
    parser.add_argument("--backend", choices=["mariadb", "vitess"], default="mariadb")
    args = parser.parse_args()
    name = "terraria-db-test-" + uuid.uuid4().hex[:10]
    db, game, volume = name + "-db", name + "-game", name + "-data"
    password = secrets.token_hex(16) if args.backend == "mariadb" else ""
    port = 3306 if args.backend == "mariadb" else VITESS_MYSQL_PORT
    username = "tshock" if args.backend == "mariadb" else "root"

    def sql(query):
        binary = "mariadb" if args.backend == "mariadb" else "mysql"
        result = subprocess.run(["docker", "exec", "-e", "MYSQL_PWD=" + password, db, binary,
                                 "--protocol=TCP", "-h127.0.0.1", "-P" + str(port),
                                 "-u" + username, "-N", "tshock", "-e", query],
                                text=True, capture_output=True)
        if result.returncode:
            raise RuntimeError(result.stderr)
        return result.stdout.strip()

    def ready():
        deadline = time.monotonic() + 360
        while time.monotonic() < deadline:
            state = json.loads(docker("inspect", game).stdout)[0]["State"]
            logs = docker("logs", "--since", state["StartedAt"], game).stdout
            if not state["Running"]:
                raise RuntimeError("Game exited before readiness:\n" + logs)
            if "Listening on port" in logs or "Server started" in logs:
                return
            time.sleep(2)
        raise RuntimeError("Game readiness timeout:\n" + docker("logs", game).stdout)

    with tempfile.TemporaryDirectory(prefix=name) as temporary:
        path = Path(temporary)
        database_values = (["--set", "database.mode=bundled", "--set", "mariadb.enabled=true",
                            "--set", "mariadb.fullnameOverride=" + db,
                            "--set", "mariadb.auth.existingSecret=test-only"] if args.backend == "mariadb" else
                           ["--set", "database.mode=external", "--set", "database.external.host=" + db,
                            "--set", "database.external.port=" + str(port),
                            "--set", "database.external.username=" + username,
                            "--set", "database.external.existingSecret=test-only"])
        output = command("helm", "template", name, str(ROOT / "charts/terraria"),
                         "--set", "flavor=tshock", "--set-string", "version=" + args.version,
                         *database_values, "--set", "config.ssc.Enabled=true").stdout
        settings = json.loads(json.loads(re.search(r"^  settings.json: (.*)$", output, re.M)[1]))
        (path / "settings.json").write_text(json.dumps(settings))
        (path / "configure.py").write_text((ROOT / "charts/terraria/files/configure.py").read_text())
        docker("network", "create", name)
        docker("volume", "create", volume)
        try:
            if args.backend == "mariadb":
                docker("run", "-d", "--name", db, "--network", name,
                       "-e", "MARIADB_ROOT_PASSWORD=" + secrets.token_hex(16),
                       "-e", "MARIADB_DATABASE=tshock", "-e", "MARIADB_USER=tshock",
                       "-e", "MARIADB_PASSWORD=" + password, MARIADB)
            else:
                docker("run", "-d", "--platform", "linux/amd64", "--name", db, "--network", name,
                       "-e", "PORT=" + str(VITESS_BASE_PORT), "-e", "KEYSPACES=tshock", "-e", "NUM_SHARDS=1",
                       "-e", "MYSQL_BIND_HOST=0.0.0.0", "-e", "VTCOMBO_BIND_HOST=0.0.0.0",
                       VITESS)
            deadline = time.monotonic() + 180
            while True:
                try:
                    sql("SELECT 1")
                    break
                except RuntimeError:
                    if time.monotonic() > deadline:
                        raise RuntimeError("Database readiness failed:\n" + docker("logs", db).stdout)
                    time.sleep(2)
            docker("run", "--rm", "--platform", "linux/amd64", "--network", name,
                   "-v", volume + ":/config", "-v", str(path) + ":/bootstrap:ro",
                   "-e", "DATABASE_PASSWORD=" + password, "--entrypoint", "python3",
                   args.image, "/bootstrap/configure.py")
            docker("run", "-d", "-i", "--platform", "linux/amd64", "--cap-drop=ALL",
                   "--security-opt=no-new-privileges:true", "--name", game,
                   "--network", name, "-v", volume + ":/config", args.image,
                   "-world", "/config/worlds/smoke.wld", "-autocreate", "1", "-worldname", "smoke")
            ready()
            docker("exec", game, "test", "-s", "/config/worlds/smoke.wld")
            tables = sql("SHOW TABLES")
            assert "tsCharacter" in tables, tables
            # Exercise TShock's account writer, rather than inserting a synthetic SQL row.
            docker("exec", game, "bash", "-c",
                   "printf 'user add integration integration-test-password owner\\n' > /proc/1/fd/3")
            deadline = time.monotonic() + 20
            count = sql("SELECT COUNT(*) FROM Users WHERE Username='integration'")
            while count != "1":
                if time.monotonic() > deadline:
                    raise RuntimeError("TShock account query returned " + repr(count) + ":\n" + docker("logs", game).stdout)
                time.sleep(1)
                count = sql("SELECT COUNT(*) FROM Users WHERE Username='integration'")
            docker("stop", "--time", "45", game)
            assert json.loads(docker("inspect", game).stdout)[0]["State"]["ExitCode"] == 0
            docker("start", game)
            ready()
            assert sql("SELECT COUNT(*) FROM Users WHERE Username='integration'") == "1"
            assert "tsCharacter" in sql("SHOW TABLES")
            docker("stop", "--time", "45", game)
            assert json.loads(docker("inspect", game).stdout)[0]["State"]["ExitCode"] == 0
            print(f"PASS {args.backend}: TShock {args.version}, chart bootstrap, schema, account write, world restart, persistent account")
        finally:
            docker("rm", "-fv", game, db, check=False)
            docker("volume", "rm", volume, check=False)
            docker("network", "rm", name, check=False)


if __name__ == "__main__":
    main()
