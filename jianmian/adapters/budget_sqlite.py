"""Durable atomic budgets. Only hashed subjects and usage metadata are stored."""
from __future__ import annotations

import hashlib
import sqlite3
import time
import uuid
from contextlib import contextmanager
from pathlib import Path

from ..ports.budget import BudgetLease


class SqliteBudgetStore:
    def __init__(self, path, *, daily_tokens=60_000, global_tokens=200_000, window_seconds=86400):
        self.path, self.daily = str(path), daily_tokens
        self.global_limit, self.window = global_tokens, window_seconds
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        with self._connect() as db:
            db.execute("PRAGMA journal_mode=WAL")
            db.executescript("""
                CREATE TABLE IF NOT EXISTS usage(subject TEXT, epoch INTEGER, tokens INTEGER,
                    PRIMARY KEY(subject, epoch));
                CREATE TABLE IF NOT EXISTS leases(id TEXT PRIMARY KEY, subject TEXT, epoch INTEGER,
                    reserved INTEGER, spent INTEGER, state TEXT, created REAL);
            """)

    @contextmanager
    def _connect(self):
        db = sqlite3.connect(self.path, timeout=3, isolation_level="IMMEDIATE")
        try:
            with db:
                yield db
        finally:
            db.close()

    def _epoch(self):
        return int(time.time() // self.window)

    @staticmethod
    def _subject(subject):
        return "global" if subject == "__global__" else hashlib.sha256(subject.encode()).hexdigest()

    @staticmethod
    def _used(db, key, epoch):
        row = db.execute("SELECT tokens FROM usage WHERE subject=? AND epoch=?", (key, epoch)).fetchone()
        return row[0] if row else 0

    @staticmethod
    def _add(db, key, epoch, delta):
        db.execute("""INSERT INTO usage VALUES(?,?,?) ON CONFLICT(subject,epoch)
            DO UPDATE SET tokens=MAX(0,tokens+excluded.tokens)""", (key, epoch, delta))

    def reserve(self, subject, tokens):
        tokens, epoch, key = max(1, tokens), self._epoch(), self._subject(subject)
        lease = BudgetLease(leaseId=uuid.uuid4().hex, subject=subject,
                            reservedTokens=tokens, createdAt=time.time())
        with self._connect() as db:
            db.execute("BEGIN IMMEDIATE")
            if (self._used(db, key, epoch) + tokens > self.daily
                    or self._used(db, "global", epoch) + tokens > self.global_limit):
                return None
            self._add(db, key, epoch, tokens)
            self._add(db, "global", epoch, tokens)
            db.execute("INSERT INTO leases VALUES(?,?,?,?,?,?,?)",
                       (lease.leaseId, key, epoch, tokens, 0, "reserved", lease.createdAt))
            db.execute("DELETE FROM leases WHERE epoch < ?", (epoch - 1,))
            db.execute("DELETE FROM usage WHERE epoch < ?", (epoch - 1,))
        return lease

    def settle(self, lease, spent_tokens):
        with self._connect() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT subject,epoch,reserved,state FROM leases WHERE id=?",
                             (lease.leaseId,)).fetchone()
            if row is None or row[3] != "reserved":
                return lease
            key, epoch, reserved, _ = row
            spent = max(0, spent_tokens)
            self._add(db, key, epoch, spent - reserved)
            self._add(db, "global", epoch, spent - reserved)
            db.execute("UPDATE leases SET spent=?,state='settled' WHERE id=?", (spent, lease.leaseId))
            lease.spentTokens, lease.state = spent, "settled"
        return lease

    def release(self, lease):
        self.settle(lease, 0)

    def used(self, subject):
        with self._connect() as db:
            return self._used(db, self._subject(subject), self._epoch())

    def remaining(self, subject):
        return max(0, self.daily - self.used(subject))
