# Architecture

SynoDemand has a single foreground mount owner. The CLI can also operate on the store while unmounted. A non-blocking exclusive Linux file lock on the private application data directory serializes these owners.

## Data flow

```text
Dolphin / applications
        │  lookup, readdir, getattr, open, read
        ▼
pyfuse3 + Trio ──── SQLite visible tree and retention policies
        │                 ▲
        │ first read      │ explicit unmounted refresh
        ▼                 │
persistent objects ◀── HTTPS WebDAV
        ▲
CLI ─── private Unix socket ─── KDE actions / status overlays
```

- `config`, `paths` and `credentials` validate the local directories, reject ambiguous URL paths, isolate connection identities and acquire secrets.
- `webdav` holds one HTTPX async client. A bounded streaming XML parser produces an entry at a time. Directory enumeration never uses a GET. Conditional GET yields chunks up to 128 KiB.
- `database` walks a disk-backed queue of discovered directories. Staging, conflict preservation, pin inheritance and publication share one SQLite transaction. The previous remote and visible tables survive rollback. SQLite uses full synchronous durability.
- `cache` coordinates transfers by path, strong ETag and size. It protects open revisions, applies the logical disk budget and records incomplete pins and errors. Blocking file reads, streaming writes, checksum checks and file fsync use worker threads.
- `filesystem` uses the stable inode numbers of the mounted snapshot. Directory cookies resume after the last accepted inode. Each file handle captures a specific revision. The tree changes only while unmounted.
- `service` and `control` dispatch bounded JSON requests to the owner. `cli` supplies commands, diagnostics and exit codes. The optional native overlay queries only local status.

## Storage protocol

Each connection has an `index.sqlite3` and `objects/` under its private data directory. Files on disk use opaque random identifiers. A transfer starts in a private `.part` file. Publication requires the expected revision, successful stream completion and the exact length. A SHA-256 digest records the received bytes for subsequent local integrity checks.

The owner flushes and fsyncs the temporary file, journals the identifier, renames the object and fsyncs the directory. A transaction installs the reference and marks any eviction victims for removal. Unlinking follows the commit. Restart cleanup handles unfinished staging and journaled removals. Unknown or damaged objects are retained for investigation.

Logical content accounting excludes staging space, filesystem overhead, metadata, preserved damaged objects, snapshots and inactive connection stores. The free-space check includes remaining bytes reserved by concurrent downloads.

## Local control interface

`$XDG_RUNTIME_DIR/synodemand/control.sock` is a mode-0600 Unix stream socket in a private directory. Each connection carries one newline-terminated JSON request and response. Both ends check Linux peer credentials. The server limits requests to 64 KiB and checks the active connection identity for user operations.

The optional overlay first discovers the mountpoint using an empty batch. A batch of at most 32 virtual paths returns only local availability states. The Qt plugin checks the server UID, returns its cached answer immediately and emits `overlaysChanged` when fresh data arrives. The protocol is internal. Use `--json` on the CLI for automation.
