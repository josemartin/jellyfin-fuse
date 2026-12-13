# Contributing

Issues and pull requests are welcome. For larger changes, please open an issue first to
discuss the idea.

## Setup

```bash
sudo apt install fuse3 libfuse3-dev pkg-config python3-venv   # Debian/Ubuntu
python3 -m venv .venv && . .venv/bin/activate
pip install -e . ruff
```

## Checks

```bash
ruff check .
python -m unittest discover -s tests -v
```

- `tests/test_core.py` and `tests/test_config.py` need neither FUSE nor a real server: they
  use a small fake Jellyfin server in the test process.
- `tests/test_mount.py` mounts the filesystem for real against that fake server. It is skipped
  when `/dev/fuse` is not usable (containers without FUSE, for instance).

CI runs both on Python 3.10 to 3.13.

## Guidelines

- Keep `core.py` free of FUSE so it stays testable anywhere.
- Never put secrets (tokens, passwords, API keys) in URLs or log messages.
- The filesystem is read-only by design; write support is out of scope.
- Add a test for every behaviour change, and a line to `CHANGELOG.md` under "Unreleased".
