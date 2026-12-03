"""Runner contracts independent of Docker: saved-world identity and failure evidence."""
import json
from pathlib import Path
import sqlite3
import struct
import subprocess
import tempfile
import unittest
from unittest.mock import Mock, patch

from .runtime import Evidence,Harness,load_releases,parse_world_identity
from .fixtures import seed_database,snapshot_connection,assert_snapshot


def world_header(name='regression', world_id=1729, guid=b'x'*16, revision=1):
    # Terraria v279 section table -> header: name, seed, generator, UUID, world ID.
    data = bytearray(struct.pack('<i',279)+b'relogic'+bytes([2])+struct.pack('<iQ',revision,0))
    data.extend(struct.pack('<hii',2,40,200))
    data.extend(b'\0'*(40-len(data)))
    data.extend(bytes([len(name)])+name.encode()+b'\x04seed'+struct.pack('<Q',123)+guid+struct.pack('<i',world_id))
    return bytes(data)


class RuntimeTests(unittest.TestCase):
    def test_coverage_requires_every_expected_case_and_marks_shards_partial(self):
        from .run import parser, expected_cases, verify_coverage
        args = parser().parse_args(['all','--evidence','unused'])
        expected = expected_cases(args,load_releases())
        self.assertEqual(182,len(expected))
        with tempfile.TemporaryDirectory() as directory:
            evidence = Evidence(directory)
            for name in expected: evidence.record(name,'passed')
            verify_coverage(evidence,expected,args)
            self.assertEqual('complete',json.loads((Path(directory)/'coverage.json').read_text())['scope'])
            evidence.results.pop()
            with self.assertRaisesRegex(AssertionError,'Incomplete'): verify_coverage(evidence,expected,args)
            args.versions = ['6.0.0']
            verify_coverage(evidence,set(),args)
            self.assertEqual('partial',json.loads((Path(directory)/'coverage.json').read_text())['scope'])

    def test_console_attaches_stdin_for_command_delivery(self):
        with tempfile.TemporaryDirectory() as directory:
            e = Evidence(directory); e.docker = Mock()
            Harness(e).console('game','group add regression_group tshock.world.info')
            self.assertEqual(('exec','-i','game','bash','-c','cat > /proc/1/fd/3'),e.docker.call_args.args)
            self.assertEqual('group add regression_group tshock.world.info\n',e.docker.call_args.kwargs['input'])

    def test_vitess_listener_block_avoids_default_ephemeral_range_in_both_runners(self):
        import importlib.util
        from .fixtures import VITESS_BASE_PORT, VITESS_MYSQL_PORT
        from .runtime import ROOT
        self.assertGreaterEqual(VITESS_BASE_PORT,1024)
        self.assertEqual(VITESS_BASE_PORT+3,VITESS_MYSQL_PORT)
        self.assertLess(VITESS_MYSQL_PORT,32768)
        spec = importlib.util.spec_from_file_location('legacy_database',ROOT/'tests/integration/database.py')
        legacy = importlib.util.module_from_spec(spec); spec.loader.exec_module(legacy)
        self.assertEqual((VITESS_BASE_PORT,VITESS_MYSQL_PORT),
                         (legacy.VITESS_BASE_PORT,legacy.VITESS_MYSQL_PORT))

    def test_manifest_numeric_sort_and_counts(self):
        releases = load_releases()
        self.assertEqual((9,12),(sum(r.flavor=='vanilla' for r in releases),sum(r.flavor=='tshock' for r in releases)))
        versions = [r.version for r in releases if r.flavor=='tshock']
        self.assertLess(versions.index('5.2.4'),versions.index('6.0.0'))
        self.assertTrue(all('-r' in r.image for r in releases))

    def test_world_save_revision_changes_bytes_but_preserves_identity(self):
        first = world_header(revision=1); second = world_header(revision=22)
        self.assertNotEqual(first,second)
        self.assertEqual(parse_world_identity(first),parse_world_identity(second))
        self.assertNotEqual(parse_world_identity(first),parse_world_identity(world_header(world_id=1730)))
        with self.assertRaises(ValueError): parse_world_identity(b'\0'*64)

    def test_command_failures_retain_redacted_evidence(self):
        with tempfile.TemporaryDirectory() as directory:
            e = Evidence(directory); e.secrets.append('secret-password')
            with patch('subprocess.run',return_value=subprocess.CompletedProcess([],9,'secret-password failed')):
                with self.assertRaises(RuntimeError): e.command('tool','secret-password')
            contents = '\n'.join(p.read_text() for p in Path(directory).rglob('*') if p.is_file())
            self.assertNotIn('secret-password',contents)
            self.assertIn('REDACTED',contents)
            self.assertIn('"returncode": 9',contents)

    def test_listener_without_server_started_never_counts_as_ready(self):
        with tempfile.TemporaryDirectory() as directory:
            e = Evidence(directory)
            def docker(*args,**kwargs):
                return subprocess.CompletedProcess(args,0,json.dumps({'Running':False,'StartedAt':'now'}) if args[0]=='inspect' else 'Listening on port 7777')
            e.docker = docker
            with self.assertRaisesRegex(RuntimeError,'before Server started'): Harness(e).wait_ready('game')

    def test_upgrade_container_has_no_autocreate_escape_hatch(self):
        with tempfile.TemporaryDirectory() as directory:
            e = Evidence(directory); e.docker = Mock(return_value=subprocess.CompletedProcess([],0,''))
            h = Harness(e); h.wait_ready = Mock()
            with patch('regression.fixtures.configure_game'):
                h.start_game(load_releases()[0],'owned-volume',create=False)
            args = e.docker.call_args_list[0].args
            self.assertEqual('create',args[0])
            self.assertEqual('start',e.docker.call_args_list[1].args[0])
            self.assertNotIn('-autocreate',args)
            self.assertIn('--cap-drop=ALL',args)
            self.assertIn('--security-opt=no-new-privileges:true',args)
            self.assertIn('/config/worlds/regression.wld',args)

    def test_failed_game_start_cleans_created_container_before_volume(self):
        with tempfile.TemporaryDirectory() as directory:
            e = Evidence(directory)
            def docker(*args,**kwargs):
                if args[0]=='start': raise RuntimeError('OCI cgroup start failed')
                return subprocess.CompletedProcess(args,0,'created-id')
            e.docker = Mock(side_effect=docker); h = Harness(e); volume = h.volume()
            with patch('regression.fixtures.configure_game'):
                with self.assertRaisesRegex(RuntimeError,'OCI cgroup'): h.start_game(load_releases()[0],volume)
            name = h.resources[-1][1]
            h.cleanup()
            self.assertEqual(('rm','-fv',name),e.docker.call_args_list[-2].args)
            self.assertEqual(('volume','rm',volume),e.docker.call_args_list[-1].args)

    def test_failed_database_start_cleans_created_container_before_network(self):
        from .fixtures import database
        with tempfile.TemporaryDirectory() as directory:
            e = Evidence(directory)
            def docker(*args,**kwargs):
                if args[0]=='start': raise RuntimeError('OCI cgroup start failed')
                return subprocess.CompletedProcess(args,0,'created-id')
            e.docker = Mock(side_effect=docker); h = Harness(e)
            with self.assertRaisesRegex(RuntimeError,'OCI cgroup'): database(h,'vitess')
            network = h.resources[0][1]; name = h.resources[1][1]
            h.cleanup()
            self.assertEqual(('rm','-fv',name),e.docker.call_args_list[-2].args)
            self.assertEqual(('network','rm',network),e.docker.call_args_list[-1].args)

    def test_failed_create_does_not_remove_preexisting_container_name(self):
        with tempfile.TemporaryDirectory() as directory:
            e = Evidence(directory); e.docker = Mock(side_effect=RuntimeError('name already exists'))
            h = Harness(e); name = h.prefix+'-existing'
            with patch('regression.fixtures.configure_game'):
                with self.assertRaisesRegex(RuntimeError,'name already exists'):
                    h.start_game(load_releases()[0],'unused-volume',name=name)
            h.cleanup()
            self.assertEqual([],h.resources)
            self.assertEqual(1,e.docker.call_count)
            self.assertEqual('create',e.docker.call_args.args[0])

    def test_ssc_snapshot_detects_inventory_and_permission_changes(self):
        db = sqlite3.connect(':memory:')
        db.executescript('''CREATE TABLE Users(ID INTEGER,Username TEXT,Usergroup TEXT);
        CREATE TABLE GroupList(GroupName TEXT,Commands TEXT,Parent TEXT);
        CREATE TABLE tsCharacter(Account INTEGER,Health INTEGER,MaxHealth INTEGER,Mana INTEGER,MaxMana INTEGER,Inventory TEXT);
        INSERT INTO Users VALUES(42,'regression_user','regression_group');
        INSERT INTO GroupList VALUES('regression_group','tshock.world.info','default');''')
        seed_database(db)
        before = snapshot_connection(db)
        self.assertEqual([160,200,40,60],before['characters'][0][1:5])
        self.assertIn('3507,1,0',before['characters'][0][-1])
        db.execute("UPDATE GroupList SET Commands='*'")
        with self.assertRaises(AssertionError): assert_snapshot(before,snapshot_connection(db))
        db.close()

    def test_cleanup_removes_only_created_resources_in_reverse_order(self):
        with tempfile.TemporaryDirectory() as directory:
            e = Evidence(directory); e.docker = Mock()
            h = Harness(e); network = h.network(); volume = h.volume()
            h.cleanup()
            self.assertEqual(('volume','rm',volume),e.docker.call_args_list[-2].args)
            self.assertEqual(('network','rm',network),e.docker.call_args_list[-1].args)
            self.assertEqual([],h.resources)


if __name__ == '__main__': unittest.main()
