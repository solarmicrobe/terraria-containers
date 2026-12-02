"""Compatibility manifest validation and deterministic build-context rendering."""
import json
from pathlib import Path
import re
import subprocess
import shlex
ROOT = Path(__file__).resolve().parent.parent

def version_key(version):
    if not re.fullmatch(r'\d+(?:\.\d+)+', version):
        raise ValueError(f'Expected numeric release version, got {version!r}')
    return tuple(int(n) for n in version.split('.'))

def load_manifest(path=None):
    data = json.loads((Path(path) if path else ROOT / 'versions.json').read_text())
    if data.get('schemaVersion') != 1 or not data.get('releases'):
        raise ValueError('Expected schemaVersion 1 and nonempty releases')
    seen = set()
    for r in data['releases']:
        flavor = r['flavor']
        if flavor not in ('vanilla', 'tshock'):
            raise ValueError(f'Unknown flavor {flavor}')
        version_key(r['version'])
        if version_key(r['terrariaVersion']) < (1, 4, 4, 7):
            raise ValueError('Supported versions start at Terraria 1.4.4.7')
        if flavor == 'tshock' and version_key(r['version']) < (5, 0, 0):
            raise ValueError('Supported TShock versions start at 5.0.0')
        if flavor == 'vanilla' and r['version'] != r['terrariaVersion']:
            raise ValueError('Vanilla and Terraria versions must match')
        if not re.fullmatch('[a-f0-9]{64}', r.get('sha256') or ''):
            raise ValueError(f'Missing/invalid SHA256 for {flavor} {r["version"]}')
        if bundle := r.get('nativeLibraries'):
            if flavor != 'vanilla' or not bundle['url'].startswith('https://') or not re.fullmatch('[a-f0-9]{64}', bundle['sha256']):
                raise ValueError('Native library bundles require vanilla, HTTPS, and a SHA256')
            if not bundle['files'] or any(not re.fullmatch(r'[0-9]+/Linux/lib64/lib(?:ssl|crypto)\.so\.1\.1', name) for name in bundle['files']):
                raise ValueError('Only explicit upstream OpenSSL compatibility libraries may be extracted')
        if not r['url'].startswith('https://') or r['architecture'] != 'amd64':
            raise ValueError('Require HTTPS artifacts and upstream-verified amd64 packaging')
        if type(r['imageRevision']) is not int or r['imageRevision'] < 1:
            raise ValueError('imageRevision must be a positive integer')
        if r['configProfile'] != f'{flavor}-{r["version"]}':
            raise ValueError('Configuration profile must identify the exact flavor version')
        expected = 'native' if flavor == 'vanilla' else {'5': '6.0', '6': '9.0'}.get(r['version'].split('.')[0])
        if r['runtime'] != expected:
            raise ValueError('Unknown/mismatched runtime; review before adding a release')
        identity = (flavor, r['version'])
        if identity in seen:
            raise ValueError(f'Duplicate release {identity}')
        seen.add(identity)
    return data

def image_tag(r):
    return f'{r["flavor"]}-{r["version"]}-r{r["imageRevision"]}'

def assert_unpublished(image):
    result = subprocess.run(['docker', 'manifest', 'inspect', image], text=True,
                            stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    if result.returncode == 0:
        raise ValueError(f'Image revision already exists: {image}')
    if not re.search(r'manifest unknown|no such manifest|not found', result.stdout, re.I):
        raise ValueError(f'Cannot verify image revision is absent: {result.stdout}')

def matrix(data):
    return {'include': [dict(flavor=r['flavor'], version=r['version'], terrariaVersion=r['terrariaVersion'],
        imageRevision=r['imageRevision'], tag=image_tag(r), context=f'containers/{r["flavor"]}/{r["version"]}',
        platform='linux/amd64') for r in data['releases']]}

def generated_files(data):
    files = {}
    for r in data['releases']:
        flavor = r['flavor']
        destination = ROOT / 'containers' / flavor / r['version']
        native_libraries = ''
        if bundle := r.get('nativeLibraries'):
            # Extract only the missing libraries, never another version's server.
            native_libraries = ("RUN mkdir /tmp/native-libraries && cd /tmp/native-libraries \\\n"
                f"    && curl -fLsS --retry 3 {shlex.quote(bundle['url'])} -o libraries.zip \\\n"
                f"    && echo '{bundle['sha256']}  libraries.zip' | sha256sum -c - \\\n"
                f"    && unzip -j libraries.zip {' '.join(shlex.quote(name) for name in bundle['files'])} -d /vanilla/lib64 \\\n"
                "    && rm -rf /tmp/native-libraries\n")
        replacements = {'VERSION': r['version'], 'TERRARIA_VERSION': r['terrariaVersion'],
            'DOWNLOAD_URL': r['url'], 'SHA256': r['sha256'], 'IMAGE_REVISION': str(r['imageRevision']),
            'NATIVE_LIBRARIES': native_libraries,
            'RUNTIME_IMAGE': {'6.0':'6.0-jammy','9.0':'9.0-bookworm-slim'}.get(r['runtime'],'')}
        dockerfile = (ROOT / 'template' / flavor / 'Dockerfile.template').read_text()
        for key,value in replacements.items():
            dockerfile = dockerfile.replace(f'%%{key}%%',value)
        if '%%' in dockerfile: raise ValueError('Unexpanded Dockerfile placeholder')
        files[destination / 'Dockerfile'] = dockerfile
        files[destination / f'run-{flavor}.sh'] = (ROOT / 'template' / flavor / f'run-{flavor}.sh').read_text()
        files[destination / 'supervise.sh'] = (ROOT / 'template' / 'supervise.sh').read_text()
    for flavor in ('vanilla','tshock'):
        latest = max((r for r in data['releases'] if r['flavor']==flavor),key=lambda r:version_key(r['version']))
        files[ROOT/'containers'/flavor/'latest'] = latest['version']+'\n'
    files[ROOT/'template'/'vanilla-versions'] = ''.join(f'{r["version"]} {r["url"]}\n' for r in data['releases'] if r['flavor']=='vanilla')
    return files
