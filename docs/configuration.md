# Configuration

`synodemand configure` creates a private TOML file at `$XDG_CONFIG_HOME/synodemand/config.toml`, normally `~/.config/synodemand/config.toml`. Run the command while unmounted. Use `--replace` only after reviewing the existing file. The wizard writes a complete configuration and resets advanced settings to defaults.

```fish
synodemand configure --url https://nas.example.invalid:5006 --username webdav-reader --root 'Docs=/Shared/Documents' --root 'Photos=/Photos' --mountpoint "$HOME/SynoDemand" --wallet
```

Replace every example endpoint, share and account with the values from your WebDAV installation. The example domain is deliberately unreachable. The password is requested privately during an online operation.

| Setting | Meaning |
| --- | --- |
| `url` | Direct HTTPS URL with optional port and URL-encoded base path. Use the certificate hostname. Redirects, credentials, fragments and query strings are rejected. |
| `username` | A dedicated WebDAV user. Only HTTP Basic over verified HTTPS is supported. |
| `roots` | Unique top-level aliases mapped to absolute, decoded, non-overlapping folder paths relative to the endpoint. Root `/` is allowed. Omit trailing slashes on other mappings. |
| `mountpoint` | Absolute empty directory owned by the current user, mode 0700. Its parent must already exist and be private against external writes. |
| `ca_file` | Empty for system trust or an absolute path to a trusted PEM CA bundle. The wizard accepts `--ca-file`. |
| `wallet` | Defaults to false. True uses Secret Service via the optional wallet extra. The first interactive login creates the entry. |
| `budget` | Published content bytes. Default 10737418240. The wizard accepts `--budget-gib`. |
| `reserve` | Minimum available disk bytes to retain. Default 2147483648. The wizard accepts `--reserve-gib`. |
| `timeout` | HTTP connection, pool, send and read inactivity timeout in seconds, 1–600. Default 30. |
| `retries` | Additional attempts on transport connection errors and HTTP 502, 503 or 504 before streaming. Range 0–5, default 2. |
| `downloads` | Concurrent file downloads. Range 1–8, default 2. |

The [example](../examples/config.example.toml) contains all supported keys. Do not use shell expressions, relative paths, passwords or tokens in TOML. Keep the directory at 0700 and config file at 0600.

## Login and offline startup

With the wallet enabled, `synodemand connect --replace-password` replaces the saved secret for that connection. Use the desktop wallet manager to remove obsolete entries. Interactive login without a wallet keeps the password only in the current process. Background startup requires an unlocked Secret Service. An explicit `mount --offline` needs neither credentials nor a reachable server.

## Connection identity

The canonical URL, username and sorted alias-to-folder mappings determine the persistent storage directory. Editing them selects a separate index, pins, wallet entry and content budget. The old store remains on disk. Restoring the exact mapping selects it again. Avoid editing settings during an active mount.

Use `Docs/report.pdf`, `/Docs/report.pdf` or the corresponding absolute mounted path in CLI commands. For arguments starting with a hyphen, insert `--` immediately before the path. Use `/` to select the full virtual tree.
