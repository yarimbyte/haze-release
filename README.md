# 🚀 haze-release

[🇹🇷 Türkçe](docs/README.tr.md)

Says what a software update brings, follows it and reports once how it ended.

"Update started" is not a result. This package waits for the real end, tells it apart from the others and reports it one
time, also when the computer restarts in between.

## Is it for you?

- You update a website, a server or a home system and walk away from the screen
- You want one message in chat, not ten
- You want that message to say what is new, not only a version number
- You have been told "done" by a script that had only started

## Install

Python 3.10 or newer, no other dependency:

```sh
pip install "haze-release @ git+https://github.com/yarimbyte/haze-release@v0.2.0"
```

## Use

You write two small functions: `read` says where the update stands, `notify` sends the news. In this example the update
script writes `running`, `done`, `failed` or `rolled_back` into `site-2.4.txt`:

```python
import time
from pathlib import Path

from haze_release import Follower, Status


def read(name):
    # Your source: a file, a web address, the GitHub API ...
    return Status(Path(f"{name}.txt").read_text().strip())


def notify(result):
    # Your channel: chat, mail, a phone notification ...
    print(f"{result.name}: {result.status}")


follower = Follower("releases.db", read=read, notify=notify, timeout=3 * 60 * 60)
follower.start("site-2.4")

while True:
    follower.check()
    time.sleep(30)
```

You do not need a loop of your own: calling `check()` from cron or from a timer in your app works the same.

The example above, run once to the end and then started again. `history.py` is a few lines that print
`follower.history()`:

![A terminal: the update is reported as done once, and nothing is reported after a restart](docs/images/terminal.png)

## Before and after: what is new

Give the notes of your versions and the two version numbers. `whats_new` picks what comes in between, newest first.
Hand it to `start()`, in place of the `start()` above:

```python
from haze_release import whats_new

notes = {
    "2.3": ["Pages load faster"],
    "2.4": ["Search finds typos", "Dark mode"],
}
coming = [line for lines in whats_new(notes, old="2.3", new="2.4").values() for line in lines]
print("Coming:", ", ".join(coming))  # Coming: Search finds typos, Dark mode

follower.start("site-2.4", news=coming)
```

When the update ends, `notify` finds them in `result.news`. They are there only when it is `done`: a failed or rolled
back update brought nothing.

`read` can also say why. Return `Report(Status.FAILED, detail="disk full")` instead of the status alone, and `notify`
finds it in `result.detail`. The file does not keep the detail, so `history()` does not show it.

## How an update can end

| Status | Meaning |
|---|---|
| `Status.DONE` | It finished |
| `Status.FAILED` | It failed |
| `Status.ROLLED_BACK` | It failed and the old version is back |
| `Status.TIMED_OUT` | It was still running when `timeout` was over |
| `Status.UNKNOWN` | Its state could not be read when `timeout` was over |

`read` returns `Status.RUNNING` while the update runs. When `read` raises an error or returns something else, that is
logged and the next `check()` asks again.

## Good to know

- **One name, one update.** `start()` returns `False` for a name it has seen before, and changes nothing. Give a second
  try a new name, such as `site-2.4-retry`.
- **At most one message.** The end is saved before `notify` is called. If `notify` raises an error or the power goes out
  while it runs, the message is not sent again, because it may have arrived. So a message can be lost, but it never comes
  twice. If your channel needs retries, do them inside `notify`.
- **Nothing is hidden.** `follower.history()` lists every update that ended; `notified` is `False` where nobody knows
  whether the message arrived.
- **It only watches.** It runs no command, installs nothing and opens no network connection. Your two functions do what
  you write in them.
- **Your own database.** Instead of a file path you can pass an object with the two methods of `Store`: `running()`
  lists the updates that have not ended, `finish(result, notify)` records an end and calls `notify`. When the message
  goes into the same database, do both in one transaction, and one that fails is sent by the next `check()`. You add and
  list the updates yourself then; `start()` and `history()` are for the file.
- Several programs on one computer can use the same store file. Do not put it on a network drive.

## Taking part

[CONTRIBUTING.md](CONTRIBUTING.md) explains how a change gets in, [SECURITY.md](SECURITY.md) how to report a security
problem, and [CHANGELOG.md](CHANGELOG.md) what changed. Licensed under the [Apache License 2.0](LICENSE).

More projects and videos: [yarimbyte](https://github.com/yarimbyte) · [YouTube](https://www.youtube.com/@yarimbyte) · [Instagram](https://www.instagram.com/yarimbyte)
