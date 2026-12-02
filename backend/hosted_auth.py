"""Single-admin registration and revocable PostgreSQL sessions."""
from datetime import UTC, datetime, timedelta
from hashlib import scrypt, sha256
from hmac import compare_digest
import os
import re
from secrets import token_bytes, token_urlsafe

COOKIE = "__Host-sfl_session"
SESSION_SECONDS = 8 * 60 * 60


class SetupCredentialsRejected(Exception):
    """The supplied setup credentials do not match the deployment."""


class AdminNotRegistered(Exception):
    """The hosted database has no registered admin."""


def connect():
    import psycopg
    return psycopg.connect(os.environ["DATABASE_URL"], connect_timeout=5, prepare_threshold=None)


def password_hash(password, salt):
    return scrypt(password.encode(), salt=salt, n=2**15, r=8, p=1, maxmem=64 * 1024**2)


def matches(value, expected):
    return compare_digest(value.encode(), expected.encode())


def register(username, setup_password, password):
    if not (matches(username, os.environ["CRM_HOSTED_USERNAME"]) and
            matches(setup_password, os.environ["CRM_HOSTED_PASSWORD"])):
        raise SetupCredentialsRejected
    salt = token_bytes(16)
    digest = password_hash(password, salt)
    with connect() as db:
        db.execute("SELECT pg_catalog.pg_advisory_xact_lock(1936092236, 3)")
        db.execute("""
            CREATE TABLE IF NOT EXISTS public.sfl_admin (
                id boolean PRIMARY KEY DEFAULT true CHECK (id),
                username text NOT NULL,
                salt bytea NOT NULL,
                password_hash bytea NOT NULL
            )
        """)
        db.execute("""
            CREATE TABLE IF NOT EXISTS public.sfl_admin_session (
                token_hash bytea PRIMARY KEY,
                expires_at timestamptz NOT NULL
            )
        """)
        result = db.execute("""
            INSERT INTO public.sfl_admin (username, salt, password_hash)
            VALUES (%s, %s, %s) ON CONFLICT (id) DO NOTHING
        """, (username, salt, digest))
        return result.rowcount == 1


def login(username, password):
    with connect() as db:
        if not db.execute("SELECT to_regclass('public.sfl_admin')").fetchone()[0]:
            raise AdminNotRegistered
        admin = db.execute("SELECT username, salt, password_hash FROM public.sfl_admin WHERE id").fetchone()
        if not admin:
            raise AdminNotRegistered
        digest = password_hash(password, admin[1])
        if not (matches(username, admin[0]) and compare_digest(digest, admin[2])):
            return None
        token = token_urlsafe(32)
        db.execute("DELETE FROM public.sfl_admin_session WHERE expires_at <= now()")
        db.execute("INSERT INTO public.sfl_admin_session VALUES (%s, %s)",
                   (token_hash(token), datetime.now(UTC) + timedelta(seconds=SESSION_SECONDS)))
        return token


def token_hash(token):
    return sha256(token.encode("ascii")).digest()


def authenticated(token):
    if not token or not re.fullmatch(r"[A-Za-z0-9_-]{43}", token):
        return False
    with connect() as db:
        if not db.execute("SELECT to_regclass('public.sfl_admin_session')").fetchone()[0]:
            return False
        return db.execute("""
            SELECT 1 FROM public.sfl_admin_session WHERE token_hash = %s AND expires_at > now()
        """, (token_hash(token),)).fetchone() is not None


def logout(token):
    with connect() as db:
        db.execute("DELETE FROM public.sfl_admin_session WHERE token_hash = %s", (token_hash(token),))
