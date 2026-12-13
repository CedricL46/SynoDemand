import html
import shutil
import subprocess

import trio

from .config import load
from .control import request
from .errors import SynoError
from .paths import absolute, contains


def notify(message: str):
    executable = shutil.which("notify-send")
    if not executable:
        raise SynoError("Install libnotify for Dolphin notifications.")
    try:
        subprocess.run(
            [executable, "--app-name=SynoDemand", "--", "SynoDemand", html.escape(message)],
            timeout=5,
            check=True,
            capture_output=True,
        )
    except (OSError, subprocess.SubprocessError):
        raise SynoError("Unable to deliver desktop notification.") from None


def perform(action: str, path: str) -> dict:
    try:
        config = load()
        if not contains(config.mountpoint, absolute(path)):
            raise SynoError("Select a file or directory inside the SynoDemand mount.")
        if action == "pin":
            notify("Preparing offline copies…")
        result = trio.run(request, config, action, config.virtual(path))
    except SynoError as exc:
        notify(str(exc))
        raise
    if action == "pin":
        message = f"{result['available']} available offline, {result['failed']} failed, {result['conflicts']} conflicts."
    elif action == "unpin":
        message = "Eviction allowed. Explicit policies on children still apply."
    elif action == "free-space":
        message = f"Released {result['freed_bytes']:,} local bytes."
    elif "state" in result:
        message = result["state"].replace("-", " ").capitalize()
        if result["state"] == "downloading":
            message += f" ({result['received']:,} of {result['size']:,} bytes)"
        if result["error"]:
            message += f"\n{result['error']}"
    else:
        message = f"{result['cached_files']} of {result['files']} files cached, {result['incomplete']} incomplete pins, {result['conflicts']} conflicts."
    notify(message)
    return result
