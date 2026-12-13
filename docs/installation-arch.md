# Install on Arch Linux

Use the distribution's Python and native [pyfuse3](https://archlinux.org/packages/extra/x86_64/python-pyfuse3/), [Trio](https://archlinux.org/packages/extra/any/python-trio/) and FUSE 3 packages. Check repository versions and local device access first.

```fish
pacman -Si python-pyfuse3 python-trio python-httpx
python --version
fusermount3 --version
ls -l /dev/fuse
```

The following optional administrative command performs a full system upgrade and installs runtime and local wheel-building dependencies. Review the transaction and follow Arch upgrade guidance before authorizing it. Skip it when dependencies are already present. Never refresh package databases alone or install into system Python with pip.

```fish
sudo pacman -Syu --needed python fuse3 python-pyfuse3 python-trio python-httpx python-click python-defusedxml python-tomlkit python-setuptools python-wheel python-secretstorage
```

From the repository root, run as an ordinary user in Fish.

```fish
python -m venv --system-site-packages .venv
source .venv/bin/activate.fish
python -m pip install --no-index --no-build-isolation .
synodemand --version
synodemand doctor --json
synodemand configure
synodemand connect
synodemand refresh
synodemand mount
```

If venv could not bootstrap pip, install the distribution's `python-pip` in a full upgrade and recreate the virtual environment. If user-site packages shadow Arch packages, use a clean shell with `PYTHONNOUSERSITE=1`. Recreate the environment after a Python minor-version upgrade.

The [local Arch package recipe](../packaging/arch/README.md) also supplies system-wide launcher paths, service menus and a disabled user unit. No package publication or automatic service enablement is involved.

## Remove the local installation

Stop any user service you enabled, unmount and deactivate the environment. Remove only the dedicated virtual environment or uninstall the local package with the system package manager. Review the configuration, saved secret and persistent data separately. Uninstalling software should never discard pinned content.
