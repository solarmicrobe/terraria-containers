"""Disposable runner-only ABA proof; never change the application's security settings.

Primary references:
https://vitess.io/docs/faq/troubleshooting/common-errors/error-could-not-open-required-defaults-file/
https://ubuntu.com/server/docs/how-to/security/apparmor/
https://dev.mysql.com/doc/refman/8.0/en/option-file-options.html
"""
import argparse
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'tests'))
from regression.kubernetes import Kubernetes
from regression.operator import NODE_IMAGE
from regression.runtime import Evidence

PROFILE = '/usr/sbin/mysqld'
PROFILE_FILE = '/etc/apparmor.d/usr.sbin.mysqld'
IMAGE = 'vitess/lite@sha256:47a571605506aa14d2801036ef846f7f3c29b589a71228a0c79b3484783ea06f'
CONFIG = '/vt/vtdataroot/vt_0000000001/my.cnf'
CONTENT = '[mysqld]\nport=17319\n'
PRIVATE = 'private/apparmor-probe/'
REVIEWED_SOURCE_SHA = '0c242ac102a58b00c9e879cef5671dec35fe0c8ec45d85fa01bbea926d63775d'
REVIEWED_POLICY_SHA = '23ed6dca73ebda8e59206872e070cce3abb38745d05c76c2a525cca1393581b9'
REVIEWED_PROOF = {'run': 47153678117, 'source': '2713f850de04f1143dc8e5fbed04c2a15223397e',
                  'faq': 'https://vitess.io/docs/faq/troubleshooting/common-errors/error-could-not-open-required-defaults-file/'}


class PrivateEvidence(Evidence):
    def command(self, *args, check=True, private=True, **kwargs):
        result = super().command(*args, check=False, private=True, **kwargs)
        capture = PRIVATE + f'command-{time.time_ns()}-{self.sequence:06d}'
        self.artifact(capture + '.txt', result.stdout)
        self.artifact(capture + '.json', {'argv': list(map(str, args)), 'returncode': result.returncode})
        if check and result.returncode:
            raise RuntimeError('Private probe command failed')
        return result


def state_path(evidence):
    return evidence.path / 'apparmor-probe-state.json'


def save(evidence, state):
    evidence.artifact('apparmor-probe-state.json.tmp', state).replace(state_path(evidence))
    evidence.artifact(PRIVATE + 'state.json.tmp', state).replace(evidence.path / PRIVATE / 'state.json')


def profiles(evidence):
    return sorted(evidence.command('sudo', 'cat', '/sys/kernel/security/apparmor/profiles').stdout.splitlines())


def validate_policy(names, loaded):
    if names.splitlines() != [PROFILE] or loaded.count(PROFILE + ' (enforce)') != 1:
        raise RuntimeError('Expected exactly one enforced mysqld profile')


def check_read(result, denied):
    if denied:
        if result.returncode == 0 or 'Failed to open required defaults file: ' + CONFIG not in result.stdout:
            raise RuntimeError('Expected defaults-file denial was not reproduced')
    elif result.returncode != 0 or '--port=17319' not in result.stdout:
        raise RuntimeError('Sentinel defaults-file read did not succeed')


def guard(evidence):
    """Unload only the reviewed runner policy; unfamiliar hosts fail before mutation."""
    if sys.platform != 'linux':
        raise RuntimeError('Unsupported runner OS')
    release = evidence.command('cat', '/etc/os-release').stdout.splitlines()
    if 'ID=ubuntu' not in release or 'VERSION_ID="24.04"' not in release:
        raise RuntimeError('Unsupported runner image')
    if evidence.command('cat', '/sys/module/apparmor/parameters/enabled').stdout.strip() != 'Y':
        raise RuntimeError('AppArmor is not active')
    loaded = profiles(evidence)  # A read failure must never be interpreted as absence.
    target = [line for line in loaded if line.startswith((PROFILE + ' ', PROFILE + '//'))]
    state = {'profile': PROFILE, 'mode': 'guard', 'reviewedProof': REVIEWED_PROOF,
             'unloadAttempted': False, 'restored': False, 'loadedProfiles': loaded,
             'allowAdditionalProfiles': True}
    try:
        Path(PROFILE_FILE).stat()
        source_exists = True
    except FileNotFoundError:
        source_exists = False
    if source_exists:
        original = evidence.command('sudo', 'sha256sum', PROFILE_FILE).stdout.split()[0]
        policy = evidence.artifact(PRIVATE + 'policy.flattened',
                                  evidence.command('sudo', 'apparmor_parser', '-p', PROFILE_FILE).stdout)
        names = evidence.command('apparmor_parser', '-N', str(policy)).stdout.splitlines()
        digest = hashlib.sha256(policy.read_bytes()).hexdigest()
        if names != [PROFILE] or original != REVIEWED_SOURCE_SHA or digest != REVIEWED_POLICY_SHA:
            raise RuntimeError('Runner policy differs from the reviewed ABA proof')
        state.update(profileFileSHA256=original, policySHA256=digest)
    elif target:
        raise RuntimeError('Loaded profile has no restorable source')
    if not target:
        state['status'] = 'profile-absent'
        save(evidence, state)
        return
    if target != [PROFILE + ' (enforce)']:
        raise RuntimeError('Unsupported mysqld profile mode or child profiles')
    state.update(status='removing-reviewed-profile', unloadAttempted=True)
    save(evidence, state)
    evidence.command('sudo', 'apparmor_parser', '-R', str(policy), timeout=30)
    if profiles(evidence) != [line for line in loaded if line != PROFILE + ' (enforce)']:
        raise RuntimeError('Unexpected profile inventory after scoped removal')
    state['status'] = 'reviewed-profile-removed'
    save(evidence, state)


def restore(evidence):
    path = state_path(evidence)
    try:
        state = json.loads(path.read_text())
    except FileNotFoundError:
        return
    if not state.get('unloadAttempted'):
        return
    policy = evidence.path / PRIVATE / 'policy.flattened'
    if state['profile'] != PROFILE or hashlib.sha256(policy.read_bytes()).hexdigest() != state['policySHA256']:
        raise RuntimeError('Saved profile integrity mismatch')
    evidence.command('sudo', 'apparmor_parser', '-r', str(policy), timeout=30)
    current = profiles(evidence)
    baseline = state['loadedProfiles']
    if state.get('allowAdditionalProfiles'):
        target = [line for line in current if line.startswith((PROFILE + ' ', PROFILE + '//'))]
        inventory_matches = set(baseline).issubset(current) and target == [PROFILE + ' (enforce)']
    else:
        inventory_matches = current == baseline
    if not inventory_matches:
        raise RuntimeError('Restored profile inventory differs')
    original = evidence.command('sudo', 'sha256sum', PROFILE_FILE).stdout.split()[0]
    if original != state['profileFileSHA256']:
        raise RuntimeError('Original profile file changed')
    state['unloadAttempted'] = False
    state['restored'] = True
    state['additionalRuntimeProfiles'] = sorted(set(current) - set(baseline))
    save(evidence, state)


def probe(evidence):
    state = {'profile': PROFILE, 'unloadAttempted': False, 'restored': False}
    kube = Kubernetes(evidence, 'terraria-regression-aa-' + str(time.time_ns()), evidence.path / 'kubeconfig')
    outcome, cleanup_errors, phase = 'fail', 0, 'policy'
    try:
        # All prerequisites and the reproducer must pass before any host policy mutation.
        raw_policy = evidence.command('sudo', 'cat', PROFILE_FILE).stdout
        policy = evidence.artifact(PRIVATE + 'policy.flattened',
                                  evidence.command('sudo', 'apparmor_parser', '-p', PROFILE_FILE).stdout)
        names = evidence.command('apparmor_parser', '-N', str(policy)).stdout
        loaded = profiles(evidence)
        validate_policy(names, loaded)
        state.update(profileFileSHA256=hashlib.sha256(raw_policy.encode()).hexdigest(),
                     policySHA256=hashlib.sha256(policy.read_bytes()).hexdigest(), loadedProfiles=loaded)
        save(evidence, state)
        phase = 'kind'
        kube.create(NODE_IMAGE)
        Path(kube.kubeconfig).chmod(0o600)
        phase = 'pod'
        kube.apply({'apiVersion': 'v1', 'kind': 'Pod', 'metadata': {'name': 'mysqld-read-probe'},
                    'spec': {'restartPolicy': 'Never', 'automountServiceAccountToken': False,
                             'securityContext': {'fsGroup': 999},
                             'containers': [{'name': 'probe', 'image': IMAGE,
                                 'command': ['/bin/sh', '-ec', 'exec sleep 900'],
                                 'securityContext': {'runAsUser': 999},
                                 'volumeMounts': [{'name': 'data', 'mountPath': '/vt/vtdataroot'}]}],
                             'volumes': [{'name': 'data', 'emptyDir': {}}]}})
        kube.kubectl('wait', '--for=condition=Ready', 'pod/mysqld-read-probe', '--timeout=180s', timeout=200)
        def execute(*args, **kwargs):
            return kube.kubectl('exec', 'mysqld-read-probe', '--', *args, **kwargs)
        execute('/bin/sh', '-ec', "umask 077; mkdir -p /vt/vtdataroot/vt_0000000001; printf '[mysqld]\\nport=17319\\n' > " + CONFIG)
        def file_proof():
            if execute('cat', CONFIG).stdout != CONTENT:
                raise RuntimeError('DAC read failed')
            digest = execute('sha256sum', CONFIG).stdout.split()[0]
            stat = execute('stat', '-c', '%u %g %a %s', CONFIG).stdout.strip()
            if digest != hashlib.sha256(CONTENT.encode()).hexdigest() or stat != f'999 999 600 {len(CONTENT)}':
                raise RuntimeError('Probe config ownership/hash changed')
            return {'sha256': digest, 'stat': stat}
        def read_defaults():
            file_proof()
            return execute(PROFILE, '--defaults-file=' + CONFIG, '--print-defaults', check=False, timeout=30)
        started = int(time.time())
        phase = 'denial'
        check_read(read_defaults(), denied=True)
        phase = 'audit'
        for attempt in range(5):
            audit = evidence.command('sudo', 'journalctl', '-k', '--since', '@' + str(started), '--no-pager', timeout=10).stdout
            if any('apparmor="DENIED"' in line and 'profile="' + PROFILE + '"' in line
                   and 'name="' + CONFIG + '"' in line for line in audit.splitlines()):
                break
            time.sleep(1)
        else:
            raise RuntimeError('Matching kernel AppArmor denial not observed')
        # kind/Docker may load their own profiles during setup; snapshot immediately before removal.
        loaded = profiles(evidence)
        validate_policy(names, loaded)
        state.update(loadedProfiles=loaded, before=file_proof(), auditDenied=True, unloadAttempted=True)
        save(evidence, state)  # Durable recovery receipt precedes the mutation.
        phase = 'remove'
        evidence.command('sudo', 'apparmor_parser', '-R', str(policy), timeout=30)
        if profiles(evidence) != [line for line in loaded if line != PROFILE + ' (enforce)']:
            raise RuntimeError('Unexpected profile inventory after scoped removal')
        phase = 'read-unloaded'
        check_read(read_defaults(), denied=False)
        state['after'] = file_proof()
        state['readAfterRemoval'] = True
        save(evidence, state)
        phase = 'restore'
        restore(evidence)
        state = json.loads(state_path(evidence).read_text())
        phase = 'denial-restored'
        check_read(read_defaults(), denied=True)
        state['deniedAfterRestore'] = True
        state['configUnchanged'] = state['before'] == state['after'] == file_proof()
        save(evidence, state)
        outcome, phase = 'pass', 'complete'
    except Exception:
        # Raw API/audit/exception text remains in private evidence.
        pass
    finally:
        try:
            restore(evidence)
        except Exception:
            cleanup_errors += 1
        try:
            kube.close()
            if kube.cluster in evidence.command('kind', 'get', 'clusters', timeout=30).stdout.split():
                cleanup_errors += 1
        except Exception:
            cleanup_errors += 1
        final = json.loads(state_path(evidence).read_text()) if state_path(evidence).exists() else {}
        evidence.artifact('apparmor-probe-summary.json', {
            'scope': 'mysqld-apparmor-ABA', 'outcome': outcome, 'stage': phase, 'cleanupErrors': cleanup_errors,
            'image': IMAGE, 'nodeImage': NODE_IMAGE,
            'profileFileSHA256': final.get('profileFileSHA256'), 'policySHA256': final.get('policySHA256'),
            'auditDenied': final.get('auditDenied') is True, 'readAfterRemoval': final.get('readAfterRemoval') is True,
            'restored': final.get('restored') is True, 'deniedAfterRestore': final.get('deniedAfterRestore') is True,
            'configUnchanged': final.get('configUnchanged') is True,
            'source': subprocess.check_output(['git', 'rev-parse', 'HEAD'], text=True).strip()})
    return 0 if outcome == 'pass' and cleanup_errors == 0 else 1


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('action', choices=['probe', 'guard', 'restore'])
    parser.add_argument('--evidence', required=True)
    args = parser.parse_args()
    evidence = PrivateEvidence(args.evidence)
    try:
        result = {'probe': probe, 'guard': guard, 'restore': restore}[args.action](evidence)
    except Exception:
        result = 1
    raise SystemExit(result or 0)
