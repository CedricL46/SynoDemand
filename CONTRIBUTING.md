# Contributing to SynoDemand

Start with [the architecture](docs/architecture.md) and [filesystem semantics](docs/filesystem-semantics.md). Keep changes small and test observable behavior, especially failure and restart paths. Keep design explanations in Markdown and make Python names and control flow carry their intent.

## Development

Use a private virtual environment. The following Fish commands assume the native FUSE headers, pkg-config, a compiler, OpenSSL and Python development files are available. The Arch package `python-pyfuse3` avoids building the extension locally.

```fish
python -m venv --system-site-packages .venv
source .venv/bin/activate.fish
python -m pip install -e '.[dev,wallet]'
ruff format src tests
ruff check src tests
mypy src/synodemand
pytest -rs
python -m build
```

Run the relevant tests after each meaningful change. Keep the [verification layers](docs/verification.md) separate and list skipped tests. Tests use temporary XDG paths, synthetic files and a controlled WebDAV service. Run FUSE tests as a regular user. Avoid testing writes on a real NAS.

The local Arch recipe pins a source archive. After changing files included in the archive, review the new source digest and update the [recipe](packaging/arch/README.md) in a separate packaging commit.

## Pull requests

Describe the user-facing change, risks, regression tests, remaining limitations and any new dependencies. Update documentation and the unreleased changelog. Avoid unrelated cleanup. Keep remote write operations out of this branch. Changes to authentication, retention, conflict handling or file publication need tests covering interruption and data preservation.

Never attach real NAS URLs, credentials, database files, private filenames or production transfer logs. Follow [SECURITY.md](SECURITY.md) for sensitive reports.
