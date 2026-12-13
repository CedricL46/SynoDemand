# Security and recovery

## Boundaries

Use a least-privilege read-only NAS account. The mount denies mutations and implements a WebDAV method allowlist of PROPFIND, HEAD and GET. The application has no upload, delete, rename or synchronization queue. Treat remote files as untrusted even when the NAS belongs to you. A no-execute mount cannot protect against intentionally passing a downloaded script to an interpreter.

HTTPS requires hostname validation and a trusted CA. Provide an administrator-verified private CA bundle when necessary. Prefer a LAN or Tailscale hostname already covered by the certificate. Avoid exposing the NAS directly to the public internet. SynoDemand follows no redirects, ignores proxy environment settings for HTTPX and never accepts credentials embedded in the endpoint URL.

Use the hidden terminal prompt or explicitly opt into the desktop Secret Service. Keep passwords out of environment variables, issue reports, screenshots, config files and command arguments. A wallet session is trusted with the secret. The optional desktop service needs the wallet unlocked before it can connect.

## Local data

- Persistent content is stored below `$XDG_DATA_HOME/synodemand`, normally `~/.local/share/synodemand`. Configuration and runtime control live in separate private XDG directories.
- Metadata includes endpoint, username, remote paths and revision tags. Content is stored as ordinary local bytes. Use encrypted local storage and understand what your backups and snapshots retain.
- The local account and processes running under that UID are trusted. The socket checks peer UIDs and has no network listener. Never start the filesystem as root or grant `allow_other`.
- Root confinement and same-origin checks reject traversal, invalid percent encodings, cross-origin hrefs, duplicate paths and unsupported resource types. XML forbids DTDs and entity expansion. The maximum listing is 64 MiB per folder, with limits on element depth, property text and response count.
- SHA-256 detects accidental changes when a cached object is first used in a process. It cannot authenticate a malicious NAS or a compromised local account.

## Recovery

1. Stop any user service and ensure the mount owner has exited. On a stale FUSE mount, verify the exact path and owner with `findmnt --mountpoint "$HOME/SynoDemand"` before using `fusermount3 -u "$HOME/SynoDemand"`. Avoid forced or lazy unmounts while readers are active.
2. Preserve the whole affected connection directory, including SQLite sidecars and objects, before attempting repairs. Keep backups private and check free space first.
3. Normal restart lets SQLite roll back interrupted transactions. The content journal cleans up unfinished transfers. Missing, truncated and checksum-invalid copies are marked unavailable. Re-pin them online after checking the remote revision.
4. If SQLite integrity checks fail, the application refuses to use the damaged index. Restore a known-good matching store or investigate a copy separately. Never delete the only index or change a store identity to force reuse.
5. Unreferenced damaged bytes and Btrfs snapshots may consume disk space outside the logical budget. Review them independently. Keep separate backups of irreplaceable files.

For suspected vulnerabilities follow [the private reporting policy](../SECURITY.md).
