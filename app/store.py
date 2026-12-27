"""PostgreSQL for durable deployments, SQLite for local use and the offline demo."""
import hashlib
import hmac
import json
import os
import secrets
import sqlite3
import time
from contextlib import contextmanager
from pathlib import Path

from .catalog import Profile, RuleError

DB = os.getenv("TWIGGY_DB", "twiggy.db")
DATABASE_URL = os.getenv("TWIGGY_DATABASE_URL", "").strip()
_pool = None
DB_ERRORS = (sqlite3.Error,)
DUPLICATE = (sqlite3.IntegrityError,)
if DATABASE_URL:
    import psycopg
    from psycopg.rows import dict_row
    from psycopg_pool import ConnectionPool, PoolTimeout

    DB_ERRORS += (psycopg.Error, PoolTimeout)
    DUPLICATE += (psycopg.errors.UniqueViolation,)


class Postgres:
    """Use bound parameters with the same static SQL as SQLite."""
    def __init__(self, connection):
        self.connection = connection

    def execute(self, statement, parameters=()):
        return self.connection.execute(statement.replace("?", "%s"), parameters)

    def executemany(self, statement, parameters):
        with self.connection.cursor() as cursor:
            cursor.executemany(statement.replace("?", "%s"), parameters)


def close():
    global _pool
    if _pool is not None:
        _pool.close()
        _pool = None


@contextmanager
def transaction(write=False, uid=None):
    if DATABASE_URL:
        # Never silently fork user state onto a temporary disk during an outage.
        if _pool is None:
            raise RuntimeError("Database not initialized")
        with _pool.connection() as conn:
            if not write:
                conn.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
            conn.execute("SET LOCAL search_path TO twiggy")
            if write and uid is not None:
                # Lock the owner before reading the cart, revision or approval.
                conn.execute("SELECT id FROM users WHERE id=%s FOR UPDATE", (uid,)).fetchone()
            yield Postgres(conn)
        return
    conn = sqlite3.connect(DB, timeout=8, isolation_level=None)
    conn.row_factory = sqlite3.Row
    try:
        conn.execute("PRAGMA foreign_keys=ON")
        conn.execute("BEGIN IMMEDIATE" if write else "BEGIN")
        yield conn
        conn.commit()
    except BaseException:
        conn.rollback()
        raise
    finally:
        conn.close()


SCHEMA = """
CREATE TABLE IF NOT EXISTS users(
    id TEXT PRIMARY KEY, email TEXT UNIQUE, password TEXT, profile TEXT NOT NULL,
    revision INTEGER NOT NULL DEFAULT 0, conversation TEXT NOT NULL DEFAULT '{}'
);
CREATE TABLE IF NOT EXISTS sessions(
    digest TEXT PRIMARY KEY, uid TEXT NOT NULL REFERENCES users(id), expires DOUBLE PRECISION NOT NULL
);
CREATE TABLE IF NOT EXISTS cart(
    uid TEXT NOT NULL REFERENCES users(id), dish TEXT NOT NULL,
    quantity INTEGER NOT NULL CHECK(quantity BETWEEN 1 AND 99), PRIMARY KEY(uid,dish)
);
CREATE TABLE IF NOT EXISTS saved_cart(
    uid TEXT NOT NULL REFERENCES users(id), dish TEXT NOT NULL,
    quantity INTEGER NOT NULL CHECK(quantity BETWEEN 1 AND 99), PRIMARY KEY(uid,dish)
);
CREATE TABLE IF NOT EXISTS previews(
    uid TEXT PRIMARY KEY REFERENCES users(id), digest TEXT NOT NULL,
    revision INTEGER NOT NULL, expires DOUBLE PRECISION NOT NULL, stage INTEGER NOT NULL,
    total INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS orders(
    id TEXT PRIMARY KEY, uid TEXT NOT NULL REFERENCES users(id), snapshot TEXT NOT NULL,
    created DOUBLE PRECISION NOT NULL, cancelled DOUBLE PRECISION
);
CREATE INDEX IF NOT EXISTS by_customer ON orders(uid,created DESC);
"""


def init():
    global _pool
    if not DATABASE_URL:
        Path(DB).parent.mkdir(parents=True, exist_ok=True)
        with sqlite3.connect(DB) as c:
            c.executescript("PRAGMA journal_mode=WAL;\n" + SCHEMA)
        return
    if _pool is not None:
        return
    _pool = ConnectionPool(DATABASE_URL, min_size=0, max_size=6, max_idle=60, timeout=15,
                           check=ConnectionPool.check_connection, open=True,
                           kwargs={"connect_timeout": 10, "prepare_threshold": None, "row_factory": dict_row})
    try:
        with _pool.connection() as conn:
            conn.execute("CREATE SCHEMA IF NOT EXISTS twiggy")
            conn.execute("SET LOCAL search_path TO twiggy")
            # PostgreSQL has no implicit SQLite rowid. Give cart lines the
            # same stable insertion order without relying on physical row order.
            schema = SCHEMA.replace("dish TEXT NOT NULL,", "dish TEXT NOT NULL, rowid BIGSERIAL,")
            conn.execute(schema)
    except Exception:
        close()
        raise


def digest(value: str):
    return hashlib.sha256(value.encode()).hexdigest()


def password_hash(value, salt):
    return hashlib.scrypt(value.encode(), salt=salt, n=2**15, r=8, p=3,
                          maxmem=64 * 1024**2, dklen=32).hex()


def issue(c, uid):
    token = secrets.token_urlsafe(32)
    c.execute("INSERT INTO sessions VALUES(?,?,?)", (digest(token), uid, time.time() + 86400))
    return token


def register(p: Profile, email=None, password=None):
    uid = secrets.token_hex(16)
    saved = None
    if password:
        salt = secrets.token_bytes(16)
        saved = salt.hex() + "." + password_hash(password, salt)
    try:
        with transaction(True) as c:
            c.execute("INSERT INTO users(id,email,password,profile) VALUES(?,?,?,?)",
                      (uid, email, saved, p.model_dump_json()))
            return issue(c, uid)
    except DUPLICATE:
        raise RuleError("That email is already registered.") from None


def login(email, password):
    with transaction() as c:
        row = c.execute("SELECT id,password FROM users WHERE email=?", (email,)).fetchone()
    salt, expected = row["password"].split(".") if row else ("00" * 16, "00" * 32)
    actual = password_hash(password, bytes.fromhex(salt))
    if not row or not hmac.compare_digest(actual, expected):
        raise RuleError("Incorrect email or password.")
    with transaction(True) as c:
        return issue(c, row["id"])


def identify(token):
    if not token or len(token) > 256:
        return None
    with transaction() as c:
        row = c.execute("SELECT uid FROM sessions WHERE digest=? AND expires>?",
                        (digest(token), time.time())).fetchone()
        return row["uid"] if row else None


def revoke(token):
    with transaction(True) as c:
        c.execute("DELETE FROM sessions WHERE digest=?", (digest(token),))


def profile(c, uid) -> Profile:
    return Profile.model_validate_json(c.execute("SELECT profile FROM users WHERE id=?", (uid,)).fetchone()["profile"])


def invalidate(c, uid):
    c.execute("UPDATE users SET revision=revision+1 WHERE id=?", (uid,))
    c.execute("DELETE FROM previews WHERE uid=?", (uid,))


def update(uid, p):
    with transaction(True, uid) as c:
        if profile(c, uid) != p:
            c.execute("UPDATE users SET profile=?,conversation='{}' WHERE id=?", (p.model_dump_json(), uid))
            c.execute("DELETE FROM cart WHERE uid=?", (uid,))
            c.execute("DELETE FROM saved_cart WHERE uid=?", (uid,))
            invalidate(c, uid)


def chat_state(uid, value=None):
    with transaction(value is not None, uid) as c:
        if value is not None:
            c.execute("UPDATE users SET conversation=? WHERE id=?", (json.dumps(value), uid))
        else:
            return json.loads(c.execute("SELECT conversation FROM users WHERE id=?", (uid,)).fetchone()["conversation"])
