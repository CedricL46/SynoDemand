import errno
import importlib
import os
import stat
import sys
from types import SimpleNamespace

import pytest
import trio

from synodemand.cache import Cache
from synodemand.control import Controller, receive
from synodemand.database import Database
from synodemand.errors import SynoError
from synodemand.service import Service


class FuseError(Exception):
    def __init__(self, code):
        self.errno = code


@pytest.fixture
def fs(config, backend, monkeypatch):
    shim = SimpleNamespace(
        Operations=object,
        FUSEError=FuseError,
        EntryAttributes=SimpleNamespace,
        FileInfo=SimpleNamespace,
        StatvfsData=SimpleNamespace,
        readdir_reply=lambda token, name, attr, nxt: token.append((name, attr, nxt)) is None,
    )
    monkeypatch.setitem(sys.modules, "pyfuse3", shim)
    module = importlib.import_module("synodemand.filesystem")
    with Database(config) as db:
        trio.run(db.refresh, backend)
        operations = module.Operations(Cache(db, backend))
        try:
            yield operations
        finally:
            operations.close()
            sys.modules.pop("synodemand.filesystem", None)


def test_operations(fs, dav):
    async def run():
        docs = (await fs.lookup(1, b"Docs", None)).st_ino
        assert (await fs.lookup(docs, b"..", None)).st_ino == 1
        assert await fs.opendir(docs, None) == docs
        token = []
        await fs.readdir(docs, 0, token)
        second = []
        await fs.readdir(docs, token[0][2], second)
        assert [x[0] for x in second] == [b"sub"]
        info = await fs.lookup(docs, b"a.txt", None)
        assert info.st_size == 5 and info.st_blocks == 0 and stat.S_ISREG(info.st_mode)
        fh = (await fs.open(info.st_ino, os.O_RDONLY, None)).fh
        assert (await fs.getattr(info.st_ino, None)).st_size == 5
        assert await fs.read(fh, 5, 10) == b""
        assert not dav.gets
        assert await fs.read(fh, 2, 2) == b"ll"
        assert await fs.read(fh, 0, 20) == b"hello"
        assert len(dav.gets) == 1
        assert fs.cache.free("/") == 0
        await fs.release(fh)
        assert fs.cache.free("/") == 5
        assert not fs.handles

    trio.run(run)


def test_offline_error_and_writes(fs, dav):
    fs.cache.backend = None

    async def run():
        inode = fs.db.node("/Docs/a.txt")["inode"]
        for flags in (os.O_WRONLY, os.O_RDWR, os.O_TRUNC, os.O_APPEND):
            with pytest.raises(FuseError) as err:
                await fs.open(inode, flags, None)
            assert err.value.errno == errno.EROFS
        for name in (
            "create",
            "unlink",
            "write",
            "rename",
            "setattr",
            "mkdir",
            "rmdir",
            "symlink",
            "link",
            "setxattr",
            "removexattr",
            "mknod",
        ):
            with pytest.raises(FuseError) as err:
                await getattr(fs, name)()
            assert err.value.errno == errno.EROFS
        fh = (await fs.open(inode, 0, None)).fh
        with pytest.raises(FuseError) as err:
            await fs.read(fh, 0, 1)
        assert err.value.errno == errno.ENETUNREACH
        assert not dav.gets

    trio.run(run)


def test_control(fs):
    owner = Controller(Service(fs.cache, True))

    async def run():
        with pytest.raises(SynoError):
            await owner.dispatch({"command": "unmount"})
        data = {"identity": fs.db.config.identity, "command": "refresh"}
        with pytest.raises(SynoError):
            await owner.dispatch(data)
        data.update(command="pin", path="/Docs")
        assert (await owner.dispatch(data))["available"] == 2
        data.update(command="status", path="/Docs/a.txt")
        result = await owner.dispatch(data)
        assert result["mounted"] and result["state"] == "pinned"
        data.update(command="free-space", path="/Docs/..")
        with pytest.raises(SynoError):
            await owner.dispatch(data)

    trio.run(run)


def test_message_size():
    class TooLarge:
        async def receive_some(self, size):
            return b"x" * size

    with pytest.raises(SynoError):
        trio.run(receive, TooLarge())


def test_busy_mount_waits_for_release(fs):
    owner = Controller(Service(fs.cache, True))
    command = {"command": "unmount", "identity": fs.db.config.identity}

    async def run():
        fh = (await fs.open(fs.db.node("/Docs/a.txt")["inode"], 0, None)).fh
        with pytest.raises(SynoError) as error:
            await owner.dispatch(command)
        assert error.value.code == errno.EBUSY
        await fs.release(fh)
        assert (await owner.dispatch(command))["unmounting"]

    trio.run(run)
