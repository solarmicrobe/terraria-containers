"""Owned Docker resources and durable, redacted command evidence."""
from dataclasses import dataclass
from pathlib import Path
import hashlib
import json
import os
import re
import struct
import subprocess
import time
import uuid

ROOT = Path(__file__).resolve().parents[2]


@dataclass(frozen=True)
class Release:
    flavor: str
    version: str
    manifest: dict

    @property
    def image(self):
        return f"terraria-regression:{self.flavor}-{self.version}-r{self.manifest['imageRevision']}"


def load_releases(path=ROOT / 'versions.json'):
    releases = [Release(r['flavor'], r['version'], r) for r in json.loads(Path(path).read_text())['releases']]
    if any(not re.fullmatch(r'\d+(\.\d+)*', r.version) for r in releases):
        raise ValueError('Regression manifest contains a non-stable release')
    return sorted(releases, key=lambda r: (r.flavor, tuple(map(int, r.version.split('.')))))


class Evidence:
    def __init__(self, path):
        self.path = Path(path).resolve()
        self.path.mkdir(parents=True, exist_ok=True)
        self.path.chmod(0o700)
        self.secrets = []
        self.sequence = 0
        self.results = []

    def redact(self, value):
        for secret in self.secrets:
            if secret:
                value = value.replace(secret, '[REDACTED]')
        return value

    def artifact(self, name, data):
        path = self.path / name
        path.parent.mkdir(parents=True, exist_ok=True)
        content = data if isinstance(data, str) else json.dumps(data, indent=2, default=str)
        path.write_text(self.redact(content))
        path.chmod(0o600)
        return path

    def command(self, *args, check=True, input=None, private=False, timeout=1200):
        self.sequence += 1
        stem = f'commands/{self.sequence:06d}'
        started = time.time()
        try:
            result = subprocess.run(list(map(str, args)), input=input, text=True,
                                    stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=timeout)
        except (OSError, subprocess.TimeoutExpired) as error:
            self.artifact(stem + '.json', {'argv': ['[private command]'] if private else list(map(str,args)), 'started':started,
                                          'error': type(error).__name__, 'private':private})
            raise
        self.artifact(stem + '.log', '[private output withheld]' if private else result.stdout)
        self.artifact(stem + '.json', {'argv': ['[private command]'] if private else list(map(str,args)),
                                      'started':started,'duration':time.time()-started,
                                      'returncode':result.returncode})
        if check and result.returncode:
            raise RuntimeError(f'Command failed ({result.returncode}); see {stem}.log: ' + self.redact(result.stdout[-3000:]))
        return result

    def docker(self, *args, **kwargs):
        return self.command('docker', *args, **kwargs)

    def record(self, name, status, **details):
        status = {'passed':'pass', 'failed':'fail'}.get(status, status)
        self.results.append(dict(name=name,status=status,**details))
        self.artifact('results.json', self.results)

    def case(self, name, callback):
        try:
            result = callback()
            self.record(name,'pass',result=result)
            return result
        except Exception as error:
            self.record(name,'fail',error=self.redact(str(error)))
            raise


def parse_world_identity(data):
    """Read invariant Terraria world header fields; save bytes deliberately vary."""
    version = struct.unpack_from('<i',data)[0]
    if version < 135 or data[4:11] != b'relogic':
        raise ValueError('Unsupported/corrupt Terraria world header')
    sections = struct.unpack_from('<h',data,24)[0]
    if sections < 2:
        raise ValueError('Missing world header section')
    offset = struct.unpack_from('<i',data,26)[0]
    length = shift = 0
    while True:
        byte = data[offset]; offset += 1
        length |= (byte & 127) << shift
        if not byte & 128: break
        shift += 7
        if shift > 28: raise ValueError('Invalid world name')
    name = data[offset:offset+length].decode('utf-8'); offset += length
    if version >= 179:
        # Seed is a .NET length-prefixed string, followed by generator version.
        seed_length = shift = 0
        while True:
            byte = data[offset]; offset += 1
            seed_length |= (byte & 127) << shift
            if not byte & 128: break
            shift += 7
            if shift > 28: raise ValueError('Invalid world seed')
        offset += seed_length + 8
    guid = data[offset:offset+16].hex() if version >= 181 else None
    if version >= 181: offset += 16
    world_id = struct.unpack_from('<i',data,offset)[0]
    return {'name':name,'world_id':world_id,'guid':guid}


class Harness:
    def __init__(self, evidence):
        self.evidence = evidence
        self.prefix = 'terraria-regression-' + uuid.uuid4().hex[:10]
        self.resources = []
        self.game_volumes = {}
        self.counter = 0
        self.world_templates = {}

    def unique(self, suffix):
        self.counter += 1
        return f'{self.prefix}-{suffix}-{self.counter}'

    def network(self, name=None):
        name = name or self.unique('net')
        if not name.startswith(self.prefix): raise ValueError('Resource name is not owned')
        self.evidence.docker('network','create',name)
        self.resources.append(('network', name))
        return name

    def volume(self, name=None):
        name = name or self.unique('data')
        if not name.startswith(self.prefix): raise ValueError('Resource name is not owned')
        self.evidence.docker('volume','create',name)
        self.resources.append(('volume', name))
        return name

    def build(self, release):
        directory = ROOT / 'containers' / release.flavor / release.version
        files = {str(p.relative_to(ROOT)): hashlib.sha256(p.read_bytes()).hexdigest()
                 for p in sorted(directory.rglob('*')) if p.is_file()}
        revision = self.evidence.command('git','-C',str(ROOT),'rev-parse','HEAD').stdout.strip()
        self.evidence.artifact(f'build/{release.flavor}-{release.version}-inputs.json',
                               {'revision':revision,'files':files,'manifest':release.manifest})
        self.evidence.docker('build','--platform','linux/amd64','--build-arg','VCS_REF='+revision,
                             '-t',release.image,str(directory),timeout=3600)
        info = self.evidence.docker('image','inspect',release.image).stdout
        self.evidence.artifact(f'build/{release.flavor}-{release.version}-image.json',info)

    def reuse_image(self, release, provenance):
        records = json.loads(Path(provenance).read_text())
        matches = [r for r in records if r['image'] == release.image]
        if len(matches) != 1 or matches[0]['exitCode'] != 0:
            raise AssertionError('Missing successful prebuild: ' + release.image)
        record = matches[0]
        directory = ROOT / 'containers' / release.flavor / release.version
        files = {}
        tracked = self.evidence.command('git','-C',str(ROOT),'ls-tree','-r','--name-only',
                       record['sourceCommit'],'--',str(directory.relative_to(ROOT))).stdout.splitlines()
        actual = [str(p.relative_to(ROOT)) for p in sorted(directory.rglob('*')) if p.is_file()]
        if sorted(tracked) != actual:
            raise AssertionError('Prebuild source context file set differs: '+release.image)
        for path in sorted(directory.rglob('*')):
            if not path.is_file(): continue
            relative = str(path.relative_to(ROOT))
            original = self.evidence.command('git','-C',str(ROOT),'show',record['sourceCommit']+':'+relative).stdout
            # Build context files are textual; compare exact encoded source bytes.
            if original.encode() != path.read_bytes():
                raise AssertionError('Prebuild source context differs: '+relative)
            files[relative] = hashlib.sha256(path.read_bytes()).hexdigest()
        info = json.loads(self.evidence.docker('image','inspect',release.image).stdout)[0]
        if info['Id'] != record['imageID'] or info['Architecture'] != 'amd64':
            raise AssertionError('Prebuilt image identity/platform differs: '+release.image)
        if info['Config'].get('Labels',{}).get('org.opencontainers.image.revision') != record['sourceCommit']:
            raise AssertionError('Prebuilt image source label differs: '+release.image)
        self.evidence.artifact('build/'+release.flavor+'-'+release.version+'-reused.json',
                              {'prebuild':record,'verified_context_sha256':files,'image':info})

    def template_key(self, release):
        return release.flavor+'/'+release.version

    def load_world_template(self, release, volume):
        path = self.world_templates.get(self.template_key(release))
        if path is None:
            return None
        self.evidence.docker('run','--rm','--entrypoint','/bin/sh',
            '-v',str(path)+':/template:ro','-v',volume+':/config',release.image,
            '-c','mkdir -p /config/worlds; cp /template /config/worlds/regression.wld; chmod 600 /config/worlds/regression.wld')
        return hashlib.sha256(path.read_bytes()).hexdigest()

    def save_world_template(self, release, container):
        key = self.template_key(release)
        if key in self.world_templates:
            return
        path = self.evidence.path/'private/world-templates'/release.flavor/(release.version+'.wld')
        path.parent.mkdir(parents=True,exist_ok=True)
        self.evidence.docker('cp',container+':/config/worlds/regression.wld',str(path))
        path.chmod(0o600)
        self.world_templates[key] = path
        self.evidence.artifact('world-templates/'+release.flavor+'-'+release.version+'.json',
            {'source_container':container,'release':release.manifest,'sha256':hashlib.sha256(path.read_bytes()).hexdigest(),
             'scope':'world file only; no configuration or database copied'})

    def start_game(self, release, volume, backend=None, create=True, name=None):
        from .fixtures import configure_game
        configure_game(self,release,volume,backend)
        name = name or self.unique('game')
        if not name.startswith(self.prefix): raise ValueError('Game container name is not owned')
        network = ['--network',backend.network] if backend and backend.network else []
        self.evidence.docker('create','-i','--platform','linux/amd64',
                             '--cap-drop=ALL','--security-opt=no-new-privileges:true','--name',name,*network,
                             '-v',volume+':/config',release.image,'-world','/config/worlds/regression.wld',
                             *(['-autocreate','1','-worldname','regression','-seed','regression'] if create else []))
        self.resources.append(('container',name))
        self.game_volumes[name] = volume
        try:
            self.evidence.docker('start',name)
            self.wait_ready(name)
        except Exception:
            self.evidence.artifact(f'games/{name}-failed.log',self.evidence.docker('logs',name,check=False).stdout)
            raise
        return name

    def wait_ready(self, name, timeout=600):
        deadline = time.monotonic()+timeout
        while time.monotonic()<deadline:
            state = json.loads(self.evidence.docker('inspect','--format','{{json .State}}',name).stdout)
            logs = self.evidence.docker('logs','--since',state['StartedAt'],name).stdout
            if not state['Running']: raise RuntimeError('Game exited before Server started: '+logs[-3000:])
            if 'Server started' in logs: return logs
            time.sleep(2)
        raise TimeoutError('Game did not report Server started')

    def console(self, name, line, private=False):
        self.evidence.docker('exec','-i',name,'bash','-c','cat > /proc/1/fd/3',input=line+'\n',private=private)

    def stop_game(self, name):
        self.evidence.docker('stop','--time','60',name)
        state = json.loads(self.evidence.docker('inspect','--format','{{json .State}}',name).stdout)
        self.evidence.artifact(f'games/{name}.log',self.evidence.docker('logs',name).stdout)
        if state['ExitCode'] != 0: raise RuntimeError(f'{name}: unclean shutdown {state["ExitCode"]}')

    def world_identity(self, volume, image):
        script = ('import base64; from pathlib import Path; '
                  'print(base64.b64encode(Path("/config/worlds/regression.wld").read_bytes()[:65536]).decode())')
        import base64
        result = self.evidence.docker('run','--rm','--entrypoint','python3','-v',volume+':/config:ro',image,'-c',script)
        identity = parse_world_identity(base64.b64decode(result.stdout.strip()))
        self.evidence.artifact(f'worlds/{volume}.json',identity)
        return identity

    def cleanup(self):
        self.cleanup_since(0)

    def cleanup_since(self, index):
        for kind,name in reversed(self.resources[index:]):
            if kind == 'container': self.evidence.docker('rm','-fv',name,check=False)
            else: self.evidence.docker(kind,'rm',name,check=False)
        del self.resources[index:]
