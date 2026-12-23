# Changelog

Versions follow semantic versioning. The version is in `VERSION` and in the git tag (`v0.1.0`).

## Unreleased

## 0.2.0

Programs written for 0.1 and their store files keep working. An old file gets a column the first time it is opened, so
that once it has to be writable.

- `whats_new()` picks the notes between two versions; going back to an older version brings nothing new.
- `start()` takes the news an update brings. The result carries it only when the update is done, so nothing is told as
  installed that is not.
- `read` may return a `Report`: the status with a detail, such as why it failed, that reaches `notify`.
- `running()` lists the updates that have not ended.
- A program with its own database can keep the updates there: pass a `Store`. With one transaction for the end and the
  message, no message is lost.
- `check(now=...)` for a caller with a clock of its own.

## 0.1.1

The package is unchanged.

- The README shows a real run as a picture.

## 0.1.0

First version.

- Follows updates by name and tells apart done, failed, rolled back, timed out and unknown.
- Reports each end at most once, also after a restart and with several programs on one store.
- `history()` shows the updates that ended and whether their message was sent.
