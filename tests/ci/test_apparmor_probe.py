"""Fail-closed boundaries for the disposable hosted AppArmor experiment."""
import importlib.util
import json
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

spec = importlib.util.spec_from_file_location('apparmor_probe', Path(__file__).resolve().parents[2] / '.github/scripts/apparmor_probe.py')
probe = importlib.util.module_from_spec(spec)
spec.loader.exec_module(probe)


class AppArmorProbeTests(unittest.TestCase):
    def test_requires_only_exact_profile_in_enforce_mode(self):
        probe.validate_policy(probe.PROFILE, [probe.PROFILE + ' (enforce)'])
        for names, loaded in [(probe.PROFILE + '\nother', [probe.PROFILE + ' (enforce)']),
                              (probe.PROFILE, [probe.PROFILE + ' (complain)']),
                              ('other', [probe.PROFILE + ' (enforce)'])]:
            with self.assertRaises(RuntimeError):
                probe.validate_policy(names, loaded)

    def test_denial_and_success_require_exact_config_and_sentinel(self):
        probe.check_read(SimpleNamespace(returncode=1, stdout='Failed to open required defaults file: ' + probe.CONFIG), True)
        probe.check_read(SimpleNamespace(returncode=0, stdout='--port=17319'), False)
        for result, denied in [(SimpleNamespace(returncode=0, stdout=''), False),
                               (SimpleNamespace(returncode=1, stdout='unrelated failure'), True),
                               (SimpleNamespace(returncode=0, stdout='--port=17319'), True)]:
            with self.assertRaises(RuntimeError):
                probe.check_read(result, denied)

    def test_restore_rejects_modified_snapshot_without_running_privileged_command(self):
        with tempfile.TemporaryDirectory() as directory:
            evidence = probe.PrivateEvidence(directory)
            policy = evidence.artifact(probe.PRIVATE + 'policy.flattened', 'original')
            probe.save(evidence, {'profile': probe.PROFILE, 'unloadAttempted': True,
                                 'policySHA256': probe.hashlib.sha256(policy.read_bytes()).hexdigest()})
            policy.write_text('modified')
            with patch.object(evidence, 'command') as command:
                with self.assertRaises(RuntimeError):
                    probe.restore(evidence)
                command.assert_not_called()
            self.assertTrue(json.loads(probe.state_path(evidence).read_text())['unloadAttempted'])

    def test_restore_keeps_attempt_checkpoint_until_inventory_and_hash_match(self):
        with tempfile.TemporaryDirectory() as directory:
            evidence = probe.PrivateEvidence(directory)
            policy = evidence.artifact(probe.PRIVATE + 'policy.flattened', 'original')
            loaded = [probe.PROFILE + ' (enforce)']
            state = {'profile': probe.PROFILE, 'unloadAttempted': True,
                     'policySHA256': probe.hashlib.sha256(policy.read_bytes()).hexdigest(),
                     'loadedProfiles': loaded, 'profileFileSHA256': 'a' * 64}
            probe.save(evidence, state)
            def command(*args, **kwargs):
                self.assertTrue(json.loads(probe.state_path(evidence).read_text())['unloadAttempted'])
                output = ('a' * 64 + ' filename') if 'sha256sum' in args else '\n'.join(loaded)
                return SimpleNamespace(stdout=output)
            with patch.object(evidence, 'command', side_effect=command):
                probe.restore(evidence)
            result = json.loads(probe.state_path(evidence).read_text())
            self.assertFalse(result['unloadAttempted'])
            self.assertTrue(result['restored'])
            probe.save(evidence, state)
            with patch.object(evidence, 'command', side_effect=RuntimeError('restore-failed')):
                with self.assertRaises(RuntimeError):
                    probe.restore(evidence)
            self.assertTrue(json.loads(probe.state_path(evidence).read_text())['unloadAttempted'])


if __name__ == '__main__':
    unittest.main()
