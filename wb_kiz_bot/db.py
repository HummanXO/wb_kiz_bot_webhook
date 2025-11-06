import os
import sqlite3
import time
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Tuple

from . import config

DB_URL = os.getenv("DB_URL", str((config.WORKDIR / "app.db").resolve()))


def _connect() -> sqlite3.Connection:
    is_sqlite = DB_URL.startswith(":" ) or DB_URL.endswith(".db") or DB_URL.startswith("/")
    if not is_sqlite:
        raise RuntimeError("Only SQLite is supported in this build. Provide sqlite file path in DB_URL.")
    conn = sqlite3.connect(DB_URL, timeout=30, isolation_level=None)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys=ON;")
    conn.execute("PRAGMA journal_mode=WAL;")
    conn.execute("PRAGMA busy_timeout=60000;")
    return conn


@contextmanager
def tx() -> Iterable[sqlite3.Connection]:
    conn = _connect()
    try:
        conn.execute("BEGIN;")
        yield conn
        conn.execute("COMMIT;")
    except Exception:
        try:
            conn.execute("ROLLBACK;")
        except Exception:
            pass
        raise
    finally:
        conn.close()


def init_db() -> None:
    with tx() as conn:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS users (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                telegram_user_id INTEGER UNIQUE NOT NULL,
                login TEXT UNIQUE NOT NULL,
                password_hash TEXT NOT NULL,
                created_at TIMESTAMP NOT NULL
            );
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS invites (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                code TEXT UNIQUE NOT NULL,
                is_used BOOLEAN NOT NULL,
                created_at TIMESTAMP NOT NULL,
                used_at TIMESTAMP NULL,
                used_by_user_id INTEGER NULL,
                comment TEXT NULL,
                expires_at TIMESTAMP NULL,
                FOREIGN KEY(used_by_user_id) REFERENCES users(id)
            );
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS sessions (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER NOT NULL,
                telegram_user_id INTEGER NOT NULL,
                is_active BOOLEAN NOT NULL,
                last_seen_at TIMESTAMP NOT NULL,
                FOREIGN KEY(user_id) REFERENCES users(id)
            );
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS wb_accounts (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER NOT NULL,
                name TEXT NOT NULL,
                api_token TEXT NOT NULL,
                created_at TIMESTAMP NOT NULL,
                updated_at TIMESTAMP NOT NULL,
                FOREIGN KEY(user_id) REFERENCES users(id)
            );
            """
        )


# ---------- INVITES ----------

def create_invite(comment: str) -> str:
    code = os.urandom(16).hex()
    now = int(time.time())
    with tx() as conn:
        conn.execute(
            "INSERT INTO invites(code, is_used, created_at, comment) VALUES(?, 0, ?, ?)",
            (code, now, comment),
        )
    return code


def get_invite_by_code(code: str) -> Optional[sqlite3.Row]:
    with tx() as conn:
        cur = conn.execute("SELECT * FROM invites WHERE code=?", (code,))
        row = cur.fetchone()
        return row


def mark_invite_used(invite_id: int, user_id: int) -> None:
    now = int(time.time())
    with tx() as conn:
        conn.execute(
            "UPDATE invites SET is_used=1, used_at=?, used_by_user_id=? WHERE id=?",
            (now, user_id, invite_id),
        )


# ---------- USERS ----------

def create_user(telegram_user_id: int, login: str, password_hash: str) -> int:
    now = int(time.time())
    with tx() as conn:
        cur = conn.execute(
            "INSERT INTO users(telegram_user_id, login, password_hash, created_at) VALUES(?,?,?,?)",
            (telegram_user_id, login, password_hash, now),
        )
        return cur.lastrowid


def get_user_by_login(login: str) -> Optional[sqlite3.Row]:
    with tx() as conn:
        cur = conn.execute("SELECT * FROM users WHERE login=?", (login,))
        return cur.fetchone()


def get_user_by_telegram(telegram_user_id: int) -> Optional[sqlite3.Row]:
    with tx() as conn:
        cur = conn.execute("SELECT * FROM users WHERE telegram_user_id=?", (telegram_user_id,))
        return cur.fetchone()


# ---------- SESSIONS ----------

def deactivate_sessions_for_telegram(telegram_user_id: int) -> None:
    with tx() as conn:
        conn.execute("UPDATE sessions SET is_active=0 WHERE telegram_user_id=?", (telegram_user_id,))


def create_session(user_id: int, telegram_user_id: int) -> int:
    now = int(time.time())
    with tx() as conn:
        cur = conn.execute(
            "INSERT INTO sessions(user_id, telegram_user_id, is_active, last_seen_at) VALUES(?,?,1,?)",
            (user_id, telegram_user_id, now),
        )
        return cur.lastrowid


def get_active_session(telegram_user_id: int) -> Optional[sqlite3.Row]:
    with tx() as conn:
        cur = conn.execute(
            "SELECT * FROM sessions WHERE telegram_user_id=? AND is_active=1 ORDER BY id DESC LIMIT 1",
            (telegram_user_id,),
        )
        return cur.fetchone()


def update_last_seen(telegram_user_id: int) -> None:
    now = int(time.time())
    with tx() as conn:
        conn.execute(
            "UPDATE sessions SET last_seen_at=? WHERE telegram_user_id=? AND is_active=1",
            (now, telegram_user_id),
        )


def logout_session(telegram_user_id: int) -> None:
    with tx() as conn:
        conn.execute("UPDATE sessions SET is_active=0 WHERE telegram_user_id=?", (telegram_user_id,))


# ---------- ACCOUNTS ----------

def get_accounts_by_user(user_id: int) -> List[sqlite3.Row]:
    with tx() as conn:
        cur = conn.execute(
            "SELECT * FROM wb_accounts WHERE user_id=? ORDER BY id ASC",
            (user_id,),
        )
        return cur.fetchall()


def create_account(user_id: int, name: str, api_token_encrypted: str) -> int:
    now = int(time.time())
    with tx() as conn:
        cur = conn.execute(
            "INSERT INTO wb_accounts(user_id, name, api_token, created_at, updated_at) VALUES(?,?,?,?,?)",
            (user_id, name, api_token_encrypted, now, now),
        )
        return cur.lastrowid


def update_account_name(account_id: int, user_id: int, new_name: str) -> None:
    now = int(time.time())
    with tx() as conn:
        conn.execute(
            "UPDATE wb_accounts SET name=?, updated_at=? WHERE id=? AND user_id=?",
            (new_name, now, account_id, user_id),
        )


def update_account_token(account_id: int, user_id: int, new_token_encrypted: str) -> None:
    now = int(time.time())
    with tx() as conn:
        conn.execute(
            "UPDATE wb_accounts SET api_token=?, updated_at=? WHERE id=? AND user_id=?",
            (new_token_encrypted, now, account_id, user_id),
        )


def delete_account(account_id: int, user_id: int) -> None:
    with tx() as conn:
        conn.execute("DELETE FROM wb_accounts WHERE id=? AND user_id=?", (account_id, user_id))


def get_account_by_id(account_id: int) -> Optional[sqlite3.Row]:
    with tx() as conn:
        cur = conn.execute("SELECT * FROM wb_accounts WHERE id=?", (account_id,))
        return cur.fetchone()
