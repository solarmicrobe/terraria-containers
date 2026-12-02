"""Prepare writable, release-matched configuration without logging credentials."""
import json
import os
from pathlib import Path
import shutil
import socket
import time


def write_private(path, content):
    if path.exists() and path.read_text() == content:
        return
    if path.exists():
        backup = path.with_name(path.name + ".pre-chart")
        shutil.copyfile(path, backup)
        backup.chmod(0o600)
    temporary = path.with_name(path.name + ".tmp")
    temporary.write_text(content)
    temporary.chmod(0o600)
    temporary.replace(path)


def configure(settings, data=Path("/config"), external=Path("/external-config")):
    data.mkdir(parents=True, exist_ok=True)
    (data / "worlds").mkdir(exist_ok=True)
    flavor = settings["flavor"]
    server = settings["server"]
    password = os.environ.get("SERVER_PASSWORD", "")
    if flavor == "vanilla":
        path = data / "serverconfig.txt"
        source = external / "serverconfig.txt" if settings["config"]["existingSecret"] else path
        if settings["config"]["existingSecret"] and not source.is_file():
            raise ValueError("Configuration Secret must contain serverconfig.txt")
        # Existing unconfigured keys and comments survive chart upgrades.
        text = source.read_text() if source.exists() else ""
        managed = dict(settings["config"]["vanilla"])
        managed.update(port=server["port"], maxplayers=server["maxPlayers"], password=password)
        if any("\n" in str(v) or "\r" in str(v) for v in managed.values()):
            raise ValueError("Vanilla configuration values cannot contain newlines")
        lines = [line for line in text.splitlines() if line.partition("=")[0].strip() not in managed]
        lines.extend(f"{key}={value}" for key, value in managed.items())
        write_private(path, "\n".join(lines) + "\n")
    else:
        path = data / "config.json"
        source = external / "config.json" if settings["config"]["existingSecret"] else path
        if settings["config"]["existingSecret"] and not source.is_file():
            raise ValueError("Configuration Secret must contain config.json")
        document = json.loads(source.read_text()) if source.exists() else {"Settings": {}}
        if not isinstance(document.get("Settings"), dict):
            raise ValueError("TShock config.json must contain a Settings object")
        config = document["Settings"]
        config.update(settings["config"]["tshock"])
        config.update(ServerPort=server["port"], MaxSlots=server["maxPlayers"], ServerPassword=password)
        database = settings["database"]
        # Clear prior SQL fields when switching mode; never retain an old credential.
        config.update(StorageType="sqlite", SqliteDBPath=str(data / "tshock.sqlite"),
                      MySqlHost="", MySqlDbName="", MySqlUsername="", MySqlPassword="")
        # Newer versions support a connection string which takes precedence over fields.
        config.pop("MySqlConnectionString", None)
        if database["mode"] != "sqlite":
            db = database["external"]
            config.update(StorageType="mysql", MySqlHost=f"{db['host']}:{db['port']}",
                          MySqlDbName=db["name"], MySqlUsername=db["username"],
                          MySqlPassword=os.environ["DATABASE_PASSWORD"])
        write_private(path, json.dumps(document, indent=2) + "\n")
        ssc_path = data / "sscconfig.json"
        ssc_document = json.loads(ssc_path.read_text()) if ssc_path.exists() else {"Settings": {}}
        if not isinstance(ssc_document.get("Settings"), dict):
            raise ValueError("sscconfig.json must contain a Settings object")
        ssc_document["Settings"].update(settings["config"].get("ssc", {}))
        write_private(ssc_path, json.dumps(ssc_document, indent=2) + "\n")


def wait_for_database(settings, timeout=300):
    if settings["database"]["mode"] == "sqlite":
        return
    db = settings["database"]["external"]
    deadline = time.monotonic() + timeout
    while True:
        try:
            with socket.create_connection((db["host"], db["port"]), timeout=5):
                return
        except OSError:
            if time.monotonic() >= deadline:
                raise TimeoutError("Database endpoint did not become reachable") from None
            time.sleep(2)


if __name__ == "__main__":
    os.umask(0o077)
    settings = json.loads(Path("/bootstrap/settings.json").read_text())
    configure(settings)
    wait_for_database(settings)
