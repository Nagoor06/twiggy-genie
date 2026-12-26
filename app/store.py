"""SQLite state. Each checkout owns one short writer transaction."""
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


@contextmanager
def transaction(write=False):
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


def init():
    Path(DB).parent.mkdir(parents=True, exist_ok=True)
    with sqlite3.connect(DB) as c:
        c.executescript("""
            PRAGMA journal_mode=WAL;
            CREATE TABLE IF NOT EXISTS users(
                id TEXT PRIMARY KEY, email TEXT UNIQUE, password TEXT, profile TEXT NOT NULL,
                revision INTEGER NOT NULL DEFAULT 0, conversation TEXT NOT NULL DEFAULT '{}'
            );
            CREATE TABLE IF NOT EXISTS sessions(
                digest TEXT PRIMARY KEY, uid TEXT NOT NULL REFERENCES users(id), expires REAL NOT NULL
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
                revision INTEGER NOT NULL, expires REAL NOT NULL, stage INTEGER NOT NULL,
                total INTEGER NOT NULL
            );
            CREATE TABLE IF NOT EXISTS orders(
                id TEXT PRIMARY KEY, uid TEXT NOT NULL REFERENCES users(id), snapshot TEXT NOT NULL,
                created REAL NOT NULL, cancelled REAL
            );
            CREATE INDEX IF NOT EXISTS by_customer ON orders(uid,created DESC);
        """)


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
    except sqlite3.IntegrityError:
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
    return Profile.model_validate_json(c.execute("SELECT profile FROM users WHERE id=?", (uid,)).fetchone()[0])


def invalidate(c, uid):
    c.execute("UPDATE users SET revision=revision+1 WHERE id=?", (uid,))
    c.execute("DELETE FROM previews WHERE uid=?", (uid,))


def update(uid, p):
    with transaction(True) as c:
        if profile(c, uid) != p:
            c.execute("UPDATE users SET profile=?,conversation='{}' WHERE id=?", (p.model_dump_json(), uid))
            c.execute("DELETE FROM cart WHERE uid=?", (uid,))
            c.execute("DELETE FROM saved_cart WHERE uid=?", (uid,))
            invalidate(c, uid)


def chat_state(uid, value=None):
    with transaction(value is not None) as c:
        if value is not None:
            c.execute("UPDATE users SET conversation=? WHERE id=?", (json.dumps(value), uid))
        else:
            return json.loads(c.execute("SELECT conversation FROM users WHERE id=?", (uid,)).fetchone()[0])
