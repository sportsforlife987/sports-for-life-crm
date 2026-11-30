"""Private, loopback-only PostgreSQL runtime; no Windows service is installed."""
import argparse
import json
import os
from pathlib import Path
import secrets
import subprocess
from urllib.parse import quote

ROOT = Path(__file__).resolve().parents[1]
RUNTIME = ROOT / 'local_data' / 'postgres-runtime'
BIN = RUNTIME / 'binaries' / 'pgsql' / 'bin'
DATA = RUNTIME / 'data'
CREDENTIALS = RUNTIME / 'credentials.json'
PORT = 55432


def credentials():
    return json.loads(CREDENTIALS.read_text(encoding='utf-8'))


def url(name, admin=False):
    data = credentials()
    role = 'sfl_local_admin' if admin else 'sfl_app'
    password = data['admin_password'] if admin else data['app_password']
    return 'postgresql://' + role + ':' + quote(password, safe='') + '@127.0.0.1:' + str(PORT) + '/' + name


def command(executable, *args, check=True):
    options = {}
    if os.name == 'nt':
        startup = subprocess.STARTUPINFO()
        startup.dwFlags |= subprocess.STARTF_USESHOWWINDOW
        options['startupinfo'] = startup
    # A background postgres process can inherit PIPE handles and keep
    # communicate() waiting after pg_ctl exits. Its own log captures diagnostics.
    if executable == 'pg_ctl.exe':
        return subprocess.run([str(BIN / executable), *map(str, args)], stdout=subprocess.DEVNULL,
                              stderr=subprocess.DEVNULL, text=True, check=check, **options)
    return subprocess.run([str(BIN / executable), *map(str, args)], capture_output=True,
                          text=True, check=check, **options)


def initialize():
    if not (BIN / 'initdb.exe').exists():
        raise ValueError('Official PostgreSQL binaries are not unpacked in local_data/postgres-runtime/binaries.')
    if (DATA / 'PG_VERSION').exists():
        if not CREDENTIALS.exists(): raise ValueError('Existing cluster has no matching local credential file; refusing to replace it.')
        return
    RUNTIME.mkdir(parents=True, exist_ok=True)
    if DATA.exists() and any(DATA.iterdir()):
        raise ValueError('Unfinished cluster directory is nonempty; refusing to overwrite it.')
    if CREDENTIALS.exists():
        value = credentials()
    else:
        value = {'admin_password': secrets.token_urlsafe(36), 'app_password': secrets.token_urlsafe(36)}
        CREDENTIALS.write_text(json.dumps(value), encoding='utf-8')
    password_file = RUNTIME / 'init-password.txt'
    try:
        password_file.write_text(value['admin_password'], encoding='utf-8')
        command('initdb.exe', '-D', DATA, '-U', 'sfl_local_admin', '--auth=scram-sha-256',
                '--pwfile=' + str(password_file), '--encoding=UTF8', '--locale=C')
    finally:
        password_file.unlink(missing_ok=True)


def start():
    initialize()
    status = command('pg_ctl.exe', '-D', DATA, 'status', check=False)
    if status.returncode != 0:
        command('pg_ctl.exe', '-D', DATA, '-l', RUNTIME / 'server.log', '-w',
                '-o', '-h 127.0.0.1 -p ' + str(PORT), 'start')


def provision(name):
    """Create only a named SFL database; never replace an existing database."""
    if name not in ('sfl_crm', 'sfl_crm_rehearsal', 'sfl_crm_test'):
        raise ValueError('Choose a local SFL database name.')
    import psycopg
    from psycopg import sql
    with psycopg.connect(url('postgres', admin=True), autocommit=True) as con:
        if not con.execute('SELECT 1 FROM pg_roles WHERE rolname=%s', ('sfl_app',)).fetchone():
            con.execute(sql.SQL('CREATE ROLE sfl_app LOGIN PASSWORD {}').format(sql.Literal(credentials()['app_password'])))
        if not con.execute('SELECT 1 FROM pg_database WHERE datname=%s', (name,)).fetchone():
            con.execute(sql.SQL('CREATE DATABASE {} OWNER sfl_app').format(sql.Identifier(name)))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action', choices=('start', 'stop', 'status', 'provision'))
    parser.add_argument('--database', choices=('sfl_crm', 'sfl_crm_rehearsal', 'sfl_crm_test'), default='sfl_crm_rehearsal')
    args = parser.parse_args()
    try:
        if args.action in ('start', 'provision'):
            start()
            if args.action == 'provision': provision(args.database)
            print('Local PostgreSQL ready on 127.0.0.1:' + str(PORT) + (', database ' + args.database if args.action == 'provision' else ''))
        else:
            result = command('pg_ctl.exe', '-D', DATA, '-m', 'fast', '-w', 'stop') if args.action == 'stop' else command('pg_ctl.exe', '-D', DATA, 'status', check=False)
            print('Local PostgreSQL ' + ('stopped' if args.action == 'stop' else 'running' if result.returncode == 0 else 'not running'))
    except Exception as error:
        # Suppress subprocess/driver args; credentials never enter terminal output.
        parser.exit(1, 'Local PostgreSQL setup failed (' + type(error).__name__ + '). Check the private server log.\n')


if __name__ == '__main__': main()
