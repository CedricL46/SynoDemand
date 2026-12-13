import errno
import hashlib
import os
import re
import shutil
import sqlite3
import stat
import time
import uuid
from collections import Counter
from contextlib import aclosing
from dataclasses import dataclass, field
from pathlib import Path

import trio

from .database import MATCH, SUBTREE, Database, entry, key, subtree
from .errors import Offline, SynoError, io_error
from .paths import sync_directory
from .webdav import Entry, WebDAV, strong

Revision = tuple[str, str, int]


@dataclass
class Transfer:
    done: trio.Event = field(default_factory=trio.Event)
    failed: SynoError | None = None
    received: int = 0


def digest(path: Path) -> str:
    with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW), "rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


class Cache:
    def __init__(self, db: Database, backend: WebDAV | None):
        self.db = db
        self.config = db.config
        self.backend = backend
        self.active: Counter[Revision] = Counter()
        self.transfers: dict[Revision, Transfer] = {}
        self.verified: set[str] = set()
        self.limit = trio.CapacityLimiter(self.config.downloads)
        self.reserved = 0
        self.recover()

    def _path(self, oid: str) -> Path:
        if re.fullmatch("[0-9a-f]{32}", oid) is None:
            raise SynoError("Invalid stored object identifier.", errno.EIO)
        return self.db.blobs / oid

    def _cleanup(self):
        sql = self.db.sql
        for row in sql.execute("SELECT id FROM pending"):
            oid = row["id"]
            if sql.execute("SELECT 1 FROM objects WHERE id=?", (oid,)).fetchone():
                raise SynoError("Inconsistent object journal.", errno.EIO)
            path = self._path(oid)
            path.with_suffix(".part").unlink(missing_ok=True)
            path.unlink(missing_ok=True)
            self.verified.discard(oid)
        sync_directory(self.db.blobs)
        with sql:
            sql.execute("DELETE FROM pending")

    def recover(self):
        for path in self.db.blobs.glob("*.part"):
            if re.fullmatch("[0-9a-f]{32}", path.stem):
                path.unlink()
        self._cleanup()
        sql = self.db.sql
        with sql:
            for row in sql.execute("SELECT * FROM objects"):
                path = self._path(row["id"])
                try:
                    info = path.lstat()
                except FileNotFoundError:
                    info = None
                if (
                    info is None
                    or not stat.S_ISREG(info.st_mode)
                    or info.st_size != row["size"]
                    or info.st_uid != os.getuid()
                    or info.st_mode & 0o077
                ):
                    self._mark_bad(row)
        self.used = sql.execute("SELECT coalesce(sum(size),0) FROM objects").fetchone()[0]

    def _mark_bad(self, row: sqlite3.Row):
        self.db.sql.execute("DELETE FROM objects WHERE id=?", (row["id"],))
        self.db.sql.execute(
            "UPDATE nodes SET error='Local copy missing or damaged' WHERE path=? AND etag=?",
            (row["path"], row["etag"]),
        )

    def _discard(self, path: str, needed: int | None) -> int:
        sql = self.db.sql
        total = 0
        if needed is not None and needed <= 0:
            return total
        rows = sql.execute(
            f"""SELECT o.* FROM objects o LEFT JOIN nodes n ON {MATCH}
                            WHERE {SUBTREE.replace("path", "o.path")} AND (n.path IS NULL OR (n.pinned=0 AND n.conflict=''))
                            ORDER BY o.used""",
            subtree(path),
        )
        for row in rows:
            version = (row["path"], row["etag"], row["size"])
            if self.active[version] or version in self.transfers:
                continue
            sql.execute("INSERT INTO pending VALUES(?)", (row["id"],))
            sql.execute("DELETE FROM objects WHERE id=?", (row["id"],))
            total += row["size"]
            if needed is not None and total >= needed:
                break
        if needed is not None and total < needed:
            raise SynoError("Content budget is occupied by protected files.", errno.ENOSPC)
        return total

    def free(self, path: str) -> int:
        if path != "/":
            self.db.node(path)
        with self.db.sql:
            amount = self._discard(path, None)
        self.used -= amount
        self._cleanup()
        return amount

    def hold(self, file: Entry):
        self.active[key(file)] += 1

    def release(self, file: Entry):
        version = key(file)
        self.active[version] -= 1
        if self.active[version] <= 0:
            del self.active[version]

    def _check_space(self, extra: int):
        available = shutil.disk_usage(self.db.root).free
        if available - self.config.reserve < self.reserved + extra:
            raise SynoError("Insufficient free space above the configured reserve.", errno.ENOSPC)

    def _publish(self, file: Entry, oid: str, checksum: str):
        sql = self.db.sql
        with sql:
            removed = self._discard("/", self.used + file.size - self.config.budget)
            sql.execute(
                "INSERT INTO objects VALUES(?,?,?,?,?,?)",
                (oid, *key(file), checksum, time.time_ns()),
            )
            sql.execute("DELETE FROM pending WHERE id=?", (oid,))
            sql.execute("UPDATE nodes SET error='' WHERE path=?", (file.path,))
        self.used += file.size - removed
        self.verified.add(oid)
        self._cleanup()

    async def _fetch(self, file: Entry, progress: Transfer) -> Path:
        if self.backend is None:
            raise Offline()
        if file.size > self.config.budget:
            raise SynoError("File exceeds the configured content budget.", errno.ENOSPC)
        self._check_space(file.size)
        oid = uuid.uuid4().hex
        path = self._path(oid)
        tmp = path.with_suffix(".part")
        checksum = hashlib.sha256()
        remaining = file.size
        self.reserved += remaining
        try:
            fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
            with os.fdopen(fd, "wb") as stream:
                async with aclosing(self.backend.download(file)) as blocks:
                    async for block in blocks:
                        if len(block) > remaining:
                            raise SynoError("Unexpected excess file data.", errno.EIO)
                        self._check_space(0)
                        await trio.to_thread.run_sync(stream.write, block)
                        checksum.update(block)
                        remaining -= len(block)
                        self.reserved -= len(block)
                        progress.received += len(block)
                if remaining:
                    raise SynoError("Interrupted download.", errno.EIO)
                await trio.to_thread.run_sync(stream.flush)
                await trio.to_thread.run_sync(os.fsync, fd)
            with self.db.sql:
                self.db.sql.execute("INSERT INTO pending VALUES(?)", (oid,))
            os.replace(tmp, path)
            sync_directory(self.db.blobs)
            self._publish(file, oid, checksum.hexdigest())
            return path
        finally:
            self.reserved -= remaining
            tmp.unlink(missing_ok=True)
            if self.db.sql.execute("SELECT 1 FROM pending WHERE id=?", (oid,)).fetchone():
                self._cleanup()

    async def _get(self, file: Entry, progress: Transfer) -> Path:
        row = self.db.obj(file)
        if row is not None:
            oid = row["id"]
            path = self._path(oid)
            if oid not in self.verified:
                try:
                    valid = await trio.to_thread.run_sync(digest, path) == row["sha256"]
                except FileNotFoundError:
                    valid = False
                if not valid:
                    with self.db.sql:
                        self._mark_bad(row)
                    self.used -= row["size"]
                    raise SynoError(
                        "Local checksum mismatch. Damaged content preserved.", errno.EIO
                    )
                self.verified.add(oid)
            with self.db.sql:
                self.db.sql.execute("UPDATE objects SET used=? WHERE id=?", (time.time_ns(), oid))
                self.db.sql.execute(
                    "UPDATE nodes SET error='' WHERE path=? AND etag=?", (file.path, file.etag)
                )
            return path
        async with self.limit:
            return await self._fetch(file, progress)

    async def ensure(self, file: Entry) -> Path:
        if file.directory:
            raise SynoError("Cannot read directory content.", errno.EISDIR)
        version = key(file)
        if progress := self.transfers.get(version):
            await progress.done.wait()
            if progress.failed:
                raise SynoError(str(progress.failed), progress.failed.code)
            row = self.db.obj(file)
            if row is None:
                raise SynoError("Transfer cancelled.", errno.EINTR)
            return self._path(row["id"])
        progress = self.transfers[version] = Transfer()
        try:
            try:
                return await self._get(file, progress)
            except OSError as exc:
                raise io_error(exc) from None
        except SynoError as exc:
            progress.failed = exc
            self.db.error(file.path, str(exc))
            raise
        finally:
            del self.transfers[version]
            progress.done.set()

    async def fill(self, path: str) -> dict:
        results = {"available": 0, "failed": 0, "conflicts": 0}
        files = self.db.files(path, pinned=True)

        async def worker():
            for row in files:
                await trio.lowlevel.checkpoint()
                if row["conflict"]:
                    results["conflicts"] += 1
                    continue
                if not self.db.node(row["path"])["pinned"]:
                    continue
                try:
                    await self.ensure(entry(row))
                except SynoError:
                    results["failed"] += 1
                else:
                    results["available"] += 1

        try:
            async with trio.open_nursery() as nursery:
                for _ in range(self.config.downloads):
                    nursery.start_soon(worker)
        except ExceptionGroup as exc:
            if exc.subgroup(sqlite3.Error) is None:
                raise
            raise SynoError(
                "Storage failure while pinning. Check disk space and the index.", errno.EIO
            ) from None
        return results

    async def resolve(self, path: str):
        incoming = self.db.replacement(path)
        if incoming and self.db.node(path)["pinned"]:
            await self.ensure(incoming)
        self.db.accept(path)

    def file_status(self, row: sqlite3.Row) -> dict:
        file = entry(row)
        cached = self.db.obj(file) is not None
        progress = self.transfers.get(key(file))
        error = row["error"]
        if row["conflict"]:
            state = "remote-" + row["conflict"]
        elif progress:
            state = "downloading"
        elif cached:
            state = "pinned" if row["pinned"] else "cached"
        elif error or not strong(file.etag):
            state = "error"
            error = error or "No strong ETag"
        elif row["pinned"]:
            state = "pending"
        else:
            state = "online-only"
        return dict(
            state=state,
            size=file.size,
            cached=cached,
            received=progress.received if progress else 0,
            error=error,
        )

    def issues(self, path: str, after: int = 0) -> dict:
        self.db.node(path)
        rows = self.db.sql.execute(
            f"""SELECT n.* FROM nodes n LEFT JOIN objects o ON {MATCH}
            WHERE n.inode>? AND n.directory=0 AND {SUBTREE.replace("path", "n.path")}
            AND (n.conflict!='' OR n.error!='' OR (n.pinned AND o.id IS NULL))
            ORDER BY n.inode LIMIT 7""",
            (after, *subtree(path)),
        ).fetchall()
        results = []
        for row in rows[:6]:
            data = self.file_status(row)
            results.append({"path": row["path"], "state": data["state"], "error": data["error"]})
        return {"issues": results, "next_after": rows[5]["inode"] if len(rows) > 6 else None}

    def status(self, path: str | None = None) -> dict:
        info = dict(self.db.info)
        info.update(
            used=self.used,
            budget=self.config.budget,
            reserve=self.config.reserve,
            downloading=len(self.transfers),
            pending_bytes=self.reserved,
        )
        if path is not None:
            row = self.db.node(path)
            info.update(
                path=path, pinned=bool(row["pinned"]), conflict=row["conflict"], error=row["error"]
            )
            if not row["directory"]:
                return {**info, **self.file_status(row)}
        counts = self.db.sql.execute(
            f"""SELECT count(*) files, count(o.id) cached_files,
          count(*) FILTER (WHERE n.pinned) pinned_files,
          count(*) FILTER (WHERE n.pinned AND o.id IS NULL) incomplete,
          count(*) FILTER (WHERE n.conflict!='') conflicts,
          count(*) FILTER (WHERE n.error!='') errors
          FROM nodes n LEFT JOIN objects o ON {MATCH} WHERE n.directory=0 AND {SUBTREE.replace("path", "n.path")}""",
            subtree(path or "/"),
        ).fetchone()
        return {**info, **dict(counts)}
