# Arch package

This developer recipe builds a local snapshot from the current committed tree. It does not require a GitHub release. The pure Python package includes the Dolphin service menu and a disabled user service. The optional [native overlay](../../docs/kde.md) is a separate build.

Use a clean checkout and an ordinary account with Arch build tools. For a local build, review the current PKGBUILD dependency arrays. Install missing dependencies through a full system upgrade only after authorizing the transaction. A clean build environment needs `base-devel`, Git and the runtime, build and test dependencies. Leave any activated Python environment before running makepkg.

```fish
bash packaging/arch/source.sh
cd build/arch
makepkg --verifysource
makepkg --clean
makepkg --packagelist
```

Inspect the package contents with `pacman -Qlp` and a chosen package filename. Install an approved artifact with your normal Arch package manager. Installation does not automatically enable a service. Run `synodemand doctor` as your regular user.

The source helper fixes the archive time, mode mask and prefix. Git archives the committed tree without a commit ID header. Local edits are excluded. The digest covers the Python package, tests, licensing, docs and integrations. When changing those sources, commit and review the changes, regenerate the tar and update `sha256sums` in the recipe after checking the diff. Never skip the checksum. Keep the helper, Python version and Arch version in sync for release candidates.

Use [Arch Python package guidelines](https://wiki.archlinux.org/title/Python_package_guidelines) and [PKGBUILD(5)](https://man.archlinux.org/man/PKGBUILD.5.en). Validate in a clean chroot and review namcap findings before any public distribution. The package check excludes kernel mounts, which must run separately in an ordinary FUSE-capable session.
