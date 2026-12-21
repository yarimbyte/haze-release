"""Follows a software update and reports once how it ended.

The caller says where the state is read (``read``) and where the news goes (``notify``). The package only watches:
it runs no command and installs nothing.
"""

from __future__ import annotations

import logging
import os
import sqlite3
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, replace
from enum import Enum

__all__ = ["Follower", "Result", "Status"]

logger = logging.getLogger(__name__)


# A str as well, so read() may also return the plain text "done".
class Status(str, Enum):
    """Where an update stands. Everything but ``RUNNING`` is an end."""

    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"
    ROLLED_BACK = "rolled_back"
    TIMED_OUT = "timed_out"
    UNKNOWN = "unknown"

    def __str__(self) -> str:
        return self.value


@dataclass(frozen=True)
class Result:
    """How an update ended. Times are seconds since the epoch.

    ``notified`` is True once ``notify`` has returned. False means nobody can tell whether the message arrived."""

    name: str
    status: Status
    started_at: float
    ended_at: float
    notified: bool = False


class Follower:
    """Follows updates by name and keeps them in the SQLite file ``store``, so a restart forgets nothing.

    ``read(name)`` returns the update's :class:`Status`. When it raises, or returns anything else, the state could not
    be read this time and the next check asks again.
    ``notify(result)`` is called at most once for each update.
    ``timeout`` is in seconds, counted from :meth:`start`.
    """

    def __init__(
        self,
        store: str | os.PathLike[str],
        *,
        read: Callable[[str], Status],
        notify: Callable[[Result], object],
        timeout: float,
    ) -> None:
        # Written this way round so that NaN is refused too.
        if not timeout > 0:
            raise ValueError("timeout must be more than 0 seconds")
        # Absolute, so a later change of the working directory does not start a second, empty store.
        self._store = os.path.abspath(store)
        self._read = read
        self._notify = notify
        self._timeout = timeout
        with self._open() as db:
            db.execute(
                "CREATE TABLE IF NOT EXISTS updates (name TEXT PRIMARY KEY, status TEXT NOT NULL,"
                " started_at REAL NOT NULL, ended_at REAL, notified INTEGER NOT NULL DEFAULT 0)"
            )

    def start(self, name: str) -> bool:
        """Starts following ``name``. Returns False, and changes nothing, when that name was started before."""
        with self._open() as db:
            added = db.execute(
                "INSERT INTO updates (name, status, started_at) VALUES (?, ?, ?) ON CONFLICT (name) DO NOTHING",
                (name, Status.RUNNING.value, time.time()),
            )
            return added.rowcount == 1

    def check(self) -> list[Result]:
        """Looks at every running update once, reports those that ended and returns them. Call it at intervals."""
        with self._open() as db:
            running = db.execute(
                "SELECT name, started_at FROM updates WHERE status = ? ORDER BY started_at, name",
                (Status.RUNNING.value,),
            ).fetchall()
        # The store is closed again here: read() may take long, and other processes need the file meanwhile.
        ended = []
        for name, started_at in running:
            status = self._look(name, started_at)
            if status is Status.RUNNING:
                continue
            result = Result(name, status, started_at, time.time())
            # Another process may have seen the same end; only the one that records it reports it.
            if self._claim(result):
                ended.append(self._report(result))
        return ended

    def history(self) -> list[Result]:
        """Every update that ended, oldest first."""
        with self._open() as db:
            rows = db.execute(
                "SELECT name, status, started_at, ended_at, notified FROM updates WHERE status != ?"
                " ORDER BY ended_at, name",
                (Status.RUNNING.value,),
            ).fetchall()
        return [Result(name, Status(status), start, end, bool(sent)) for name, status, start, end, sent in rows]

    @contextmanager
    def _open(self) -> Iterator[sqlite3.Connection]:
        """One transaction on a connection of its own, so threads and processes can share the store."""
        # Seconds to wait for another process that is writing.
        db = sqlite3.connect(self._store, timeout=30)
        try:
            # Commits, or rolls back on an error. It does not close the connection; that is what finally is for.
            with db:
                yield db
        finally:
            db.close()

    def _look(self, name: str, started_at: float) -> Status:
        try:
            status = Status(self._read(name))
        # read() is the caller's code: whatever it raises must not stop the other updates.
        except Exception:
            logger.warning("The state of %r could not be read.", name, exc_info=True)
            status = None
        # An end that was read counts even after the timeout: it is what really happened.
        if status is not None and status is not Status.RUNNING:
            return status
        if time.time() - started_at < self._timeout:
            return Status.RUNNING
        # Still running at the last look, or not readable at all: two different answers for the reader.
        return Status.UNKNOWN if status is None else Status.TIMED_OUT

    def _claim(self, result: Result) -> bool:
        """Records the end before anything is sent. Only one caller gets True, so only one sends the message, and
        a crash while sending leaves ``notified`` at 0 instead of a second message."""
        with self._open() as db:
            claimed = db.execute(
                "UPDATE updates SET status = ?, ended_at = ? WHERE name = ? AND status = ?",
                (result.status.value, result.ended_at, result.name, Status.RUNNING.value),
            )
            return claimed.rowcount == 1

    def _report(self, result: Result) -> Result:
        try:
            self._notify(result)
        # Not tried again: the message may have arrived before the error.
        except Exception:
            logger.exception("Reporting %r failed; the message may or may not have arrived.", result.name)
            return result
        with self._open() as db:
            db.execute("UPDATE updates SET notified = 1 WHERE name = ?", (result.name,))
        return replace(result, notified=True)
