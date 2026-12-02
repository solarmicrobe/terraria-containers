import copy
import importlib.util
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
CHART = ROOT / "charts/terraria"
SPEC = importlib.util.spec_from_file_location("configure", CHART / "files/configure.py")
CONFIGURE = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(CONFIGURE)


def render(*args, success=True):
    result = subprocess.run(["helm", "template", "test", str(CHART), *args],
                            text=True, capture_output=True)
    if success and result.returncode:
        raise AssertionError(result.stderr)
    if not success and not result.returncode:
        raise AssertionError("Expected Helm validation failure")
    return result.stdout if success else result.stderr


class ChartTests(unittest.TestCase):
    def test_every_supported_release_renders_with_matching_image(self):
        manifest = json.loads((ROOT / "versions.json").read_text())
        chart = json.loads((CHART / "files/releases.json").read_text())
        expected = [{key: release[key] for key in ("flavor", "version", "terrariaVersion", "configProfile", "imageRevision")}
                    for release in manifest["releases"]]
        self.assertEqual(expected, chart["releases"], "Chart compatibility data must match versions.json")
        profiles = json.loads((CHART / "files/profiles.json").read_text())
        for release in chart["releases"]:
            with self.subTest(release=release):
                self.assertIn(release["configProfile"], profiles)
                output = render("--set", "flavor=" + release["flavor"], "--set-string", "version=" + release["version"])
                self.assertIn(f'{release["flavor"]}-{release["version"]}-r{release["imageRevision"]}', output)
                self.assertIn("type: Recreate", output)

    def test_external_database_secret_reference(self):
        output = render("--set", "flavor=tshock", "--set-string", "version=5.0.0",
                        "--set", "database.mode=external", "--set", "database.external.host=vtgate.database.svc",
                        "--set", "database.external.existingSecret=vtgate-credentials")
        self.assertIn("name: vtgate-credentials", output)
        self.assertIn("vtgate.database.svc", output)
        self.assertNotIn("kind: StatefulSet", output)

    def test_shutdown_timeout_tracks_pod_grace(self):
        output = render("--set", "terminationGracePeriodSeconds=180")
        self.assertIn("terminationGracePeriodSeconds: 180", output)
        self.assertIn('name: SHUTDOWN_TIMEOUT\n              value: "170"', output)
        self.assertEqual(1, output.count("name: SHUTDOWN_TIMEOUT"))

    def test_bundled_database_matches_dependency_credentials_and_service(self):
        output = render("--set", "flavor=tshock", "--set-string", "version=5.0.0",
                        "--set", "database.mode=bundled", "--set", "mariadb.enabled=true",
                        "--set", "mariadb.auth.existingSecret=db-credentials")
        self.assertIn("kind: StatefulSet", output)
        self.assertIn("test-mariadb", output)
        self.assertIn("key: mariadb-password", output)
        self.assertIn("name: db-credentials", output)

    def test_invalid_combinations_fail(self):
        cases = [
            ("--set-string", "version=1.4.0.5"),
            ("--set-string", "version=6.0.0-pre1"),
            ("--set", "database.mode=external"),
            ("--set", "mariadb.enabled=true"),
            ("--set", "config.vanilla.invented=value"),
            ("--set", "config.tshock.AutoSave=true"),
            ("--set", "config.ssc.Enabled=true"),
            ("--set", "flavor=tshock", "--set-string", "version=5.0.0", "--set", "config.tshock.WorldTileProvider=default"),
            ("--set", "flavor=tshock", "--set-string", "version=5.0.0", "--set-string", "config.tshock.BackupInterval=10"),
            ("--set", "world.name=../../escape"),
            ("--set", "server.port=0"),
            ("--set", "flavor=tshock", "--set-string", "version=5.0.0", "--set", "database.mode=external"),
        ]
        for args in cases:
            with self.subTest(args=args):
                render(*args, success=False)

    def test_version_specific_field_is_accepted_when_available(self):
        render("--set", "flavor=tshock", "--set-string", "version=5.2.0",
               "--set", "config.tshock.WorldTileProvider=default")

    def test_ssc_settings_are_separate_from_server_settings(self):
        output = render("--set", "flavor=tshock", "--set-string", "version=5.0.0",
                        "--set", "config.ssc.Enabled=true")
        self.assertIn('\\"ssc\\":{\\"Enabled\\":true}', output)


class BootstrapTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.data = Path(self.tmp.name) / "data"
        self.external = Path(self.tmp.name) / "external"
        self.settings = {"flavor": "tshock", "server": {"port": 7777, "maxPlayers": 8},
                         "config": {"tshock": {}, "vanilla": {}, "existingSecret": ""},
                         "database": {"mode": "sqlite"}}

    def configure(self):
        CONFIGURE.configure(self.settings, self.data, self.external)

    def read(self):
        return json.loads((self.data / "config.json").read_text())["Settings"]

    def test_preserve_unconfigured_settings_and_private_backup(self):
        self.configure()
        config = self.read()
        config["AutoSave"] = False
        (self.data / "config.json").write_text(json.dumps({"Settings": config}))
        self.settings["config"]["tshock"] = {"BackupInterval": 30}
        self.configure()
        self.assertFalse(self.read()["AutoSave"])
        self.assertEqual(30, self.read()["BackupInterval"])
        self.assertEqual(0o600, (self.data / "config.json").stat().st_mode & 0o777)
        self.assertTrue((self.data / "config.json.pre-chart").exists())

    def test_sql_credentials_roundtrip_and_mode_switch(self):
        self.settings["database"] = {"mode": "external", "external": {"host": "vtgate", "port": 15306, "name": "tshock", "username": "game"}}
        with patch.dict(os.environ, {"DATABASE_PASSWORD": 'p"ass\\word\nvalue'}):
            self.configure()
        config = self.read()
        self.assertEqual('p"ass\\word\nvalue', config["MySqlPassword"])
        self.assertEqual("vtgate:15306", config["MySqlHost"])
        self.settings["database"] = {"mode": "sqlite"}
        self.configure()
        self.assertEqual("", self.read()["MySqlPassword"])
        self.assertEqual("sqlite", self.read()["StorageType"])

    def test_ssc_configuration_survives_restart(self):
        self.settings["config"]["ssc"] = {"Enabled": True}
        self.configure()
        self.configure()
        settings = json.loads((self.data / "sscconfig.json").read_text())["Settings"]
        self.assertTrue(settings["Enabled"])

    def test_missing_external_config_fails_without_writing(self):
        self.settings["config"]["existingSecret"] = "missing"
        with self.assertRaisesRegex(ValueError, "must contain"):
            self.configure()
        self.assertFalse((self.data / "config.json").exists())

    def test_vanilla_preserves_comments_and_unmanaged_keys(self):
        self.settings["flavor"] = "vanilla"
        self.data.mkdir()
        (self.data / "serverconfig.txt").write_text("# personal settings\nmotd=Welcome\nport=1234\n")
        self.configure()
        text = (self.data / "serverconfig.txt").read_text()
        self.assertIn("motd=Welcome", text)
        self.assertIn("# personal settings", text)
        self.assertIn("port=7777", text)
        self.assertNotIn("port=1234", text)

    def test_vanilla_rejects_newline_injection(self):
        self.settings["flavor"] = "vanilla"
        with patch.dict(os.environ, {"SERVER_PASSWORD": "password\nport=99"}):
            with self.assertRaisesRegex(ValueError, "newlines"):
                self.configure()

    def test_database_wait_is_bounded(self):
        settings = copy.deepcopy(self.settings)
        settings["database"] = {"mode": "external", "external": {"host": "db", "port": 3306}}
        with patch.object(CONFIGURE.socket, "create_connection", side_effect=OSError()):
            with self.assertRaises(TimeoutError):
                CONFIGURE.wait_for_database(settings, timeout=0)


if __name__ == "__main__":
    unittest.main()
