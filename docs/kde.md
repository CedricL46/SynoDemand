# KDE Plasma and Dolphin

## Avoid unwanted transfers

A metadata request is local. A content read by a preview generator or search indexer has the same effect as a read by an editor.

- Open the mount in Dolphin and turn off **Show Previews** there. Use per-folder view settings. Check the information panel and other content preview plugins too.
- In Plasma System Settings, open **File Search** and exclude just the mountpoint from Baloo indexing. Keep indexing enabled elsewhere. Labels vary between Plasma releases.
- Exclude the mount from content-scanning backup jobs. Back up the actual NAS through a separate validated process.

## Service menu

The Arch package supplies a [KDE KIO service menu](https://develop.kde.org/docs/apps/dolphin/service-menus/). For a source install, ensure the CLI is available to the graphical session. The commands below generate a user-local menu pointing to this checkout's virtual environment. Run them from a checkout with a simple absolute path without quotes, percent signs or shell metacharacters.

```fish
set menu "$HOME/.local/share/kio/servicemenus"
mkdir -p "$menu"
sed "s|=synodemand|=$PWD/.venv/bin/synodemand|g" integrations/kde/synodemand.desktop > "$menu/synodemand.desktop"
chmod 700 "$menu/synodemand.desktop"
```

Ensure `notify-send` from `libnotify` is installed and restart Dolphin. Use the SynoDemand submenu for **Keep Offline**, **Allow Eviction**, **Free Local Space** and **Show SynoDemand Status**. The service menu can also appear outside the mount. The helper rejects paths outside the configured tree and requires a live same-user owner. It passes one local selection as an argument and invokes no shell.

## Optional overlays

The [KF6 overlay plugin](https://api.kde.org/koverlayiconplugin.html) is a separate native Qt 6 build. It consults a bounded local status cache and uses asynchronous IPC. It never requests file content. Icons depend on your theme and can lag recent changes. Directories use standard icons. Use the CLI when you need a definitive status.

With `cmake`, `gcc`, `qt6-base` and `kio` installed, build and stage without changing the system.

```fish
cmake -S integrations/kde/overlay -B build/overlay -DCMAKE_INSTALL_PREFIX=/usr -DCMAKE_INSTALL_LIBDIR=lib
cmake --build build/overlay --parallel 2
ctest --test-dir build/overlay --output-on-failure
env DESTDIR="$PWD/build/staged" cmake --install build/overlay
```

The staged library belongs in `lib/qt6/plugins/kf6/overlayicon` under an appropriate Qt plugin prefix. For an isolated session, close existing Dolphin windows first, then launch a new instance with a process-specific search path.

```fish
env QT_PLUGIN_PATH="$PWD/build/staged/usr/lib/qt6/plugins" dolphin "$HOME/SynoDemand"
```

## Optional login mount

The Arch package provides a disabled user unit. It runs the foreground owner as the logged-in user. First configure with `--wallet`, connect interactively, refresh and verify a manual mount. Unmount before starting the service. If using the source install, copy the unit to `~/.config/systemd/user/` and set `ExecStart` to the absolute virtual environment executable followed by `mount`.

```fish
systemctl --user daemon-reload
systemctl --user start synodemand.service
systemctl --user status synodemand.service
```

Enable it at login only if desired using `systemctl --user enable synodemand.service`. Stop and disable it with `systemctl --user disable --now synodemand.service`. A locked wallet or missing device can prevent startup. There is no restart loop or automatic refresh. Use `systemctl --user stop synodemand.service` before an explicit refresh.
