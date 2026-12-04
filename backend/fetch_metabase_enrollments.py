"""Fetch and import the hourly Metabase enrollment report from Gmail."""
from contextlib import closing, contextmanager
from datetime import date, datetime, timedelta, timezone
from email import policy
from email.parser import BytesParser
from email.utils import parseaddr, parsedate_to_datetime
from hashlib import sha256
import imaplib
from pathlib import Path
import re
import sqlite3
import ssl
import sys
from threading import Event
from tempfile import TemporaryDirectory

from backend import database
from backend import enrollments
from backend.crm_store import IST

SUBJECT = "NEW Enrollment RAW DATA(GMAIL FOR SFL METABASE)"
STATE = database.ROOT / "local_data" / "metabase-mail"
MAX_MESSAGE_BYTES = 60 * 1024 * 1024
SENDER_PATTERN = r'[^\s@<>"\\]+@[^\s@<>"\\]+'


def mailbox_settings():
    return (
        database.setting("METABASE_GMAIL_USER").strip(),
        "".join(database.setting("METABASE_GMAIL_APP_PASSWORD").split()),
        database.setting("METABASE_ENROLLMENT_SENDER").strip().casefold(),
    )


def configured():
    account, password, sender = mailbox_settings()
    return bool(account and password and re.fullmatch(SENDER_PATTERN, sender))


def require_ok(response):
    status, data = response
    if status != "OK":
        raise RuntimeError("Gmail rejected a mailbox operation.")
    return data


def attachments(mail, uid, sender, subject=SUBJECT):
    size = require_ok(mail.uid("FETCH", uid, "(RFC822.SIZE)"))[0]
    if int(size.rsplit(b" ", 1)[-1].rstrip(b")")) > MAX_MESSAGE_BYTES:
        raise ValueError("A Metabase report email exceeds the size limit.")
    parts = require_ok(mail.uid("FETCH", uid, "(BODY.PEEK[])"))
    raw = next(part[1] for part in parts if isinstance(part, tuple))
    message = BytesParser(policy=policy.default).parsebytes(raw)
    if str(message.get("Subject", "")).casefold() != subject.casefold():
        return []
    if parseaddr(str(message.get("From", "")))[1].casefold() != sender:
        return []
    files = []
    for part in message.iter_attachments():
        name = part.get_filename() or ""
        if name.lower().endswith(".xlsx") and "/" not in name and chr(92) not in name:
            files.append(part.get_payload(decode=True))
    if len(files) != 1 or not files[0]:
        raise ValueError("Expected exactly one Metabase XLSX attachment.")
    return files


def newest_first(mail, uids):
    arrivals = []
    for offset in range(0, len(uids), 100):
        parts = require_ok(mail.uid("FETCH", b",".join(uids[offset:offset + 100]),
                                    "(UID INTERNALDATE)"))
        for part in parts:
            uid = re.search(rb"\bUID (\d+)\b", part or b"")
            received = re.search(rb'\bINTERNALDATE "([^"]+)"', part or b"")
            if uid and received:
                timestamp = parsedate_to_datetime(received[1].decode("ascii"))
                arrivals.append((timestamp.astimezone(timezone.utc), int(uid[1]), uid[1]))
    return sorted(arrivals, reverse=True)


@contextmanager
def import_ledger(hosted):
    if hosted:
        target = database.target(enrollments.live_crm.DB)
        if not isinstance(target, database.PostgresTarget):
            raise ValueError('Hosted enrollment imports require PostgreSQL.')
        with database.connect(target) as ledger:
            # The import installs change tracking on a separate connection using lock 4.
            acquired = ledger.execute('SELECT pg_try_advisory_xact_lock(1936092236, 5)').fetchone()[0]
            yield ledger if acquired else None
        return
    STATE.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(STATE / 'enrollments.sqlite3', timeout=1)) as ledger, ledger:
        ledger.execute('BEGIN IMMEDIATE')
        yield ledger


def run(*, hosted=False):
    now = datetime.now(IST)
    today = now.date()
    account, password, sender = mailbox_settings()
    if not account or not password or not re.fullmatch(SENDER_PATTERN, sender):
        raise ValueError("Set the Gmail user, app password, and exact Metabase sender address.")
    with import_ledger(hosted) as ledger:
        if ledger is None:
            print('Hosted enrollment check skipped because another import holds the lock.', flush=True)
            return 0
        ledger.execute("CREATE TABLE IF NOT EXISTS period_imports (period TEXT, digest TEXT, PRIMARY KEY (period, digest))")
        ledger.execute("""CREATE TABLE IF NOT EXISTS mailbox_checks (
            mailbox TEXT PRIMARY KEY, received_at TEXT NOT NULL, checked_at TEXT NOT NULL)""")
        mailbox = f"{account.casefold()}|{sender}"
        previous = ledger.execute("SELECT received_at FROM mailbox_checks WHERE mailbox=?", (mailbox,)).fetchone()
        last_received = datetime.fromisoformat(previous[0]) if previous else None
        with imaplib.IMAP4_SSL(
            "imap.gmail.com", ssl_context=ssl.create_default_context(), timeout=30
        ) as mail:
            require_ok(mail.login(account, password))
            require_ok(mail.select("INBOX", readonly=True))
            since = today - timedelta(days=7)
            months = "Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec".split()
            start = f"{since.day}-{months[since.month - 1]}-{since.year}"
            uids = require_ok(mail.uid("SEARCH", None, "SINCE", start, "FROM", f'"{sender}"',
                                       "SUBJECT", f'"{SUBJECT}"'))[0].split()
            if not uids:
                raise ValueError("No enrollment report arrived in the past seven days.")
            for received, _, uid in newest_first(mail, uids):
                matches = attachments(mail, uid, sender)
                if matches:
                    break
            else:
                raise ValueError("No matching enrollment attachment was found.")
            if last_received and received < last_received:
                if hosted:
                    print(f'Hosted enrollment check skipped an older report received at {received.isoformat()}.', flush=True)
                return 0

            report_day = received.astimezone(IST).date()
            current = today.isoformat()
            weekly_key = f"month-through-{current}"
            weekly_due = report_day == today and today.weekday() == 0 and not ledger.execute(
                "SELECT 1 FROM period_imports WHERE period=?", (weekly_key,)
            ).fetchone()
            # The export is cumulative. Include dates since the last successful
            # report so a restart can fill in enrollments from offline days.
            first = min(today, report_day)
            if last_received:
                first = min(first, last_received.astimezone(IST).date())
            else:
                prior_period = ledger.execute(
                    "SELECT MAX(period) FROM period_imports WHERE length(period)=10 AND period<=?", (current,)
                ).fetchone()[0]
                if prior_period:
                    first = min(first, date.fromisoformat(prior_period))
                elif hosted:
                    first = since
            if weekly_due:
                first = min(first, today.replace(day=1))
            period = weekly_key if weekly_due else current
            content = matches[0]
            digest = sha256(content).hexdigest()
            ledger.execute("""INSERT INTO mailbox_checks VALUES (?, ?, ?)
                ON CONFLICT(mailbox) DO UPDATE SET received_at=excluded.received_at,
                checked_at=excluded.checked_at""", (mailbox, received.isoformat(), now.isoformat()))
            if ledger.execute(
                "SELECT 1 FROM period_imports WHERE period=? AND digest=?", (period, digest)
            ).fetchone():
                if hosted:
                    print(f'Hosted enrollment report received at {received.isoformat()} was already processed for {period}.', flush=True)
                return 0
            with TemporaryDirectory(dir=None if hosted else STATE) as folder:
                report = Path(folder) / "New Enrollment Raw Data.xlsx"
                report.write_bytes(content)
                result = enrollments.import_file(
                    report, filename=f"Gmail enrollment {period} {digest}.xlsx",
                    mail_period=(first.isoformat(), current),
                )
            ledger.execute("INSERT INTO period_imports VALUES (?,?)", (period, digest))
            if weekly_due:
                ledger.execute("INSERT INTO period_imports VALUES (?,?) ON CONFLICT DO NOTHING", (current, digest))
    if hosted:
        print(
            f'Hosted enrollment report received at {received.isoformat()} committed for '
            f'{first.isoformat()} through {current}. Rows: {result["rows"]}, '
            f'added: {result["added"]}, updated: {result["updated"]}.',
            flush=True,
        )
    return 1


def run_once():
    try:
        print(f"Imported {run()} new enrollment export(s).")
    except Exception as error:
        # Parser exceptions can contain report data. Emit only known safe diagnostics.
        if isinstance(error, imaplib.IMAP4.error):
            print("Gmail IMAP failed. Check the mailbox and app password.", file=sys.stderr)
        else:
            print(f"Enrollment fetch failed ({type(error).__name__}). Check configuration, "
                  "database availability, and XLSX format.", file=sys.stderr)
        return 1
    return 0


def run_hourly(stop, check=run_once):
    while not stop.is_set():
        failed = check()
        now = datetime.now(IST)
        next_hour = now.replace(minute=0, second=0, microsecond=0) + timedelta(hours=1)
        delay = (next_hour - now).total_seconds()
        stop.wait(min(delay, 300) if failed else delay)


def run_daily(stop, check=run_once):
    while not stop.is_set():
        failed = check()
        stop.wait(900 if failed else timedelta(days=1).total_seconds())


if __name__ == "__main__":
    if sys.argv[1:] == ["--hourly"]:
        run_hourly(Event())
    else:
        sys.exit(run_once())
