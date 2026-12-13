# Filesystem semantics

## Reads and refresh

The mount is read-only, user-only, non-executable, `nodev` and `nosuid`. Regular files report their logical remote size even when no local bytes exist. Enumeration returns only directory information from the last committed index. Names must be safe, unambiguous UTF-8 components.

`refresh` scans every configured root with depth-one PROPFIND requests while unmounted. It requests HEAD metadata when a listing lacks a strong ETag. An incomplete response, permission failure, inconsistent metadata, unsafe path or failed subtree scan aborts the entire snapshot. A complete scan is an observation over time. WebDAV provides no NAS-wide point-in-time snapshot here.

Reading a nonempty range requests a complete local object if one is missing. The initial transfer can take time. Subsequent seeks use positional reads. A known complete object needs no network revalidation until the namespace changes. A remote edit after indexing can cause a new read to fail with `ESTALE`. Cached content continues to represent the indexed revision.

## Verify your server

[HTTP If-Match](https://www.rfc-editor.org/rfc/rfc9110.html#section-13.1.1) requires strong comparison. Synology's general WebDAV documentation does not specify the exact validator behavior of every DSM and WebDAV Server combination. Test a small existing, non-sensitive file on your endpoint after indexing.

```fish
synodemand connect --probe-file 'Docs/check.txt'
```

This opt-in test sends a deliberately mismatched conditional GET and expects HTTP 412. It then reads a matching revision up to 1 MiB and verifies the returned ETag and byte count. It does not cache the probe or modify the NAS. A successful probe describes that resource at that time. It cannot prove that the server never reuses validators.

A weak tag, missing tag after HEAD, changed response tag, unexpected encoding, partial response or inconsistent size prevents publication. Modification time and size alone cannot identify a safe revision. Whole-file hydration, strict ETag requirements and the lack of range downloads are current compatibility limits.

## Pins and disk pressure

A file or directory policy persists across restarts. The nearest explicit policy wins. An explicit child exception survives a later parent policy change. New files under a pinned directory inherit the policy when refresh commits. Filling missing pins runs afterward with bounded concurrency. Download failures leave the new index visible and the affected pins incomplete.

`pin --offline` records intent while unmounted and reports unavailable files. On an already mounted tree use `pin`, which follows the owner's network mode. Repeat a pin or refresh online to retry failures. A pin reports complete availability only for a validated local object.

The default 10 GiB budget covers published bytes. Least recently used eligible objects are evicted only after validating the incoming file. Temporary space must be available above the configured reserve. When a file does not fit, free unprotected copies or increase the budget. A failed offline read cannot initiate eviction.

## Conflicts

If a successful refresh observes a changed or removed pinned copy, its old bytes, size and timestamp stay visible at the original virtual path. The protected revision survives unpinning until explicit resolution. A file/directory type collision that cannot preserve the old tree safely aborts publication.

```fish
synodemand status --issues --json
synodemand status 'Docs/report.pdf'
synodemand unmount
synodemand refresh
synodemand resolve --accept-remote 'Docs/report.pdf'
```

Omit the unmount command if already stopped. Inspect the latest indexed change first. If you want to retain the old version independently, copy it from the mount into a separate local directory before resolution. For a pinned replacement, the new content must fit alongside the old version and finish verification before switching. Accepting a deletion removes the visible file. The old object becomes eligible for local eviction. No remote request can delete or replace NAS content.

## Status and errors

`status --issues` lists six affected paths per page. Pass `--after N` using the returned `next_after` value within the same snapshot. A per-file status includes availability, conflict, byte count, current download progress and any recorded failure.

| Result | Meaning |
| --- | --- |
| Exit 0 | Successful command |
| Exit 1 | Operation failed or doctor found a missing mount prerequisite |
| Exit 2 | Invalid CLI usage |
| Exit 3 | Pin or refresh finished with failed pins or unresolved pin conflicts |
| `EROFS` | Attempt to mutate the mount |
| `ENETUNREACH` | Content unavailable offline |
| `ESTALE` | Revision unavailable or changed |
| `ENOSPC` | Disk, reserve or budget limit |
| `EACCES` | Authentication, TLS or access failure |
| `EIO` | Incomplete transfer, local damage or I/O failure |
