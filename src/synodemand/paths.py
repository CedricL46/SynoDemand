import os
import re
import stat
import unicodedata
from pathlib import Path
from urllib.parse import quote, unquote_to_bytes

from .errors import SynoError


def component(value: str) -> str:
    if (
        not isinstance(value, str)
        or not value
        or value in (".", "..")
        or "/" in value
        or "\\" in value
        or any(unicodedata.category(c) in {"Cc", "Cs", "Cf"} for c in value)
        or len(value.encode()) > 255
    ):
        raise SynoError("Unsafe or overlong path component.")
    return value


def absolute(value: str) -> str:
    if not isinstance(value, str) or not value.startswith("/") or len(value) > 4096:
        raise SynoError("Expected an absolute path.")
    if value == "/":
        return value
    parts = value[1:].split("/")
    if len(parts) > 256 or len(value.encode("utf-8", "replace")) > 4095:
        raise SynoError("Path exceeds filesystem limits.")
    return "/" + "/".join(component(part) for part in parts)


def decode_path(value: str) -> str:
    if re.search(r"%(?![a-fA-F0-9]{2})|%2f|%5c", value, flags=re.I):
        raise SynoError("Unsafe URL encoding.")
    try:
        decoded = unquote_to_bytes(value).decode("utf-8", "strict")
    except UnicodeError:
        raise SynoError("Invalid UTF-8 path.") from None
    if re.search(r"%(?:2e|2f|5c|00|25)", decoded, re.I):
        raise SynoError("Ambiguous URL encoding.")
    return absolute(decoded.removesuffix("/") or "/")


def encode_path(path: str) -> str:
    encoded = quote(absolute(path), safe="/")
    if decode_path(encoded) != path:
        raise SynoError("Ambiguous URL path.")
    return encoded


def child(parent: str, name: str) -> str:
    return absolute(parent.rstrip("/") + "/" + component(name))


def contains(root: str, path: str) -> bool:
    return root == path or path.startswith(root.rstrip("/") + "/")


def private_dir(path: Path) -> Path:
    if not path.is_absolute() or path.resolve() != path:
        raise SynoError("Expected an absolute, non-symlink directory.")
    path.mkdir(mode=0o700, parents=True, exist_ok=True)
    info = path.lstat()
    if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
        raise SynoError("Directory must be private (0700) and owned by this user.")
    return path


def check_mountpoint(point: Path, protected: list[Path]) -> None:
    if not point.is_absolute() or point.resolve() != point or point == Path("/"):
        raise SynoError("Unsafe mountpoint.")
    for path in protected:
        resolved = path.resolve()
        if point.is_relative_to(resolved) or resolved.is_relative_to(point):
            raise SynoError("Mountpoint overlaps SynoDemand storage or configuration.")
    if point.is_mount() or not point.parent.is_dir():
        raise SynoError("Mountpoint is already mounted or its parent does not exist.")
    if point.parent.stat().st_mode & 0o022:
        raise SynoError("Mountpoint parent must not be writable by other users.")
    private_dir(point)
    if any(point.iterdir()):
        raise SynoError("Mountpoint must be empty.")


def sync_directory(directory: Path) -> None:
    fd = os.open(directory, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)
