import hashlib
import json
import os
import stat
import tempfile
import tomllib
from dataclasses import asdict, dataclass
from pathlib import Path
from urllib.parse import urlsplit

import httpx
import tomlkit

from .errors import SynoError
from .paths import (
    absolute,
    component,
    contains,
    decode_path,
    encode_path,
    private_dir,
    sync_directory,
)

GIB = 1024**3


def xdg(name: str, fallback: Path) -> Path:
    base = Path(os.environ.get(name) or fallback)
    if not base.is_absolute():
        raise SynoError(f"{name} must be absolute.")
    return base / "synodemand"


def config_file() -> Path:
    return xdg("XDG_CONFIG_HOME", Path.home() / ".config") / "config.toml"


def runtime_dir() -> Path:
    return xdg("XDG_RUNTIME_DIR", Path(f"/run/user/{os.getuid()}"))


def data_dir() -> Path:
    return xdg("XDG_DATA_HOME", Path.home() / ".local/share")


def endpoint(value: str) -> str:
    if (
        not isinstance(value, str)
        or not value.isascii()
        or any(c.isspace() or ord(c) < 32 for c in value)
        or any(c in value for c in "?#@\\")
    ):
        raise SynoError("Expected a direct HTTPS URL without credentials, query or fragment.")
    try:
        parts = urlsplit(value)
        if parts.scheme != "https" or not parts.hostname or "%" in parts.netloc or parts.port == 0:
            raise ValueError
        prefix = decode_path(parts.path or "/")
        url = httpx.URL("https://" + parts.netloc)
        if not url.host or url.path != "/":
            raise ValueError
    except (ValueError, httpx.InvalidURL):
        raise SynoError("Invalid HTTPS endpoint.") from None
    return str(url).rstrip("/") + encode_path(prefix).rstrip("/")


@dataclass(frozen=True)
class Config:
    url: str
    username: str
    roots: dict[str, str]
    mountpoint: str
    ca_file: str = ""
    wallet: bool = False
    budget: int = 10 * GIB
    reserve: int = 2 * GIB
    timeout: int = 30
    retries: int = 2
    downloads: int = 2

    def __post_init__(self):
        object.__setattr__(self, "url", endpoint(self.url))
        if (
            not isinstance(self.username, str)
            or not self.username.strip()
            or ":" in self.username
            or not self.username.isprintable()
        ):
            raise SynoError("Invalid WebDAV username.")
        if not isinstance(self.roots, dict) or not self.roots:
            raise SynoError("Choose at least one remote folder.")
        seen: list[str] = []
        for alias, folder in self.roots.items():
            component(alias)
            encode_path(folder)
            if any(contains(other, folder) or contains(folder, other) for other in seen):
                raise SynoError("Selected folders must not overlap.")
            seen.append(folder)
        absolute(self.mountpoint)
        if not isinstance(self.ca_file, str) or not isinstance(self.wallet, bool):
            raise SynoError("Invalid CA or wallet configuration.")
        if self.ca_file:
            absolute(self.ca_file)
        if (
            any(
                type(n) is not int or n < 0 or n >= 2**63
                for n in (self.budget, self.reserve, self.timeout, self.retries, self.downloads)
            )
            or not self.budget
            or not 1 <= self.timeout <= 600
            or self.retries > 5
            or not 1 <= self.downloads <= 8
        ):
            raise SynoError("Invalid disk, concurrency, timeout or retry limit.")

    @property
    def identity(self) -> str:
        keys = json.dumps([self.url, self.username, self.roots], sort_keys=True)
        return hashlib.sha256(keys.encode()).hexdigest()

    @property
    def storage(self) -> Path:
        return data_dir() / self.identity

    def remote(self, path: str) -> str:
        alias, _, rest = absolute(path)[1:].partition("/")
        if alias not in self.roots:
            raise SynoError("Outside selected remote folders.")
        root = self.roots[alias]
        return root.rstrip("/") + "/" + rest if rest else root

    def virtual(self, path: str) -> str:
        value = path if path.startswith("/") else "/" + path
        if contains(self.mountpoint, value):
            value = value[len(self.mountpoint) :] or "/"
        return absolute(value)


def load() -> Config:
    path = config_file()
    if not path.exists():
        raise SynoError("Run synodemand configure first.")
    private_dir(path.parent)
    info = path.lstat()
    if (
        not stat.S_ISREG(info.st_mode)
        or info.st_uid != os.getuid()
        or info.st_mode & 0o077
        or info.st_size > 65536
    ):
        raise SynoError("Expected a private, user-owned configuration file (0600).")
    try:
        return Config(**tomllib.loads(path.read_text(encoding="utf-8")))
    except (ValueError, TypeError, UnicodeError):
        raise SynoError("Invalid configuration. Check TOML keys and values.") from None


def save(config: Config) -> None:
    path = config_file()
    private_dir(path.parent)
    contents = tomlkit.dumps(asdict(config)).encode()
    if len(contents) > 65536:
        raise SynoError("Configuration too large.")
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as stream:
        tmp = Path(stream.name)
        try:
            stream.write(contents)
            stream.flush()
            os.fsync(stream.fileno())
            os.replace(tmp, path)
            sync_directory(path.parent)
        finally:
            tmp.unlink(missing_ok=True)
