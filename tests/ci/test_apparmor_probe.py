"""Fail-closed boundaries for the disposable hosted AppArmor experiment."""
import importlib.util
import contextlib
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
    @contextlib.contextmanager
    def guard_case(self, directory, loaded, *, source_exists=True, known_hash=True, active='Y'):
        evidence = probe.PrivateEvidence(directory)
        source = Path(directory) / 'source-profile'
        if source_exists:
            source.write_text('source')
        source_sha = probe.hashlib.sha256(b'source').hexdigest()
        policy_sha = probe.hashlib.sha256(b'policy').hexdigest()
        calls = []
        def command(*args, **kwargs):
            calls.append(args)
            if '-R' in args:
                self.assertTrue(json.loads(probe.state_path(evidence).read_text())['unloadAttempted'])
            if '/etc/os-release' in args:
                output = 'ID=ubuntu\nVERSION_ID="24.04"\n'
            elif '/sys/module/apparmor/parameters/enabled' in args:
                output = active
            elif 'sha256sum' in args:
                output = source_sha + ' filename'
            elif '-N' in args:
                output = probe.PROFILE
            else:
                output = 'policy'
            return SimpleNamespace(stdout=output)
        after = [line for line in loaded if line != probe.PROFILE + ' (enforce)']
        with patch.object(probe.sys, 'platform', 'linux'), patch.object(probe, 'PROFILE_FILE', str(source)), \
             patch.object(probe, 'REVIEWED_SOURCE_SHA', source_sha if known_hash else 'unknown'), \
             patch.object(probe, 'REVIEWED_POLICY_SHA', policy_sha), \
             patch.object(probe, 'profiles', side_effect=[loaded, after]), \
             patch.object(evidence, 'command', side_effect=command):
            yield evidence, calls

    def test_guard_checks_known_policy_and_checkpoints_before_exact_removal(self):
        with tempfile.TemporaryDirectory() as directory, self.guard_case(directory, [probe.PROFILE + ' (enforce)']) as (evidence, calls):
            probe.guard(evidence)
            self.assertEqual(sum('-R' in call for call in calls), 1)
            state = json.loads(probe.state_path(evidence).read_text())
            self.assertTrue(state['unloadAttempted'])
            self.assertEqual(state['status'], 'reviewed-profile-removed')
            self.assertTrue(state['allowAdditionalProfiles'])

    def test_guard_unknown_hash_or_mode_never_removes_policy(self):
        for loaded, known_hash in [([probe.PROFILE + ' (enforce)'], False),
                                   ([probe.PROFILE + ' (complain)'], True)]:
            with self.subTest(loaded=loaded), tempfile.TemporaryDirectory() as directory, \
                 self.guard_case(directory, loaded, known_hash=known_hash) as (evidence, calls):
                with self.assertRaises(RuntimeError):
                    probe.guard(evidence)
                self.assertFalse(any('-R' in call for call in calls))

    def test_guard_absence_requires_active_readable_inventory(self):
        with tempfile.TemporaryDirectory() as directory, self.guard_case(directory, [], source_exists=False) as (evidence, calls):
            probe.guard(evidence)
            self.assertEqual(json.loads(probe.state_path(evidence).read_text())['status'], 'profile-absent')
            self.assertFalse(any('-R' in call for call in calls))
        with tempfile.TemporaryDirectory() as directory, self.guard_case(directory, []) as (evidence, calls), \
             patch.object(Path, 'stat', side_effect=PermissionError):
            with self.assertRaises(PermissionError):
                probe.guard(evidence)
            self.assertFalse(any('-R' in call for call in calls))
        with tempfile.TemporaryDirectory() as directory, self.guard_case(directory, [], source_exists=False, active='N') as (evidence, calls):
            with self.assertRaises(RuntimeError):
                probe.guard(evidence)
            self.assertFalse(any('-R' in call for call in calls))
        with tempfile.TemporaryDirectory() as directory, self.guard_case(directory, [], source_exists=False) as (evidence, calls), \
             patch.object(probe, 'profiles', side_effect=PermissionError):
            with self.assertRaises(PermissionError):
                probe.guard(evidence)
            self.assertFalse(any('-R' in call for call in calls))

    def test_guard_restore_allows_new_profiles_but_rejects_changed_baseline_mode(self):
        for current, succeeds in [([probe.PROFILE + ' (enforce)', 'baseline (enforce)', 'runtime (enforce)'], True),
                                  ([probe.PROFILE + ' (enforce)', 'baseline (complain)'], False)]:
            with self.subTest(current=current), tempfile.TemporaryDirectory() as directory:
                evidence = probe.PrivateEvidence(directory)
                policy = evidence.artifact(probe.PRIVATE + 'policy.flattened', 'policy')
                probe.save(evidence, {'profile': probe.PROFILE, 'unloadAttempted': True,
                    'policySHA256': probe.hashlib.sha256(policy.read_bytes()).hexdigest(),
                    'profileFileSHA256': 'a' * 64, 'allowAdditionalProfiles': True,
                    'loadedProfiles': [probe.PROFILE + ' (enforce)', 'baseline (enforce)']})
                with patch.object(probe, 'profiles', return_value=current), \
                     patch.object(evidence, 'command', return_value=SimpleNamespace(stdout='a' * 64 + ' filename')):
                    if succeeds:
                        probe.restore(evidence)
                    else:
                        with self.assertRaises(RuntimeError):
                            probe.restore(evidence)
                state = json.loads(probe.state_path(evidence).read_text())
                self.assertEqual(state['unloadAttempted'], not succeeds)

    def test_partial_checkpoint_write_preserves_restoration_receipt(self):
        with tempfile.TemporaryDirectory() as directory:
            evidence = probe.PrivateEvidence(directory)
            probe.save(evidence, {'unloadAttempted': True})
            def partial_write(name, data):
                (evidence.path / name).write_text('{partial')
                raise OSError('interrupted-write')
            with patch.object(evidence, 'artifact', side_effect=partial_write):
                with self.assertRaises(OSError):
                    probe.save(evidence, {'unloadAttempted': False})
            self.assertTrue(json.loads(probe.state_path(evidence).read_text())['unloadAttempted'])

    def test_isolated_guard_logs_never_overwrite_suite_evidence(self):
        with tempfile.TemporaryDirectory() as directory:
            suite = probe.Evidence(directory)
            original = suite.artifact('commands/000001.log', 'suite-build-proof')
            guard_path = suite.path / 'private/apparmor-guard'
            with patch('regression.runtime.subprocess.run', return_value=SimpleNamespace(stdout='private-guard-log', returncode=0)):
                probe.PrivateEvidence(guard_path).command('guard-command')
                probe.PrivateEvidence(guard_path).command('restore-command')
            self.assertEqual(original.read_text(), 'suite-build-proof')
            self.assertEqual(len(list((guard_path / probe.PRIVATE).glob('command-*.txt'))), 2)
        root = Path(__file__).resolve().parents[2]
        for filename, base in [('operator-diagnostic.yml', 'operator-diagnostic'), ('regression.yml', 'regression-evidence')]:
            source = (root / '.github/workflows' / filename).read_text()
            for action in ('guard', 'restore'):
                self.assertIn('apparmor_probe.py ' + action + ' --evidence "$RUNNER_TEMP/' + base + '/private/apparmor-guard"', source)
            self.assertIn('for name in operator-failure apparmor-guard; do', source)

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
