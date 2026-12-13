import errno
import getpass
import sys
import warnings
from contextlib import closing

from .config import Config
from .errors import SynoError


def prompt() -> str:
    if not sys.stdin.isatty():
        raise SynoError(
            "An interactive terminal or unlocked Secret Service is required.", errno.EACCES
        )
    with warnings.catch_warnings():
        warnings.simplefilter("error", getpass.GetPassWarning)
        try:
            secret = getpass.getpass("WebDAV password: ")
        except (getpass.GetPassWarning, EOFError):
            raise SynoError("Unable to read a hidden password.", errno.EACCES) from None
    if not secret:
        raise SynoError("An empty password is not allowed.")
    return secret


def password(config: Config, *, replace: bool = False) -> str:
    if not config.wallet:
        return prompt()
    try:
        import secretstorage
    except ImportError:
        raise SynoError("Install the wallet extra or disable wallet storage.") from None
    attributes = {"application": "synodemand", "connection": config.identity}
    try:
        with closing(secretstorage.dbus_init()) as bus:
            wallet = secretstorage.get_default_collection(bus)
            if wallet.is_locked():
                if not sys.stdin.isatty() or wallet.unlock():
                    raise SynoError("Unlock the desktop wallet to connect.", errno.EACCES)
            if not replace:
                item = next(wallet.search_items(attributes), None)
                if item:
                    return item.get_secret().decode()
            value = prompt()
            wallet.create_item("SynoDemand WebDAV", attributes, value.encode(), replace=True)
            return value
    except (secretstorage.exceptions.SecretStorageException, OSError, UnicodeError):
        raise SynoError(
            "Secret Service unavailable. Unlock the wallet or disable wallet storage.", errno.EACCES
        ) from None
