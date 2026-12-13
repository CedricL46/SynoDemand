# Release preparation

No publication is automatic. The development checkout currently uses the repository name `SynoDemand`. The intended public slug is `synology-on-demand-linux`. Keep the existing remote until a repository change is explicitly authorized.

## Proposed GitHub metadata

**SynoDemand — Synology On-Demand Files for Linux**

Your NAS files, local when you need them.

> Open-source Synology NAS on-demand files for Linux. Browse files without downloading everything, cache on access, and keep files offline. Built for Arch Linux, CachyOS, and KDE Plasma.

Suggested topics include `synology`, `synology-drive`, `linux`, `archlinux`, `cachyos`, `nas`, `webdav`, `fuse`, `kde`, `dolphin`, `on-demand`, `files-on-demand` and `offline-files`.

## Before a release

- Repeat exact-name searches on GitHub for both repository names, check availability under the intended owner and check the package name on PyPI and Arch. Preliminary searches found no obvious exact indexed collision. This does not reserve the names.
- Review [Synology's trademark terms](https://www.synology.com/en-us/company/legal/terms_conditions) and obtain advice if needed. Use plain descriptive compatibility references, retain the independent project disclaimer and avoid vendor logos or endorsement claims.
- Complete the [verification matrix](verification.md). Record DSM, WebDAV Server, CachyOS, Python and kernel versions along with any limitations. Verify a clean package build, virtual environment installation and uninstall.
- Review the staged file list for credentials, private URLs, personal filenames and runtime databases. Review configuration defaults, failure recovery, release changes, source checksums and license files.
- Synchronize the Python and Arch versions, source digest, changelog, project URL and release notes. Tagging, pushing, publishing a release, publishing to a Python index and submitting to the AUR each require explicit authorization.
