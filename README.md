# SynoDemand — Synology On-Demand Files for Linux

**Your NAS files, local when you need them.**

SynoDemand presents selected Synology NAS folders in a read-only Linux filesystem. Browse filenames, sizes and timestamps in Dolphin, open files to download them, and pin a folder before travelling. The last successful index and complete local copies survive a restart.

SynoDemand is an independent, unofficial project. It uses HTTPS WebDAV. Synology Drive Client and the native Synology Drive protocol are separate products and technologies. SynoDemand has no affiliation with Synology Inc.

> **Development preview · 0.1.0.dev0**
> The Python implementation has automated coverage for indexing, reads, offline policies and failures. The KF6 plugin has a native load test. A real FUSE mount, live Dolphin session and DS918+ compatibility still need verification. Use a dedicated read-only NAS account and a small test folder.

## What works in the implementation

| Action | Behavior |
| --- | --- |
| Refresh | Scans selected roots and publishes one SQLite snapshot. An incomplete scan keeps the old tree. |
| Browse | Metadata comes from SQLite. Directory listing, lookup, stat and opening a handle do not fetch file bodies. |
| Read | The first content read streams a complete revision to disk. Subsequent reads and seeks use the local object. |
| Keep Offline | Persists a file or recursive folder policy. A later refresh also downloads new inherited pins. |
| Allow Eviction | Removes retention at the selected path. Existing bytes remain eligible for reuse. |
| Free Local Space | Releases eligible local objects. Pinned files, active readers and unresolved conflicts stay protected. |
| Disconnect | The last index and complete cached files remain accessible. A missing copy returns an error. |

Only `PROPFIND`, `HEAD` and `GET` are allowed. Remote writes, uploads, two-way synchronization, live namespace changes and offline editing are outside this release.

## A Synology Drive alternative for Arch Linux and CachyOS

If you are looking for Synology Drive on-demand sync on Linux, SynoDemand covers the browsing, download-on-read and offline access parts of that workflow. A WebDAV FUSE mount exposes ordinary paths to Linux applications. Folder selection limits the visible tree, while pins control which files stay on disk. Traditional selective sync also replicates changes between devices, which SynoDemand does not do.

The primary targets are CachyOS and Arch Linux with Python 3.11 or newer and FUSE 3. KDE Plasma 6 and Dolphin integration are optional. Other Linux distributions are unverified.

## NAS requirements

1. Install and enable [Synology WebDAV Server](https://www.synology.com/en-us/dsm/7.3/software_spec/webdav) and configure HTTPS. Check the actual port, certificate and share paths in your DSM environment.
2. Grant a dedicated account read access to the selected folders. Use a direct LAN or Tailscale endpoint whose certificate matches its hostname.
3. Confirm that the server supports Basic authentication over HTTPS, strong ETags and conditional GET. A missing reliable validator blocks a new download. See [revision verification](docs/filesystem-semantics.md#verify-your-server).

## Install and mount

Start in a checkout. Follow the [CachyOS](docs/installation-cachyos.md) or [Arch Linux](docs/installation-arch.md) dependency instructions first. These Fish commands use the distribution's Python dependencies in a private virtual environment.

```fish
python -m venv --system-site-packages .venv
source .venv/bin/activate.fish
python -m pip install --no-index --no-build-isolation .
synodemand doctor
synodemand configure
synodemand connect
synodemand refresh
synodemand mount
```

At the folder prompt enter a mapping such as `Docs=/Shared/Documents`, substituting a real WebDAV path. Each alias appears at the top level of the combined mount. The default mountpoint is `~/SynoDemand`. The mount command stays in the foreground.

The default login uses a hidden terminal prompt. Use `synodemand configure --wallet` for an optional desktop Secret Service entry. See the [configuration guide](docs/configuration.md) and [example TOML](examples/config.example.toml).

## Work offline

In a second Fish terminal in the checkout, activate the same environment. Replace the example paths with your selected aliases.

```fish
source .venv/bin/activate.fish
synodemand pin Docs
synodemand status Docs --json
synodemand status --issues
synodemand cache status
synodemand unmount
synodemand mount --offline
```

Check that the folder has zero incomplete pins and conflicts before relying on it offline. An offline mount never asks for a password or contacts the NAS. To refresh the index, unmount first.

```fish
synodemand unpin Docs
synodemand free-space Docs
```

`synodemand cache clean` releases eligible objects across the entire current connection. A changed or deleted pinned file keeps its local version until you explicitly [resolve the conflict](docs/filesystem-semantics.md#conflicts).

## KDE Plasma and Dolphin

The [desktop guide](docs/kde.md) covers four service-menu actions, the optional KF6 overlay plugin and the opt-in systemd user unit. Preview generators, Baloo, media probes, antivirus programs and backup tools may open file contents. Exclude just the mount from content indexing and disable previews there to avoid surprise transfers.

## Safety and limitations

- The default content budget is 10 GiB with a 2 GiB free-space reserve. Temporary transfers need extra space. A single file must fit the budget.
- The first byte can take as long as a complete download. Cached data and metadata are stored locally without application-level encryption.
- The tree is a snapshot. Remote changes become visible after an explicit successful refresh. A server that omits or misuses revision tags can limit access.
- Run as an ordinary user. Keep the mountpoint empty, private and separate from SynoDemand storage. Never put passwords in a URL, shell command, TOML file or issue.

Read [security](docs/security.md), [filesystem semantics](docs/filesystem-semantics.md) and [architecture](docs/architecture.md) before using valuable data.

## Troubleshooting

| Symptom | First check |
| --- | --- |
| Mount fails | Run `synodemand doctor --json`. Check `/dev/fuse`, `fusermount3`, pyfuse3 and directory permissions. |
| Login or TLS error | Check the direct HTTPS URL, NAS permissions, hostname and private CA. Keep certificate verification enabled. |
| Refresh refuses to run | Unmount first. Review `synodemand status` for the last successful refresh. |
| A file will not open | Run `synodemand status Docs/path` and inspect its revision, disk and availability errors. |
| Pin incomplete | Inspect `synodemand status --issues`, check space and connectivity, then repeat the pin. |
| Index damaged | Stop the owner and preserve the complete data directory. Follow [recovery guidance](docs/security.md#recovery). |

## Contributing and license

See [CONTRIBUTING.md](CONTRIBUTING.md) for tests and development, [SECURITY.md](SECURITY.md) for reporting vulnerabilities, [CHANGELOG.md](CHANGELOG.md) for changes and the [roadmap](docs/roadmap.md) for planned work.

Released under the [MIT License](LICENSE). Synology and Synology Drive are trademarks of their respective owners.
