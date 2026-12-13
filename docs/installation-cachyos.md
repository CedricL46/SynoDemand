# Install on CachyOS

CachyOS can supply optimized builds of the native Python and FUSE packages. Use the repository priority already configured on your system. Check what pacman would select on this machine.

```fish
pacman -Si python python-pyfuse3 python-trio fuse3
pacman -Q plasma-workspace dolphin kio
pkg-config --modversion fuse3
```

Follow the [Arch installation procedure](installation-arch.md) using the system Python interpreter. A separately installed `python3.11` cannot load a pyfuse3 extension built for Python 3.14. A partial system upgrade can leave compiled extensions unusable.

A typical Plasma setup uses the default `~/SynoDemand` mount and an optional unlocked KWallet Secret Service. In Fish, activate the environment in each new terminal with `source .venv/bin/activate.fish`. After the foreground mount starts, open the mount in Dolphin from another terminal.

```fish
dolphin "$HOME/SynoDemand"
```

Use the [Dolphin setup guide](kde.md) before browsing a large share. On a Btrfs system, snapshots can retain blocks after cache eviction. Keep sufficient space for the free-space reserve, downloads, SQLite transactions and snapshots. No changes to Btrfs, encryption, kernel, firewall or Tailscale settings are required by SynoDemand.

For a reliable first test, select a small folder, disable its previews, confirm the server's conditional requests and compare the first and second read with [the verification checklist](verification.md).
