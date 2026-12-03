"""SQL fixtures: application account/group writes plus explicitly synthetic SSC rows."""
from dataclasses import dataclass, asdict
from pathlib import Path
import base64
import contextlib
import json
import secrets
import sqlite3
import time

from .runtime import ROOT

# Keep listeners outside Linux's default 32768-60999 ephemeral client range.
VITESS_BASE_PORT = 15300
VITESS_MYSQL_PORT = VITESS_BASE_PORT + 3


@dataclass
class Backend:
    kind: str
    name: str = ''
    game_host: str = ''
    game_port: int = 3306
    sql_host: str = '127.0.0.1'
    sql_port: int = 3306
    database: str = 'tshock'
    username: str = 'tshock'
    password: str = ''
    network: str = ''
    container: str = ''

    def save(self, path):
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(asdict(self),indent=2))
        path.chmod(0o600)
        return path


def connect(backend):
    import pymysql
    return pymysql.connect(host=backend.sql_host,port=backend.sql_port,user=backend.username,
                           password=backend.password,database=backend.database,charset='utf8mb4',
                           connect_timeout=5,autocommit=False)


def database(harness, kind):
    if kind == 'sqlite': return Backend('sqlite')
    images = json.loads((Path(__file__).with_name('fixtures.lock.json')).read_text())
    if kind not in images: raise ValueError('Not an isolated fixture backend: '+kind)
    e = harness.evidence
    name = harness.unique(kind)
    network = harness.network()
    password = secrets.token_hex(24) if kind != 'vitess' else ''
    root_password = secrets.token_hex(24)
    e.secrets.extend([password,root_password])
    port = VITESS_MYSQL_PORT if kind == 'vitess' else 3306
    if kind == 'vitess':
        env = {'PORT':str(VITESS_BASE_PORT),'KEYSPACES':'tshock','NUM_SHARDS':'1',
               'MYSQL_BIND_HOST':'0.0.0.0','VTCOMBO_BIND_HOST':'0.0.0.0'}
    else:
        prefix = 'MARIADB' if kind == 'mariadb' else 'MYSQL'
        env = {prefix+'_ROOT_PASSWORD':root_password,prefix+'_DATABASE':'tshock',
               prefix+'_USER':'tshock',prefix+'_PASSWORD':password}
    env_file = e.path / (name+'.env')
    env_file.write_text(''.join(f'{k}={v}\n' for k,v in env.items()))
    env_file.chmod(0o600)
    mounts = []
    options = []
    if kind == 'mysql':
        # MySQL 8.4 disables native auth by default; old TShock connectors and a
        # dependency-free PyMySQL test client use it only inside this owned fixture.
        init = e.path / (name+'-init.sql')
        init.write_text("ALTER USER 'tshock'@'%' IDENTIFIED WITH mysql_native_password BY '"+password+"';\n")
        # The entrypoint reads as mysql, not host uid; the enclosing evidence
        # directory remains 0700 and the bind mount itself is read-only.
        init.chmod(0o444)
        mounts = ['-v',str(init)+':/docker-entrypoint-initdb.d/fixture.sql:ro']
        options = ['--mysql-native-password=ON']
    e.docker('create','--platform','linux/amd64','--name',name,'--network',network,
             '-p',f'127.0.0.1::{port}','--env-file',str(env_file),*mounts,images[kind],*options)
    harness.resources.append(('container',name))
    e.docker('start',name)
    binding = json.loads(e.docker('inspect','--format','{{json .NetworkSettings.Ports}}',name).stdout)
    host_port = int(binding[f'{port}/tcp'][0]['HostPort'])
    backend = Backend(kind,name,name,port,'127.0.0.1',host_port,'tshock',
                      'root' if kind == 'vitess' else 'tshock',password,network,name)
    backend.save(e.path / 'private' / (name+'.json'))
    deadline = time.monotonic()+300
    while True:
        try:
            with connect(backend) as db:
                with db.cursor() as cursor: cursor.execute('SELECT 1')
            break
        except Exception as error:
            state = json.loads(e.docker('inspect','--format','{{json .State}}',name).stdout)
            if not state['Running']:
                e.artifact(f'databases/{name}.log',e.docker('logs',name,check=False).stdout)
                raise RuntimeError(kind+' fixture exited before readiness') from error
            if time.monotonic()>deadline:
                e.artifact(f'databases/{name}.log',e.docker('logs',name,check=False).stdout)
                raise TimeoutError(kind+' fixture failed readiness') from None
            time.sleep(2)
    info = e.docker('image','inspect',images[kind]).stdout
    e.artifact(f'databases/{name}-image.json',info)
    return backend


def configure_game(harness, release, volume, backend=None):
    if release.flavor != 'tshock': return
    backend = backend or Backend('sqlite')
    harness.evidence.secrets.append(backend.password)
    settings = {'flavor':'tshock','server':{'port':7777,'maxPlayers':8},
                'config':{'existingSecret':'','tshock':{},'ssc':{'Enabled':True}},
                'database':{'mode':'sqlite' if backend.kind=='sqlite' else 'external',
                            'external':{'host':backend.game_host,'port':backend.game_port,
                                        'name':backend.database,'username':backend.username}}}
    directory = harness.evidence.path / 'private' / harness.unique('bootstrap')
    directory.mkdir(parents=True,exist_ok=True)
    directory.chmod(0o700)
    (directory/'settings.json').write_text(json.dumps(settings))
    (directory/'configure.py').write_text((ROOT/'charts/terraria/files/configure.py').read_text())
    env_file = directory/'database.env'
    env_file.write_text('DATABASE_PASSWORD='+backend.password+'\n'); env_file.chmod(0o600)
    network = ['--network',backend.network] if backend.network else []
    harness.evidence.docker('run','--rm','--platform','linux/amd64',*network,
                           '-v',volume+':/config','-v',str(directory)+':/bootstrap:ro',
                           '--env-file',str(env_file),'--entrypoint','python3',release.image,
                           '/bootstrap/configure.py')


def export_sqlite(harness, volume, image):
    """SQLite online backup is consistent even while the server has an open DB."""
    script = ('import sqlite3,base64,tempfile; from pathlib import Path; '
              'src=sqlite3.connect("file:/config/tshock.sqlite?mode=ro",uri=True); '
              'p=tempfile.mktemp(); dst=sqlite3.connect(p); src.backup(dst); dst.close(); src.close(); '
              'print(base64.b64encode(Path(p).read_bytes()).decode())')
    out = harness.evidence.docker('run','--rm','--entrypoint','python3','-v',volume+':/config:ro',
                                 image,'-c',script,private=True).stdout.strip()
    path = harness.evidence.path / 'private' / (harness.unique('sqlite')+'.db')
    path.parent.mkdir(parents=True,exist_ok=True)
    path.write_bytes(base64.b64decode(out)); path.chmod(0o600)
    return path


def import_sqlite(harness, volume, image, path):
    """Caller must stop the game before replacing its SQLite database."""
    script = ('import sys,base64; from pathlib import Path; '
              'p=Path("/config/tshock.sqlite"); p.write_bytes(base64.b64decode(sys.stdin.read())); '
              'p.chmod(0o600); '
              '[x.unlink(missing_ok=True) for x in [Path(str(p)+"-wal"),Path(str(p)+"-shm")]]')
    harness.evidence.docker('run','--rm','-i','--entrypoint','python3','-v',volume+':/config',
                           image,'-c',script,input=base64.b64encode(Path(path).read_bytes()).decode(),private=True)


@contextlib.contextmanager
def state_connection(harness, release, backend, volume, write=False):
    if backend is None or backend.kind == 'sqlite':
        path = export_sqlite(harness,volume,release.image)
        connection = sqlite3.connect(path)
        try:
            yield connection
            if write:
                connection.commit()
                import_sqlite(harness,volume,release.image,path)
        finally: connection.close()
    else:
        connection = connect(backend)
        try:
            yield connection
            if write: connection.commit()
        finally: connection.close()


def snapshot_connection(connection):
    """Selected semantic state; excludes changing login timestamps and save metadata."""
    cursor = connection.cursor()
    try:
        cursor.execute("SELECT ID,Username,Usergroup FROM Users WHERE Username='regression_user'")
        users = [list(row) for row in cursor.fetchall()]
        cursor.execute("SELECT GroupName,Commands,Parent FROM GroupList WHERE GroupName='regression_group'")
        groups = [list(row) for row in cursor.fetchall()]
        cursor.execute('SELECT Account,Health,MaxHealth,Mana,MaxMana,Inventory FROM tsCharacter')
        characters = [list(row) for row in cursor.fetchall() if users and row[0]==users[0][0]]
        return {'users':users,'groups':groups,'characters':characters}
    finally: cursor.close()


def snapshot_state(harness, release, backend, volume):
    with state_connection(harness,release,backend,volume) as db:
        return snapshot_connection(db)


def assert_snapshot(expected, actual):
    if expected != actual: raise AssertionError(f'Persistent SQL state changed: {expected!r} != {actual!r}')


def seed_database(connection):
    """Seed representative SSC state only; the account/group must be app-created first."""
    cursor = connection.cursor()
    try:
        cursor.execute("SELECT ID FROM Users WHERE Username='regression_user'")
        row = cursor.fetchone()
        if not row: raise AssertionError('Application-owned account creation missing')
        sqlite = isinstance(connection,sqlite3.Connection)
        marker = '?' if sqlite else '%s'
        cursor.execute('DELETE FROM tsCharacter WHERE Account='+marker,(row[0],))
        # Item format is NetItem's netID,stack,prefix; this is a synthetic DB fixture,
        # not proof of client login or gameplay. TShock NetItem.MaxInventory is
        # 350 (including three loadouts) in both v5.0.0 and v6.2.1.
        inventory = '~'.join(['3507,1,0','8,99,0']+['0,0,0']*348)
        values = (row[0],160,200,40,60,inventory)
        cursor.execute('INSERT INTO tsCharacter (Account,Health,MaxHealth,Mana,MaxMana,Inventory) VALUES ('+
                       ','.join([marker]*6)+')',values)
        connection.commit()
    finally: cursor.close()


def seed_state(harness, release, container, backend, volume):
    """Write via TShock console, stop cleanly, then add clearly labelled synthetic SSC."""
    password = secrets.token_hex(20)
    harness.evidence.secrets.append(password)
    harness.console(container,'group add regression_group tshock.world.info')
    harness.console(container,'user add regression_user '+password+' regression_group',private=True)
    deadline = time.monotonic()+30
    while True:
        state = snapshot_state(harness,release,backend,volume)
        if state['users'] and state['groups']: break
        if time.monotonic()>deadline: raise AssertionError('TShock console account/group writes absent')
        time.sleep(1)
    harness.stop_game(container)
    with state_connection(harness,release,backend,volume,write=True) as db: seed_database(db)
    result = snapshot_state(harness,release,backend,volume)
    if not result['characters']: raise AssertionError('Synthetic SSC state absent')
    harness.evidence.artifact(f'fixtures/{volume}.json',{'provenance':{'users':'TShock console user add',
                               'groups':'TShock console group add','characters':'synthetic SQL fixture; no gameplay client'},
                               'state':result})
    return result
