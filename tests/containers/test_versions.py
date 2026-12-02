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
