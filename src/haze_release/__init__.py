"""Says what a software update brings, follows it and reports once how it ended.

:func:`whats_new` picks the notes between two versions. :class:`Follower` watches the update: the caller says where the
state is read (``read``) and where the news goes (``notify``). The package only watches: it runs no command and
installs nothing.
"""

from __future__ import annotations

import json
import logging
import os
import re
import sqlite3
import time
from collections.abc import Callable, Iterable, Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass, field, replace
from enum import Enum
from typing import Any, Protocol, TypeVar

__all__ = ["Follower", "Report", "Result", "Status", "Store", "Update", "whats_new"]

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


T = TypeVar("T")
_VERSION = re.compile(r"v?(\d+(?:\.\d+)*)(?:-([^+]+))?(?:\+.*)?")


def _order(version: str) -> tuple[Any, ...]:
    """A version's place among the others, as semantic versioning orders them: 2.5.0-beta comes before 2.5.0, and what
    follows a plus sign does not count."""
    match = _VERSION.fullmatch(version)
    if match is None:
        raise ValueError(f"not a version number: {version!r}")
    numbers = [int(part) for part in match[1].split(".")]
    # 2.4 and 2.4.0 are the same version.
    while numbers and numbers[-1] == 0:
        numbers.pop()
    if match[2] is None:
        return tuple(numbers), 1, ()
    # A number in the pre-release part comes before a word: beta.2, beta.10, beta.x.
    before = tuple((0, int(part), "") if part.isdecimal() else (1, 0, part) for part in match[2].split("."))
    return tuple(numbers), 0, before


def whats_new(notes: Mapping[str, T], old: str | None, new: str) -> dict[str, T]:
    """The entries of ``notes`` (version -> its notes) that an update from ``old`` to ``new`` brings, newest first.

    Empty when ``new`` is not newer than ``old``: going back brings nothing new. With ``old`` None, when nobody knows
    what was installed, only the notes of ``new`` itself.

    A name that is not a version number like 2.4 or 2.5.0-beta raises :class:`ValueError`, also one in ``notes``."""
    last = _order(new)
    first = None if old is None else _order(old)
    found = {version: _order(version) for version in notes}
    return {
        version: notes[version]
        for version in sorted(found, key=found.__getitem__, reverse=True)
        if (found[version] == last if first is None else first < found[version] <= last)
    }


def _texts(news: Iterable[str]) -> tuple[str, ...]:
    texts = tuple(news)
    # A single text would be taken apart into its letters.
    if isinstance(news, str) or not all(isinstance(text, str) for text in texts):
        raise TypeError("news must be a list of texts")
    return texts


@dataclass(frozen=True)
class Update:
    """An update that is being followed. ``started_at`` is in seconds since the epoch, ``news`` what it brings."""

    name: str
    started_at: float
    news: tuple[str, ...] = ()


@dataclass(frozen=True)
class Report:
    """What ``read`` may return when it knows more than the status.

    ``detail`` is handed to ``notify`` as it is, for example why the update failed. ``news`` replaces what was given at
    the start, when only the end tells what really came."""

    status: Status
    detail: Any = None
    news: tuple[str, ...] | None = None


@dataclass(frozen=True)
class Result:
    """How an update ended. Times are seconds since the epoch.

    ``notified`` is True once ``notify`` has returned. False means nobody can tell whether the message arrived.
    ``news`` is what the update brought: empty unless it is done, so nothing is told as installed that is not.
    ``detail`` comes from :class:`Report`; the store file does not keep it."""

    name: str
    status: Status
    started_at: float
    ended_at: float
    notified: bool = False
    news: tuple[str, ...] = ()
    detail: Any = field(default=None, compare=False)

    def __post_init__(self) -> None:
        # Here, so that it holds however the result was made: also for a row that version 0.1 ended.
        # Not "is not": the status may be the plain text a database column gives.
        if self.status != Status.DONE:
            object.__setattr__(self, "news", ())


class Store(Protocol):
    """Where the updates are kept, for a program that has a database of its own."""

    def running(self) -> Iterable[Update]:
        """The updates that have not ended."""

    def finish(self, result: Result, notify: Callable[[Result], object]) -> Result | None:
        """Record that the update ended and call ``notify``; return the result, with ``notified`` True when the message
        is out. None, and no call, when the update had ended before.

        When ``notify`` writes to the same database, do both in one transaction: if it fails, the update is still running
        and the next check tries again. When it sends to somewhere else, record the end first, or a transaction that
        fails after the sending sends a second message.

        An error raised here does not hold up the other updates; :meth:`Follower.check` raises it at the end."""


class Follower:
    """Follows updates by name, so a restart forgets nothing.

    ``store`` is the path of an SQLite file, or a :class:`Store` of your own.
    ``read(name)`` returns the update's :class:`Status`, or a :class:`Report`. When it raises, or returns anything else,
    the state could not be read this time and the next check asks again.
    ``notify(result)`` is called at most once for each update; with a store of your own, that store decides.
    ``timeout`` is in seconds, counted from the start of the update.
    """

    def __init__(
        self,
        store: str | os.PathLike[str] | Store,
        *,
        read: Callable[[str], Status | Report],
        notify: Callable[[Result], object],
        timeout: float,
    ) -> None:
        # Written this way round so that NaN is refused too.
        if not timeout > 0:
            raise ValueError("timeout must be more than 0 seconds")
        self._file = _File(store) if isinstance(store, (str, os.PathLike)) else None
        self._store: Store = self._file if self._file is not None else store  # type: ignore[assignment]
        self._read = read
        self._notify = notify
        self._timeout = timeout

    def start(self, name: str, news: Iterable[str] = ()) -> bool:
        """Starts following ``name``; ``news`` is what it brings, for the message at the end. Returns False, and changes
        nothing, when that name was started before. Only for a store file: a store of your own adds its updates."""
        return self._own_file().start(Update(name, time.time(), _texts(news)))

    def running(self) -> list[Update]:
        """The updates that have not ended."""
        return list(self._store.running())

    def check(self, now: float | None = None) -> list[Result]:
        """Looks at every running update once, reports those that ended and returns them. Call it at intervals.
        ``now`` is the time in seconds since the epoch, for a caller with a clock of its own.

        An error of the store is raised after every update had its turn; those that ended are then not returned."""
        moment = time.time() if now is None else now
        ended = []
        failed: Exception | None = None
        # A list, so the store is closed again here: read() may take long, and others need the store meanwhile.
        for update in self.running():
            report = self._look(update, moment)
            if report.status is Status.RUNNING:
                continue
            result = Result(
                update.name,
                report.status,
                update.started_at,
                time.time() if now is None else now,
                news=update.news if report.news is None else report.news,
                detail=report.detail,
            )
            # Another process may have seen the same end; only the one that records it reports it.
            try:
                finished = self._store.finish(result, self._notify)
            # The next update gets its turn first: one that fails every time must not keep the others waiting.
            except Exception as error:
                logger.warning("The end of %r could not be recorded or reported.", update.name, exc_info=True)
                failed = failed or error
                continue
            if finished is not None:
                ended.append(finished)
        if failed is not None:
            raise failed
        return ended

    def history(self) -> list[Result]:
        """Every update that ended, oldest first. Only for a store file."""
        return self._own_file().history()

    def _own_file(self) -> _File:
        if self._file is None:
            raise TypeError("start() and history() are for a store file; a store of your own has its own")
        return self._file

    def _look(self, update: Update, now: float) -> Report:
        try:
            answer = self._read(update.name)
            report = answer if isinstance(answer, Report) else Report(answer)
            news = None if report.news is None else _texts(report.news)
            report = replace(report, status=Status(report.status), news=news)
        # read() is the caller's code: whatever it raises must not stop the other updates.
        except Exception:
            logger.warning("The state of %r could not be read.", update.name, exc_info=True)
            report = None
        # An end that was read counts even after the timeout: it is what really happened.
        if report is not None and report.status is not Status.RUNNING:
            return report
        if now - update.started_at < self._timeout:
            return Report(Status.RUNNING)
        # Still running at the last look, or not readable at all: two different answers for the reader.
        return Report(Status.UNKNOWN) if report is None else replace(report, status=Status.TIMED_OUT)


class _File:
    """The updates in an SQLite file."""

    def __init__(self, path: str | os.PathLike[str]) -> None:
        # Absolute, so a later change of the working directory does not start a second, empty store.
        self._path = os.path.abspath(path)
        # Looked at first: a program that may only read the file can still show what is in it.
        with self._open() as db:
            if self._is_ready(db):
                return
        with self._open() as db:
            # Taken before looking again, so two programs that open an old file at once do not both add the column.
            db.execute("BEGIN IMMEDIATE")
            db.execute(
                "CREATE TABLE IF NOT EXISTS updates (name TEXT PRIMARY KEY, status TEXT NOT NULL,"
                " started_at REAL NOT NULL, ended_at REAL, notified INTEGER NOT NULL DEFAULT 0)"
            )
            # A file from 0.1 has no news. The older version can still use the file afterwards.
            if not self._is_ready(db):
                db.execute("ALTER TABLE updates ADD COLUMN news TEXT NOT NULL DEFAULT '[]'")

    @staticmethod
    def _is_ready(db: sqlite3.Connection) -> bool:
        return "news" in [column[1] for column in db.execute("PRAGMA table_info(updates)")]

    def start(self, update: Update) -> bool:
        with self._open() as db:
            added = db.execute(
                "INSERT INTO updates (name, status, started_at, news) VALUES (?, ?, ?, ?)"
                " ON CONFLICT (name) DO NOTHING",
                (update.name, Status.RUNNING.value, update.started_at, json.dumps(update.news)),
            )
            return added.rowcount == 1

    def running(self) -> list[Update]:
        with self._open() as db:
            rows = db.execute(
                "SELECT name, started_at, news FROM updates WHERE status = ? ORDER BY started_at, name",
                (Status.RUNNING.value,),
            ).fetchall()
        return [Update(name, start, tuple(json.loads(news))) for name, start, news in rows]

    def finish(self, result: Result, notify: Callable[[Result], object]) -> Result | None:
        # The end is recorded before anything is sent. Only one caller changes the row, so only one sends the message,
        # and a crash while sending leaves ``notified`` at 0 instead of a second message.
        with self._open() as db:
            claimed = db.execute(
                "UPDATE updates SET status = ?, ended_at = ?, news = ? WHERE name = ? AND status = ?",
                (
                    result.status.value,
                    result.ended_at,
                    json.dumps(result.news),
                    result.name,
                    Status.RUNNING.value,
                ),
            )
            if claimed.rowcount != 1:
                return None
        try:
            notify(result)
        # Not tried again: the message may have arrived before the error.
        except Exception:
            logger.exception("Reporting %r failed; the message may or may not have arrived.", result.name)
            return result
        with self._open() as db:
            db.execute("UPDATE updates SET notified = 1 WHERE name = ?", (result.name,))
        return replace(result, notified=True)

    def history(self) -> list[Result]:
        with self._open() as db:
            rows = db.execute(
                "SELECT name, status, started_at, ended_at, notified, news FROM updates WHERE status != ?"
                " ORDER BY ended_at, name",
                (Status.RUNNING.value,),
            ).fetchall()
        return [
            Result(name, Status(status), start, end, bool(sent), tuple(json.loads(news)))
            for name, status, start, end, sent, news in rows
        ]

    @contextmanager
    def _open(self) -> Iterator[sqlite3.Connection]:
        """One transaction on a connection of its own, so threads and processes can share the file."""
        # Seconds to wait for another process that is writing.
        db = sqlite3.connect(self._path, timeout=30)
        try:
            # Commits, or rolls back on an error. It does not close the connection; that is what finally is for.
            with db:
                yield db
        finally:
            db.close()
