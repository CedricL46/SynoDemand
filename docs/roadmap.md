# Roadmap

| Milestone | Current work | Exit criteria |
| --- | --- | --- |
| 1 · Read-only access | Python package, index, hydration, FUSE and CLI implemented | Clean CachyOS installation, live HTTPS, real mount and DS918+ checks pass |
| 2 · Offline use | Pinning, inheritance, eviction, conflict preservation and recovery implemented | Reboot, offline and disk-pressure checks pass on target hardware |
| 3 · Plasma | Service menu, local control, native overlay and user unit implemented | Live Dolphin, notification, wallet and login tests pass |
| 4 · Distribution | Source package, Arch recipe, CI and release checklist prepared | Clean package build and release review complete |

## Future synchronization

Any writable design requires a separate safety review and explicit authorization. It needs durable local change journals, upload queues, atomic-save handling, strong remote revision checks, conflict preservation, interrupted upload recovery, deletion policies and offline editing tests. Start with a dedicated isolated test folder. A production NAS must never be the first target.
