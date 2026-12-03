import sqlite3
import unittest
from unittest.mock import patch

from . import database_migrate as migration
from .migrations import plan, ordered
from .runtime import load_releases


class TransferTests(unittest.TestCase):
    def setUp(self):
        self.source = sqlite3.connect(':memory:')
        self.destination = sqlite3.connect(':memory:')
        self.addCleanup(self.source.close)
        self.addCleanup(self.destination.close)
        for connection in (self.source, self.destination):
            connection.executescript('''
                CREATE TABLE users (id INTEGER PRIMARY KEY, name TEXT UNIQUE, extra BLOB, optional TEXT);
                CREATE TABLE inventory (id INTEGER, slots TEXT, FOREIGN KEY(id) REFERENCES users(id));
                CREATE INDEX inventory_key ON inventory(id);
            ''')
        self.source.execute('INSERT INTO users VALUES (?, ?, ?, ?)',
                            (19, "雪 O'Reilly ; DROP TABLE users", b'\x00\xff', None))
        self.source.execute('INSERT INTO inventory VALUES (?, ?)', (19, 'synthetic SSC fixture'))
        self.source.commit()
        self.artifacts = {}

    def transfer(self, **kwargs):
        return migration.transfer(self.source, 'sqlite', self.destination, 'sqlite',
            artifact=self.artifacts.__setitem__, provenance={'version': 'test'}, **kwargs)

    def test_all_tables_unicode_quotes_null_blob_and_indexes(self):
        self.transfer()
        migration.assert_rows(migration.snapshot(self.source, 'sqlite'),
                              migration.snapshot(self.destination, 'sqlite'))
        self.assertEqual(set(self.artifacts), {'source-backup', 'destination-backup',
                         'migration-manifest', 'destination-verified'})
        self.assertTrue(self.artifacts['source-backup']['inventory']['indexes'])
        self.assertEqual(self.artifacts['source-backup']['users']['rows'][0][2], {'bytes': 'AP8='})

    def test_nonempty_destination_rejected_before_mutation(self):
        self.destination.execute('INSERT INTO users VALUES (1, "existing", NULL, NULL)')
        with self.assertRaisesRegex(ValueError, 'nonempty destination'):
            self.transfer()
        self.assertEqual(self.destination.execute('SELECT name FROM users').fetchall(), [('existing',)])

    def test_owned_defaults_replaced_explicitly(self):
        self.destination.execute('INSERT INTO users VALUES (1, "default", NULL, NULL)')
        self.destination.commit()
        self.transfer(owned_fixture=True)
        self.assertEqual(self.destination.execute('SELECT id FROM users').fetchall(), [(19,)])

    def test_failure_restores_destination_and_preserves_source(self):
        self.destination.execute('INSERT INTO users VALUES (1, "default", NULL, NULL)')
        self.destination.commit()
        original = migration.snapshot(self.destination, 'sqlite')
        expected_source = migration.snapshot(self.source, 'sqlite')
        verify = migration.assert_rows
        calls = []

        def fail_once(expected, actual):
            calls.append(True)
            if len(calls) == 1:
                raise AssertionError('simulated dropped row')
            verify(expected, actual)

        with patch.object(migration, 'assert_rows', side_effect=fail_once):
            with self.assertRaisesRegex(AssertionError, 'dropped row'):
                self.transfer(owned_fixture=True)
        verify(original, migration.snapshot(self.destination, 'sqlite'))
        verify(expected_source, migration.snapshot(self.source, 'sqlite'))
        self.assertEqual(self.artifacts['destination-restored'], {'verified': True})

    def test_missing_table_and_missing_row_fail(self):
        source = migration.snapshot(self.source, 'sqlite')
        self.transfer()
        self.destination.execute('DELETE FROM inventory')
        with self.assertRaisesRegex(AssertionError, 'rows changed: inventory'):
            migration.assert_rows(source, migration.snapshot(self.destination, 'sqlite'))
        self.destination.execute('DROP TABLE inventory')
        with self.assertRaisesRegex(AssertionError, 'table set'):
            migration.assert_rows(source, migration.snapshot(self.destination, 'sqlite'))

    def test_schema_mismatch_rejected(self):
        self.destination.execute('ALTER TABLE users ADD COLUMN unexpected TEXT')
        with self.assertRaisesRegex(ValueError, 'columns do not match'):
            self.transfer()

    def test_missing_index_rejected(self):
        self.destination.execute('DROP INDEX inventory_key')
        with self.assertRaisesRegex(ValueError, 'indexes do not match'):
            self.transfer()

    def test_restore_after_application_schema_changes(self):
        backup = migration.snapshot(self.source, 'sqlite')
        self.source.execute('ALTER TABLE users ADD COLUMN unexpected TEXT')
        migration.restore_owned_database(self.source, 'sqlite', backup)
        restored = migration.snapshot(self.source, 'sqlite')
        migration.assert_rows(backup, restored)
        self.assertEqual(backup['inventory']['indexes'], restored['inventory']['indexes'])

    def test_canonical_numbers_and_null_not_empty(self):
        self.assertEqual(migration.digest([(1,)]), migration.digest([(1.0,)]))
        self.assertNotEqual(migration.digest([(None,)]), migration.digest([('',)]))


class CoverageTests(unittest.TestCase):
    def test_full_manifest_edges_and_every_backend_move_are_enumerated(self):
        releases = load_releases()
        cases = plan(releases)
        upgrades = [case for case in cases if case['kind'] == 'upgrade']
        moves = [case for case in cases if case['kind'] == 'backend-move']
        self.assertEqual(len(upgrades), 8 + 11 * 5)
        self.assertEqual(len(moves), 12 * 2)
        self.assertEqual({case['destination'] for case in moves}, {'mysql', 'operator'})
        chain = ordered(releases, 'tshock')
        expected = [(r.version, r.manifest['terrariaVersion']) for r in chain]
        self.assertEqual(expected[0], ('5.0.0', '1.4.4.7'))
        self.assertEqual(expected[-1], ('6.2.1', '1.4.5.8'))
        self.assertEqual(len({(c['backend'], c['source'], c['destination']) for c in upgrades}), len(upgrades))

    def test_selected_shard_plan_is_explicit(self):
        cases = plan(load_releases(), ('sqlite',))
        self.assertTrue(cases)
        self.assertTrue(all(c['kind'] == 'upgrade' and c['backend'] == 'sqlite' for c in cases))


if __name__ == '__main__':
    unittest.main()
