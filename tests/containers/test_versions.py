import copy
import importlib.machinery
import importlib.util
import json
import os
from pathlib import Path
import signal
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

ROOT=Path(__file__).resolve().parents[2]
sys.path.insert(0,str(ROOT/'bin'))
from versions import assert_unpublished, generated_files, load_manifest, matrix, version_key
loader=importlib.machinery.SourceFileLoader('discover_releases',str(ROOT/'bin/discover-releases'))
spec=importlib.util.spec_from_loader(loader.name,loader)
discovery=importlib.util.module_from_spec(spec)
loader.exec_module(discovery)
smoke_spec=importlib.util.spec_from_file_location('smoke',ROOT/'tests/containers/smoke.py')
smoke=importlib.util.module_from_spec(smoke_spec)
smoke_spec.loader.exec_module(smoke)

class ManifestTests(unittest.TestCase):
    def test_publication_requires_verified_missing_revision(self):
        for code, output, allowed in [(0, '{}', False), (1, 'manifest unknown', True),
                                      (1, 'unauthorized: denied', False), (1, 'network timeout', False)]:
            with self.subTest(output=output), patch('versions.subprocess.run', return_value=subprocess.CompletedProcess([], code, output)):
                if allowed:
                    assert_unpublished('registry/image:revision')
                else:
                    with self.assertRaises(ValueError):assert_unpublished('registry/image:revision')
    def test_matrix_contains_baseline_and_runtime_branches(self):
        data=load_manifest()
        entries={(r['flavor'],r['version']):r for r in data['releases']}
        self.assertEqual(entries['tshock','5.0.0']['terrariaVersion'],'1.4.4.7')
        self.assertEqual(entries['tshock','5.0.0']['runtime'],'6.0')
        self.assertEqual(entries['tshock','6.2.1']['runtime'],'9.0')
        self.assertEqual(len(matrix(data)['include']),len(entries))
    def test_numeric_sort_not_lexical(self):
        self.assertGreater(version_key('1.4.5.10'),version_key('1.4.5.9'))
        with self.assertRaises(ValueError):version_key('5.0.0-pre1')
    def test_bad_checksum_and_duplicate_fail_closed(self):
        for mutation in ('checksum','duplicate'):
            data=copy.deepcopy(load_manifest())
            if mutation=='checksum':data['releases'][0]['sha256']=None
            else:data['releases'].append(data['releases'][0])
            with tempfile.TemporaryDirectory() as directory:
                path=Path(directory)/'versions.json';path.write_text(json.dumps(data))
                with self.assertRaises(ValueError):load_manifest(path)
    def test_native_library_bundle_rejects_unpinned_or_unsafe_files(self):
        for mutation in ('checksum','path','flavor'):
            data=copy.deepcopy(load_manifest())
            release=next(r for r in data['releases'] if r.get('nativeLibraries'))
            if mutation=='checksum':release['nativeLibraries']['sha256']='unverified'
            elif mutation=='path':release['nativeLibraries']['files']=['../../etc/passwd']
            else:release['flavor']='tshock'
            with tempfile.TemporaryDirectory() as directory:
                path=Path(directory)/'versions.json';path.write_text(json.dumps(data))
                with self.assertRaises(ValueError):load_manifest(path)
    def test_generated_files_are_current_and_hash_verified(self):
        for path,text in generated_files(load_manifest()).items():
            self.assertEqual(path.read_text(),text,str(path))
            if path.name=='Dockerfile':self.assertIn('sha256sum -c -',text)
    def test_discovery_excludes_preexisting_and_prerelease(self):
        release={'tag_name':'v7.0.0','name':'Future release','html_url':'https://example.com/release',
            'assets':[{'name':'TShock-linux-x64.zip','browser_download_url':'https://example.com/archive'}]}
        self.assertEqual(len(discovery.discover([release],load_manifest())),1)
        release['prerelease']=True
        self.assertEqual(discovery.discover([release],load_manifest()),[])

class LauncherTests(unittest.TestCase):
    def test_vanilla_world_directory_is_in_private_runtime_config(self):
        # Terraria 1.4.4 reads worldpath from its config, not a CLI flag.
        for existing in (False, True):
            with self.subTest(existing=existing), tempfile.TemporaryDirectory() as directory:
                root=Path(directory)
                config=root/'persistent data';config.mkdir()
                original='motd=Keep this\nworldpath=/ephemeral\n'
                (root/'serverconfig-default.txt').write_text(original)
                if existing:(config/'serverconfig.txt').write_text(original)
                (root/'supervise.sh').write_text('#!/bin/bash\nexec "$@"\n')
                (root/'supervise.sh').chmod(0o755)
                fake=root/'TerrariaServer.bin.x86_64'
                fake.write_text('#!'+sys.executable+'\nimport json,sys\nfrom pathlib import Path\np=Path(sys.argv[sys.argv.index("-config")+1])\nprint(json.dumps({"config":p.read_text(),"mode":p.stat().st_mode & 0o777,"args":sys.argv[1:]}))\n')
                fake.chmod(0o755)
                result=subprocess.run(['bash',str(ROOT/'template/vanilla/run-vanilla.sh'),'-world','a world.wld'],
                    cwd=root,env={**os.environ,'CONFIG_DIR':str(config),'TMPDIR':str(root)},capture_output=True,text=True,check=True)
                captured=json.loads(result.stdout)
                self.assertEqual(captured['config'].splitlines()[-1],'worldpath='+str(config/'worlds'))
                self.assertIn('motd=Keep this',captured['config'])
                self.assertEqual(captured['mode'],0o600)
                self.assertEqual(captured['args'][-2:],['-world','a world.wld'])
                self.assertEqual((config/'serverconfig.txt').read_text(),original)
    def test_smoke_does_not_accept_listening_before_startup_crash(self):
        starting=json.dumps([{'State':{'Running':True,'StartedAt':'start'}}])
        crashed=json.dumps([{'State':{'Running':False,'StartedAt':'start'}}])
        with patch.object(smoke,'docker',side_effect=[starting,'Listening on port 7777',crashed,'GNS_Wrapper crash']), patch.object(smoke.time,'sleep'):
            with self.assertRaisesRegex(RuntimeError,'Server exited before readiness'):
                smoke.wait_ready('test',5)
    def test_graceful_exit_and_quoted_arguments(self):
        with tempfile.TemporaryDirectory() as directory:
            result=Path(directory)/'result.json'
            fake=Path(directory)/'server.py'
            fake.write_text('import json,sys\nfrom pathlib import Path\nfor line in sys.stdin:\n if line.strip()=="exit":\n  Path(sys.argv[1]).write_text(json.dumps(sys.argv[2:]));break\n')
            process=subprocess.Popen(['bash',str(ROOT/'template/supervise.sh'),sys.executable,str(fake),str(result),'world with spaces','literal;value'],stdin=subprocess.PIPE)
            try:
                time.sleep(.2)
                process.send_signal(signal.SIGTERM)
                self.assertEqual(process.wait(timeout=5),0)
                self.assertEqual(json.loads(result.read_text()),['world with spaces','literal;value'])
            finally:
                if process.poll() is None:process.kill();process.wait()
                process.stdin.close()
    def test_server_exit_status_is_preserved(self):
        result=subprocess.run(['bash',str(ROOT/'template/supervise.sh'),'bash','-c','exit 7'],stdin=subprocess.DEVNULL)
        self.assertEqual(result.returncode,7)

if __name__=='__main__':unittest.main()
