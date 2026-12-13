# Read-only verification checklist

Treat each row as a separate result. Automated callback tests cannot establish kernel or NAS compatibility.

| Layer | Evidence to collect |
| --- | --- |
| Unit and mock WebDAV | `pytest -m 'not https and not fuse' -rs`. Includes malformed responses, bounded memory, cancellation, mock failures, policy inheritance and crash rollback. |
| Loopback HTTPS | `pytest -m https -rs`. Uses a temporary certificate and a read-only service on 127.0.0.1. No NAS account required. |
| Linux FUSE | `pytest -m fuse -rs`. Run as an ordinary user with pyfuse3 and working `/dev/fuse`. Temporary online and offline mounts exercise real system calls and cleanup. |
| KDE | Build and test the [native plugin and service menu](kde.md). Then check actual Dolphin behavior in a graphical session. |
| Synology | Record the DSM and WebDAV Server versions, trust configuration, response status and redacted transfer counts. Keep credentials, hostnames and content private. |

## DS918+ acceptance

1. Use a dedicated account with read-only access to a small folder containing two known files. Disable previews and exclude this mount from indexing. Do not create, modify or delete NAS files during these checks.
2. Run `doctor`, `connect`, `refresh` and the explicit [revision probe](filesystem-semantics.md#verify-your-server). Use the correct alias and file path.
3. Mount and inspect filenames, sizes and timestamps in Dolphin. Compare transfer logs before and after browsing. Check that metadata alone caused no file GET.
4. Read one uncached file and compare its checksum with a known value. Reopen it and confirm the second read needs no GET. Seek within the file and confirm the bytes match.
5. Pin that file. Unmount, restart with `mount --offline` and verify the pinned copy. The other online-only file must return a clear error. Check statuses with `status --json`.
6. Confirm pin and release actions in Dolphin. Unpin and explicitly release the first file only when desired. Confirm it remains indexed and unchanged remotely.
7. After unmounting, confirm the private control socket is gone and `findmnt` shows no SynoDemand mount. Reboot and repeat the offline mount. Record any skipped or failed item.

Remote-change scenarios and attempted mutations belong exclusively in the controlled test fixture. Never send destructive methods to the production NAS.
