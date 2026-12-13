import errno
import os
import sqlite3
import stat
from dataclasses import dataclass, field
from functools import wraps
from itertools import count

import pyfuse3 as fuse
import trio

from .cache import Cache
from .database import entry
from .errors import SynoError
from .paths import child
from .webdav import Entry


@dataclass
class Handle:
    file: Entry
    fd: int | None = None
    lock: trio.Lock = field(default_factory=trio.Lock)


def translate_errors(operation):
    @wraps(operation)
    async def checked(*args, **kwargs):
        try:
            return await operation(*args, **kwargs)
        except SynoError as exc:
            raise fuse.FUSEError(exc.code) from None
        except OSError as exc:
            raise fuse.FUSEError(exc.errno or errno.EIO) from None
        except sqlite3.Error:
            raise fuse.FUSEError(errno.EIO) from None

    return checked


class Operations(fuse.Operations):
    enable_writeback_cache = False
    supports_dot_lookup = True

    def __init__(self, cache: Cache):
        super().__init__()
        self.cache = cache
        self.db = cache.db
        self.handles: dict[int, Handle] = {}
        self.ids = count(1)

    def attributes(self, row):
        attr = fuse.EntryAttributes()
        directory = bool(row["directory"])
        attr.st_ino = row["inode"]
        attr.st_mode = (stat.S_IFDIR | 0o500) if directory else (stat.S_IFREG | 0o400)
        attr.st_uid = os.getuid()
        attr.st_gid = os.getgid()
        attr.st_size = row["size"]
        attr.st_nlink = 2 if directory else 1
        attr.st_blksize = 4096
        attr.st_blocks = (
            (row["size"] + 511) // 512 if not directory and self.db.obj(entry(row)) else 0
        )
        attr.st_atime_ns = attr.st_mtime_ns = attr.st_ctime_ns = row["modified"] * 10**9
        attr.entry_timeout = 60.0
        attr.attr_timeout = 1.0
        attr.generation = 0
        return attr

    def directory(self, inode):
        row = self.db.find("inode", inode)
        if not row["directory"]:
            raise fuse.FUSEError(errno.ENOTDIR)
        return row

    @translate_errors
    async def lookup(self, parent_inode, name, ctx):
        parent = self.directory(parent_inode)
        if name == b".":
            return self.attributes(parent)
        if name == b"..":
            return self.attributes(self.db.node(parent["parent"] or "/"))
        try:
            path = child(parent["path"], name.decode("utf-8"))
        except (UnicodeError, SynoError):
            raise fuse.FUSEError(errno.ENOENT) from None
        return self.attributes(self.db.node(path))

    @translate_errors
    async def getattr(self, inode, ctx):
        return self.attributes(self.db.find("inode", inode))

    @translate_errors
    async def access(self, inode, mode, ctx):
        row = self.db.find("inode", inode)
        return not (mode & os.W_OK or (mode & os.X_OK and not row["directory"]))

    @translate_errors
    async def opendir(self, inode, ctx):
        self.directory(inode)
        return inode

    @translate_errors
    async def readdir(self, fh, start_id, token):
        parent = self.directory(fh)
        for row in self.db.children(parent["path"], start_id):
            if not fuse.readdir_reply(
                token, row["name"].encode(), self.attributes(row), row["inode"]
            ):
                break

    @translate_errors
    async def open(self, inode, flags, ctx):
        if flags & (os.O_ACCMODE | os.O_APPEND | os.O_CREAT | os.O_TRUNC | os.O_TMPFILE):
            raise fuse.FUSEError(errno.EROFS)
        file = entry(self.db.find("inode", inode))
        if file.directory:
            raise fuse.FUSEError(errno.EISDIR)
        fh = next(self.ids)
        self.handles[fh] = Handle(file)
        self.cache.hold(file)
        return fuse.FileInfo(fh=fh)

    @translate_errors
    async def read(self, fh, off, size):
        handle = self.handles.get(fh)
        if handle is None:
            raise fuse.FUSEError(errno.EBADF)
        if off < 0 or size < 0:
            raise fuse.FUSEError(errno.EINVAL)
        if off >= handle.file.size or size == 0:
            return b""
        async with handle.lock:
            if handle.fd is None:
                path = await self.cache.ensure(handle.file)
                handle.fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
            count = min(size, handle.file.size - off)
            block = await trio.to_thread.run_sync(os.pread, handle.fd, count, off)
            if len(block) != count:
                raise fuse.FUSEError(errno.EIO)
            return block

    def _close(self, fh):
        handle = self.handles.pop(fh, None)
        if handle is not None:
            self.cache.release(handle.file)
            if handle.fd is not None:
                os.close(handle.fd)

    @translate_errors
    async def release(self, fh):
        self._close(fh)

    def close(self):
        for fh in list(self.handles):
            self._close(fh)

    @translate_errors
    async def statfs(self, ctx):
        values = fuse.StatvfsData()
        values.f_bsize = values.f_frsize = 4096
        values.f_blocks = (
            self.db.sql.execute("SELECT coalesce(sum(size),0) FROM nodes").fetchone()[0] // 4096
        )
        values.f_bavail = values.f_bfree = 0
        values.f_files = self.db.sql.execute("SELECT count(*) FROM nodes").fetchone()[0]
        values.f_ffree = values.f_favail = 0
        values.f_namemax = 255
        return values

    async def getxattr(self, inode, name, ctx):
        raise fuse.FUSEError(errno.ENODATA)

    async def listxattr(self, inode, ctx):
        return []

    async def _readonly(self, *args, **kwargs):
        raise fuse.FUSEError(errno.EROFS)

    async def _noop(self, *args, **kwargs):
        return None

    create = write = setattr = mkdir = mknod = _readonly
    link = symlink = rename = unlink = rmdir = _readonly
    setxattr = removexattr = _readonly
    flush = fsync = fsyncdir = releasedir = forget = _noop
