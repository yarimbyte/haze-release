# 🚀 haze-release

[🇹🇷 Türkçe](docs/README.tr.md)

Follows a software update and reports once how it ended.

> 🚧 **In progress: there is no code here yet.** A first version already runs in our own setup; we are turning it into
> something you can install.

## Is it for you?

- You update a website, a server or a home system and walk away from the screen
- You want one message in chat, not ten
- You have been told "done" by a script that had only started

## What it will look like

```text
10:41  update started        (no message)
10:46  failed, rolled back   "Version 2.4 failed, 2.3 is running again."
```

## How it will behave

- Tells apart done, failed, rolled back, timed out and unknown.
- Reports each result once, also after a restart.
- Only watches: it cannot run commands or install anything.

Built with: Python

The code, its license and an installation guide will arrive together. Have a case it should cover? Open an issue, in
English or Turkish.

More projects and videos: [yarimbyte](https://github.com/yarimbyte) · [YouTube](https://www.youtube.com/@yarimbyte) · [Instagram](https://www.instagram.com/yarimbyte)
