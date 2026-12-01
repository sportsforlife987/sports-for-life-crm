"""Import monthly referral and coin spend reports from the Metabase mailbox."""
from collections import defaultdict
from contextlib import closing
from datetime import datetime, timedelta, timezone
import imaplib
from io import BytesIO
import json
import math
import ssl
import sys
from zipfile import ZipFile

from backend import crm_store, fetch_metabase_enrollments as gmail, live_crm

SUBJECT = 'referrals and coins spent dashboard'
SHEET = 'Query result'
COLUMNS = [
    'month', 'sports', 'total_inr_value', 'total_referral_discount_inr',
    'total_sfl_coins_value_inr', 'total_coins_credited', 'total_coins_used',
    'coins_used_enrollment', 'coins_used_coupons', 'coupon_value_inr',
    'coins_used_venue_booking', 'coins_expired',
]
MONTHS = ('Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec')
ARCHIVE = crm_store.ROOT / 'web' / 'referral-spend.json'


def month_key(label):
    month, year = label.split()
    return int(year), MONTHS.index(month)


def parse_report(content):
    grouped = defaultdict(list)
    with closing(crm_store.workbook_rows(BytesIO(content), SHEET)) as rows:
        headers, _ = next(rows, ([], False))
        if headers != COLUMNS:
            raise ValueError('Unexpected referral spend columns.')
        for row, _ in rows:
            if not any(value != '' for value in row):
                continue
            if len(row) != len(COLUMNS) or not isinstance(row[0], str):
                raise ValueError('Invalid referral spend row.')
            month_key(row[0])
            if not isinstance(row[1], str) or any(
                not isinstance(value, (int, float)) or not math.isfinite(value) for value in row[2:]
            ):
                raise ValueError('Invalid referral spend values.')
            row[1] = row[1].strip() or 'Unspecified sport'
            grouped[row[0]].append(row)
    if not grouped or any(sum(row[1] == 'TOTAL' for row in rows) != 1 for rows in grouped.values()):
        raise ValueError('Expected a total row for each referral spend month.')
    return grouped


def save_report(grouped, received, *, manual=False):
    stamp = received.astimezone(timezone.utc).isoformat(timespec='microseconds')
    table = 'referral_spend_manual' if manual else 'referral_spend_months'
    with live_crm.connect() as db:
        if getattr(db, 'dialect', 'sqlite') == 'postgres':
            db.execute('SELECT pg_advisory_xact_lock(1936092236, 6)')
        db.execute(f'''CREATE TABLE IF NOT EXISTS {table} (
            month TEXT PRIMARY KEY, received_at TEXT NOT NULL, report_rows TEXT NOT NULL)''')
        changed = 0
        for month, rows in grouped.items():
            changed += db.execute(f'''INSERT INTO {table} VALUES (?, ?, ?)
                ON CONFLICT (month) DO UPDATE SET received_at=excluded.received_at, report_rows=excluded.report_rows
                WHERE excluded.received_at > {table}.received_at''',
                (month, stamp, json.dumps(rows, allow_nan=False))).rowcount
    return changed


def import_month(content, month):
    selected = datetime.strptime(month, '%Y-%m')
    label = f'{MONTHS[selected.month - 1]} {selected.year:04d}'
    with ZipFile(BytesIO(content)) as workbook:
        if sum(entry.file_size for entry in workbook.infolist()) > 20 * 1024 * 1024:
            raise ValueError('The expanded workbook exceeds 20 MB.')
    rows = parse_report(content).get(label)
    if not rows:
        raise ValueError('The selected month is missing from the workbook.')
    save_report({label: rows}, datetime.now(timezone.utc), manual=True)
    return {'month': label, 'rows': len(rows)}


def save_archive(db, archive):
    db.execute('''CREATE TABLE IF NOT EXISTS referral_spend_archive (
        id INTEGER PRIMARY KEY CHECK (id = 1), reports TEXT NOT NULL)''')
    return db.execute('''INSERT INTO referral_spend_archive (id, reports) VALUES (1, ?)
        ON CONFLICT (id) DO NOTHING''', (json.dumps(archive, allow_nan=False),)).rowcount


def reports(*, hosted):
    try:
        archive = [] if hosted else json.loads(ARCHIVE.read_text(encoding='utf-8'))['reports']
    except FileNotFoundError:
        archive = []
    with live_crm.connect() as db:
        if getattr(db, 'dialect', 'sqlite') == 'postgres':
            tables = db.table_names()
        else:
            tables = {row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        if hosted and 'referral_spend_archive' in tables:
            stored = db.execute('SELECT reports FROM referral_spend_archive WHERE id=1').fetchone()
            if stored:
                archive = json.loads(stored[0])
        snapshots = {}
        for table, source in (('referral_spend_months', 'Gmail'), ('referral_spend_manual', 'manual upload')):
            if table not in tables:
                continue
            for month, received, rows in db.execute(f'SELECT month, received_at, report_rows FROM {table}'):
                if month not in snapshots or received >= snapshots[month][0]:
                    snapshots[month] = (received, rows, source)
    if not snapshots:
        return archive
    months = defaultdict(list)
    if archive:
        for row in archive[0]['rows']:
            months[row[0]].append(row)
    for month, (_, rows, _) in snapshots.items():
        months[month] = json.loads(rows)
    stamp, _, latest_source = max(snapshots.values(), key=lambda snapshot: snapshot[0])
    latest = datetime.fromisoformat(stamp).astimezone(crm_store.IST)
    source = f'Metabase · Latest update via {latest_source} on {latest:%d %b %Y, %H:%M} IST'
    if archive and months.keys() - snapshots.keys():
        source += ' · Earlier months from saved reports'
    return [{
        'label': 'Latest by month',
        'source': source,
        'rows': [row for month in sorted(months, key=month_key) for row in months[month]],
    }, *archive[1:]]


def run():
    account, password, sender = gmail.mailbox_settings()
    if not gmail.configured():
        raise ValueError('Gmail report settings are incomplete.')
    since = datetime.now(crm_store.IST).date() - timedelta(days=7)
    start = f'{since.day}-{MONTHS[since.month - 1]}-{since.year}'
    with imaplib.IMAP4_SSL('imap.gmail.com', ssl_context=ssl.create_default_context(), timeout=30) as mail:
        gmail.require_ok(mail.login(account, password))
        gmail.require_ok(mail.select('INBOX', readonly=True))
        uids = gmail.require_ok(mail.uid('SEARCH', None, 'SINCE', start, 'FROM', f'"{sender}"',
                                         'SUBJECT', f'"{SUBJECT}"'))[0].split()
        for received, _, uid in gmail.newest_first(mail, uids):
            attachments = gmail.attachments(mail, uid, sender, SUBJECT)
            if attachments:
                content = attachments[0]
                break
        else:
            raise ValueError('No matching referral spend report arrived in the past seven days.')
    grouped = parse_report(content)
    updated = save_report(grouped, received)
    print(f'Referral spend report received {received.isoformat()}: {sum(map(len, grouped.values()))} rows, '
          f'{updated} month(s) updated.', flush=True)
    return updated


def run_once():
    try:
        run()
    except Exception as error:
        print(f'Referral spend fetch failed ({type(error).__name__}).', file=sys.stderr, flush=True)
        return 1
    return 0


if __name__ == '__main__':
    sys.exit(run_once())
