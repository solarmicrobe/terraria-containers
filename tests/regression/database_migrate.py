"""Offline, all-table transfers for disposable regression databases only.

The application must create the destination schema and all writers must be stopped.
No DDL is translated and no production migration/rollback is claimed here.
"""
import base64
import datetime
import decimal
import hashlib
import json


def quote(name):
    return '`' + name.replace('`', '``') + '`'


def packed(value):
    if isinstance(value, bytes):
        return {'bytes': base64.b64encode(value).decode('ascii')}
    if isinstance(value, (datetime.date, datetime.datetime, datetime.time)):
        return {'date': value.isoformat()}
    if isinstance(value, decimal.Decimal):
        return {'decimal': str(value)}
    return value


def canonical(value):
    # DB drivers disagree about numeric representation, but not logical value.
    if isinstance(value, (int, float, decimal.Decimal)):
        number = decimal.Decimal(str(value))
        with decimal.localcontext() as context:
            context.prec = max(28, len(number.as_tuple().digits))
            return {'number': str(number.normalize())}
    return packed(value)


def digest(rows):
    encoded = [json.dumps([canonical(v) for v in row], ensure_ascii=False,
                          sort_keys=True, separators=(',', ':')) for row in rows]
    return hashlib.sha256('\n'.join(sorted(encoded)).encode()).hexdigest()


def query(connection, sql, parameters=None):
    cursor = connection.cursor()
    try:
        cursor.execute(sql, parameters or ())
        return cursor.fetchall()
    finally:
        cursor.close()


def snapshot(connection, dialect):
    """Capture every user table, columns, indexes, and every row; fail on SQL errors."""
    if dialect == 'sqlite':
        names = [r[0] for r in query(connection,
            "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY name")]
    else:
        names = [r[0] for r in query(connection, 'SHOW TABLES')]
    tables = {}
    for name in sorted(names):
        if dialect == 'sqlite':
            create_sql = query(connection, 'SELECT sql FROM sqlite_master WHERE type=\'table\' AND name=?', (name,))[0][0]
            schema = query(connection, 'PRAGMA table_info(' + quote(name) + ')')
            columns = [r[1] for r in schema]
            indexes = []
            for index in query(connection, 'PRAGMA index_list(' + quote(name) + ')'):
                indexes.append({'definition': list(index), 'columns': query(connection,
                    'PRAGMA index_info(' + quote(index[1]) + ')'), 'create_sql': query(connection,
                    'SELECT sql FROM sqlite_master WHERE type=\'index\' AND name=?', (index[1],))[0][0]})
        else:
            create_sql = query(connection, 'SHOW CREATE TABLE ' + quote(name))[0][1]
            schema = query(connection, 'SHOW FULL COLUMNS FROM ' + quote(name))
            columns = [r[0] for r in schema]
            # Vitess must support this gate; never silently discard missing metadata.
            indexes = query(connection, 'SHOW INDEX FROM ' + quote(name))
        rows = query(connection, 'SELECT ' + ','.join(map(quote, columns)) + ' FROM ' + quote(name))
        tables[name] = {'columns': columns, 'schema': schema, 'indexes': indexes, 'create_sql': create_sql,
                        'rows': rows, 'row_count': len(rows), 'checksum': digest(rows)}
    return tables


def manifest(tables):
    return {name: {key: value for key, value in table.items() if key != 'rows'}
            for name, table in tables.items()}


def serializable(value):
    return json.loads(json.dumps(value, default=packed, ensure_ascii=False))


def assert_rows(expected, actual):
    if set(expected) != set(actual):
        raise AssertionError('database table set changed')
    for name, source in expected.items():
        destination = actual[name]
        if source['columns'] != destination['columns']:
            raise AssertionError('database columns changed: ' + name)
        if (source['row_count'], source['checksum']) != (destination['row_count'], destination['checksum']):
            raise AssertionError('database rows changed: ' + name)


def index_keys(table, dialect):
    """Compare key semantics across engines without relying on generated index names."""
    keys = set()
    if dialect == 'sqlite':
        primary = tuple(row[1] for row in sorted(table['schema'], key=lambda r: r[5]) if row[5])
        if primary:
            keys.add(('primary', primary))
        for index in table['indexes']:
            columns = tuple(r[2] for r in sorted(index['columns']))
            origin = index['definition'][3]
            if origin == 'pk':
                continue
            keys.add(('unique' if index['definition'][2] else 'index', columns))
    else:
        groups = {}
        for row in table['indexes']:
            groups.setdefault(row[2], []).append(row)
        for name, rows in groups.items():
            kind = 'primary' if name == 'PRIMARY' else ('index' if rows[0][1] else 'unique')
            keys.add((kind, tuple(r[4] for r in sorted(rows, key=lambda r: r[3]))))
    return keys


def _replace(connection, dialect, tables):
    placeholder = '?' if dialect == 'sqlite' else '%s'
    cursor = connection.cursor()
    try:
        # TShock tables have no foreign keys. If that changes, fail rather than disable constraints.
        for name in tables:
            cursor.execute('DELETE FROM ' + quote(name))
        for name, table in tables.items():
            sql = ('INSERT INTO ' + quote(name) + ' (' + ','.join(map(quote, table['columns']))
                   + ') VALUES (' + ','.join([placeholder] * len(table['columns'])) + ')')
            for row in table['rows']:
                cursor.execute(sql, tuple(row))
        connection.commit()
    except Exception:
        connection.rollback()
        raise
    finally:
        cursor.close()


def restore_owned_database(connection, dialect, backup):
    """Recreate only a disposable test database after a failed application schema upgrade."""
    current = snapshot(connection, dialect)
    cursor = connection.cursor()
    try:
        for name in current:
            cursor.execute('DROP TABLE ' + quote(name))
        for table in backup.values():
            cursor.execute(table['create_sql'])
            if dialect == 'sqlite':
                for index in table['indexes']:
                    if index['create_sql']:
                        cursor.execute(index['create_sql'])
        connection.commit()
    finally:
        cursor.close()
    _replace(connection, dialect, backup)
    assert_rows(backup, snapshot(connection, dialect))


def transfer(source, source_dialect, destination, destination_dialect, *,
             artifact, provenance, owned_fixture=False):
    """Back up both sides before copying, verify all rows, restore destination on failure.

    owned_fixture permits replacing app-created default rows in a fresh test database.
    It is intentionally explicit; the default refuses every nonempty destination.
    """
    before = snapshot(source, source_dialect)
    original = snapshot(destination, destination_dialect)
    if not before:
        raise ValueError('source schema is empty')
    if set(before) != set(original):
        raise ValueError('application-created destination table set does not match source')
    for name in before:
        if before[name]['columns'] != original[name]['columns']:
            raise ValueError('application-created destination columns do not match: ' + name)
        missing = index_keys(before[name], source_dialect) - index_keys(original[name], destination_dialect)
        if missing:
            raise ValueError('application-created destination indexes do not match: ' + name)
    if not owned_fixture and any(t['rows'] for t in original.values()):
        raise ValueError('refusing nonempty destination without explicit owned fixture')
    artifact('source-backup', serializable(before))
    artifact('destination-backup', serializable(original))
    artifact('migration-manifest', serializable({'provenance': provenance,
        'source_kind': source_dialect, 'destination_kind': destination_dialect,
        'source': manifest(before), 'destination_before': manifest(original)}))
    try:
        _replace(destination, destination_dialect, before)
        after = snapshot(destination, destination_dialect)
        assert_rows(before, after)
        artifact('destination-verified', serializable(manifest(after)))
        return after
    except Exception:
        _replace(destination, destination_dialect, original)
        assert_rows(original, snapshot(destination, destination_dialect))
        artifact('destination-restored', {'verified': True})
        raise
