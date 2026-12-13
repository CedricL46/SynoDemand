import errno
import json
import os
import signal
import socket
import sqlite3
import stat
import struct
import time
from pathlib import Path

import trio

from .cache import Cache
from .config import Config, config_file, data_dir, runtime_dir
from .errors import SynoError, io_error
from .paths import check_mountpoint, private_dir
from .service import Service

MAX_MESSAGE = 65536
COMMANDS = {
    "issues",
    "status",
    "pin",
    "unpin",
    "free-space",
    "cache-clean",
    "cache-status",
    "unmount",
}


def socket_path() -> Path:
    path = private_dir(runtime_dir()) / "control.sock"
    if len(os.fsencode(path)) >= 108:
        raise SynoError("Runtime directory is too long for a Unix socket.")
    return path


def same_user(stream):
    credentials = stream.socket.getsockopt(
        socket.SOL_SOCKET, socket.SO_PEERCRED, struct.calcsize("3i")
    )
    if struct.unpack("3i", credentials)[1] != os.getuid():
        raise SynoError("Control socket identity mismatch.", errno.EACCES)


async def receive(stream) -> dict:
    data = bytearray()
    while not data.endswith(b"\n"):
        more = await stream.receive_some(4096)
        if not more or len(data) + len(more) > MAX_MESSAGE:
            raise SynoError("Incomplete or oversized control message.", errno.EPROTO)
        data.extend(more)
    try:
        result = json.loads(data)
    except (ValueError, RecursionError):
        raise SynoError("Invalid control message.", errno.EPROTO) from None
    if not isinstance(result, dict):
        raise SynoError("Invalid control message.", errno.EPROTO)
    return result


async def send(stream, data: dict):
    await stream.send_all(json.dumps(data, ensure_ascii=False).encode() + b"\n")


async def request(config: Config, command: str, path: str | None, after: int = 0) -> dict:
    try:
        with trio.fail_after(5):
            stream = await trio.open_unix_socket(socket_path())
        async with stream:
            same_user(stream)
            await send(
                stream,
                {"identity": config.identity, "command": command, "path": path, "after": after},
            )
            with trio.fail_after(15 if command != "pin" else float("inf")):
                response = await receive(stream)
    except (OSError, trio.TooSlowError, trio.BrokenResourceError, trio.ClosedResourceError):
        raise SynoError("Owner unavailable or busy. Check mount status.", errno.EBUSY) from None
    if "error" in response:
        raise SynoError(response["error"], response["code"])
    return response["result"]


class Controller:
    def __init__(self, service: Service):
        self.service = service
        self.stop = trio.Event()

    def overlays(self, paths):
        if (
            not isinstance(paths, list)
            or len(paths) > 32
            or not all(isinstance(path, str) for path in paths)
        ):
            raise SynoError("Invalid overlay request.")
        states = []
        for path in paths:
            try:
                row = self.service.db.node(path)
            except SynoError:
                states.append("")
            else:
                states.append(
                    "" if row["directory"] else self.service.cache.file_status(row)["state"]
                )
        return {"mountpoint": self.service.db.config.mountpoint, "states": states}

    async def dispatch(self, data):
        if data.get("command") == "overlay":
            return self.overlays(data.get("paths"))

        if data.get("identity") != self.service.db.config.identity:
            raise SynoError("Connection configuration differs from the active mount.")
        command = data.get("command")
        path = data.get("path")
        if (
            not isinstance(command, str)
            or command not in COMMANDS
            or (path is not None and not isinstance(path, str))
        ):
            raise SynoError("Unsupported control request.")
        if command == "unmount":
            if self.service.cache.active or self.service.cache.transfers:
                raise SynoError(
                    "Close open files and let transfers finish before unmounting.", errno.EBUSY
                )
            return {"unmounting": True}
        after = data.get("after", 0)
        if type(after) is not int or not 0 <= after < 2**63:
            raise SynoError("Invalid result cursor.")
        return await self.service.execute(command, path, after)

    async def handle(self, stream):
        async with stream:
            try:
                try:
                    same_user(stream)
                    with trio.fail_after(5):
                        data = await receive(stream)
                    result = await self.dispatch(data)
                    with trio.fail_after(5):
                        await send(stream, {"result": result})
                    if data["command"] == "unmount":
                        self.stop.set()
                except SynoError as exc:
                    await send(stream, {"error": str(exc), "code": exc.code})
                except (OSError, sqlite3.Error):
                    await send(stream, {"error": "Local storage failure.", "code": errno.EIO})
            except (trio.TooSlowError, trio.BrokenResourceError, trio.ClosedResourceError, OSError):
                return


async def listen(controller: Controller, sock: Path):
    server = trio.socket.socket(trio.socket.AF_UNIX, trio.socket.SOCK_STREAM)
    try:
        await server.bind(str(sock))
        os.chmod(sock, 0o600)
        server.listen(16)
        await trio.serve_listeners(controller.handle, [trio.SocketListener(server)])
    finally:
        server.close()


async def signals(controller: Controller):
    with trio.open_signal_receiver(signal.SIGTERM, signal.SIGINT) as events:
        async for _ in events:
            controller.stop.set()
            return


async def mount(cache: Cache):
    try:
        import pyfuse3 as fuse

        from .filesystem import Operations
    except (ImportError, OSError):
        raise SynoError("Install python-pyfuse3 and fuse3 to mount.", errno.ENOSYS) from None
    if os.geteuid() == 0 or not os.access("/dev/fuse", os.R_OK | os.W_OK):
        raise SynoError("A non-root account with access to /dev/fuse is required.", errno.EACCES)
    if not cache.db.info["refreshed"]:
        raise SynoError("Run synodemand refresh before mounting.")
    config = cache.config
    point = Path(config.mountpoint)
    check_mountpoint(
        point,
        [
            data_dir(),
            config_file().parent,
            runtime_dir(),
            *([Path(config.ca_file)] if config.ca_file else []),
        ],
    )
    sock = socket_path()
    if sock.is_symlink() or sock.exists():
        info = sock.lstat()
        if not stat.S_ISSOCK(info.st_mode) or info.st_uid != os.getuid():
            raise SynoError("Unsafe control socket path.")
        sock.unlink()
    controller = Controller(Service(cache, mounted=True))
    ops = Operations(cache)
    opts = set(fuse.default_options) | {
        "fsname=synodemand",
        "subtype=synodemand",
        "ro",
        "default_permissions",
        "nodev",
        "nosuid",
        "noexec",
    }
    try:
        fuse.init(ops, str(point), opts)
    except (OSError, RuntimeError) as exc:
        if isinstance(exc, OSError):
            raise io_error(exc) from None
        raise SynoError("FUSE initialization failed.", errno.EIO) from None

    async def terminate():
        await controller.stop.wait()
        fuse.terminate()

    try:
        async with trio.open_nursery() as nursery:
            nursery.start_soon(listen, controller, sock)
            nursery.start_soon(signals, controller)
            nursery.start_soon(terminate)
            await fuse.main(max_tasks=16)
            nursery.cancel_scope.cancel()
    finally:
        try:
            fuse.close(unmount=True)
        finally:
            ops.close()
            sock.unlink(missing_ok=True)


def wait_unmounted(config: Config):
    deadline = time.monotonic() + 15
    while time.monotonic() < deadline:
        if not Path(config.mountpoint).is_mount() and not socket_path().exists():
            return
        time.sleep(0.1)
    raise SynoError("Owner acknowledged shutdown but unmount could not be verified.", errno.EBUSY)
