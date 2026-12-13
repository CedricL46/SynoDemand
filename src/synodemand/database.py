import errno
import fcntl
import json
import os
import sqlite3
import time
from collections.abc import Iterator
from contextlib import aclosing, contextmanager
from pathlib import Path

from .config import Config, data_dir
from .errors import SynoError
from .paths import absolute, private_dir
from .webdav import Entry, WebDAV, strong

SCHEMA = """
CREATE TABLE connection (
    id INTEGER PRIMARY KEY CHECK (id=1), identity TEXT NOT NULL, url TEXT NOT NULL,
    username TEXT NOT NULL, roots TEXT NOT NULL, refreshed INTEGER, last_error TEXT DEFAULT ''
);
CREATE TABLE nodes (
    inode INTEGER PRIMARY KEY, path TEXT NOT NULL UNIQUE, parent TEXT, name TEXT NOT NULL,
    directory INTEGER NOT NULL, size INTEGER NOT NULL, modified INTEGER NOT NULL, etag TEXT NOT NULL,
    pinned INTEGER NOT NULL DEFAULT 0, conflict TEXT NOT NULL DEFAULT '', error TEXT NOT NULL DEFAULT ''
);
CREATE INDEX children ON nodes(parent, inode);
CREATE TABLE remote (
    path TEXT PRIMARY KEY, parent TEXT, name TEXT NOT NULL, directory INTEGER NOT NULL,
    size INTEGER NOT NULL, modified INTEGER NOT NULL, etag TEXT NOT NULL
);
CREATE TABLE policies (path TEXT PRIMARY KEY, keep INTEGER NOT NULL);
CREATE TABLE objects (
    id TEXT PRIMARY KEY, path TEXT NOT NULL, etag TEXT NOT NULL, size INTEGER NOT NULL,
    sha256 TEXT NOT NULL, used INTEGER NOT NULL, UNIQUE(path,etag,size)
);
CREATE INDEX lru ON objects(used);
CREATE TABLE pending (id TEXT PRIMARY KEY);
PRAGMA user_version=1;
"""
FIELDS = "path,parent,name,directory,size,modified,etag"
MATCH = "n.path=o.path AND n.etag=o.etag AND n.size=o.size"


@contextmanager
def ownership() -> Iterator[None]:
    fd = os.open(private_dir(data_dir()), os.O_RDONLY | os.O_NOFOLLOW | os.O_DIRECTORY)
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise SynoError("Another SynoDemand process owns this store.", errno.EBUSY) from None
        yield
    finally:
        os.close(fd)


def entry(row: sqlite3.Row) -> Entry:
    return Entry(row["path"], bool(row["directory"]), row["size"], row["modified"], row["etag"])


def key(file: Entry) -> tuple[str, str, int]:
    return (file.path, file.etag, file.size)


def subtree(path: str) -> tuple[str, str, str]:
    prefix = absolute(path).rstrip("/") + "/"
    return (path, prefix, prefix[:-1] + "0")


SUBTREE = "(path=? OR (path>=? AND path<?))"


class Database:
    def __init__(self, config: Config):
        self.config = config
        private_dir(data_dir())
        self.root = private_dir(config.storage)
        self.blobs = private_dir(self.root / "objects")
        path = self.root / "index.sqlite3"
        new = not path.exists()
        if path.is_symlink() or (
            not new and (not path.is_file() or path.stat().st_uid != os.getuid())
        ):
            raise SynoError("Unsafe database file.")
        if new and any(self.blobs.iterdir()):
            raise SynoError(
                "Index missing. Preserve the store and recover its database before continuing.",
                errno.EIO,
            )
        self.sql = sqlite3.connect(path, timeout=2)
        self.sql.row_factory = sqlite3.Row
        self.sql.create_function("strong_etag", 1, strong, deterministic=True)
        try:
            self._initialize(path, new)
        except BaseException:
            self.sql.close()
            raise

    def _initialize(self, path: Path, new: bool):
        path.chmod(0o600)
        self.sql.execute("PRAGMA trusted_schema=OFF")
        self.sql.execute("PRAGMA synchronous=FULL")
        if new:
            config = self.config
            with self.sql:
                self.sql.executescript("BEGIN IMMEDIATE;" + SCHEMA)
                self.sql.execute(
                    "INSERT INTO connection(id,identity,url,username,roots) VALUES(1,?,?,?,?)",
                    (
                        config.identity,
                        config.url,
                        config.username,
                        json.dumps(config.roots, sort_keys=True),
                    ),
                )
        if (
            self.sql.execute("PRAGMA user_version").fetchone()[0] != 1
            or self.sql.execute("PRAGMA quick_check").fetchone()[0] != "ok"
        ):
            raise SynoError("Unsupported or damaged index. Store left intact.", errno.EIO)
        row = self.sql.execute("SELECT identity FROM connection WHERE id=1").fetchone()
        if not row or row["identity"] != self.config.identity:
            raise SynoError("Connection identity mismatch. Refusing to reuse index.")

    def __enter__(self):
        return self

    def __exit__(self, *args):
        self.sql.close()

    @property
    def info(self):
        return self.sql.execute("SELECT refreshed,last_error FROM connection WHERE id=1").fetchone()

    def node(self, path: str) -> sqlite3.Row:
        return self.find("path", absolute(path))

    def find(self, column: str, value: str | int) -> sqlite3.Row:
        if column not in ("path", "inode"):
            raise ValueError(column)
        row = self.sql.execute(f"SELECT * FROM nodes WHERE {column}=?", (value,)).fetchone()
        if row is None:
            raise SynoError("Path is absent from the last successful index.", errno.ENOENT)
        return row

    def children(self, path: str, after: int):
        return self.sql.execute(
            "SELECT * FROM nodes WHERE parent=? AND inode>? ORDER BY inode", (path, after)
        )

    def _insert(self, file: Entry):
        path = file.path
        parent, _, name = path.rpartition("/")
        try:
            self.sql.execute(
                f"INSERT INTO remote({FIELDS}) VALUES(?,?,?,?,?,?,?)",
                (
                    path,
                    (parent or "/") if path != "/" else None,
                    name,
                    file.directory,
                    file.size,
                    file.modified,
                    file.etag,
                ),
            )
        except sqlite3.IntegrityError:
            raise SynoError(
                "Duplicate WebDAV path. Previous index preserved.", errno.EPROTO
            ) from None

    async def refresh(self, backend: WebDAV):
        try:
            with self.sql:
                self.sql.execute("DELETE FROM remote")
                self._insert(Entry("/", True, modified=int(time.time())))
                for alias in self.config.roots:
                    self._insert(Entry("/" + alias, True))
                cursor = 1
                while row := self.sql.execute(
                    "SELECT rowid,path FROM remote WHERE rowid>? AND directory=1 ORDER BY rowid LIMIT 1",
                    (cursor,),
                ).fetchone():
                    cursor = row["rowid"]
                    async with aclosing(backend.listing(row["path"], include_self=True)) as listing:
                        async for file in listing:
                            if file.path == row["path"]:
                                if file.modified:
                                    self.sql.execute(
                                        "UPDATE remote SET modified=? WHERE path=?",
                                        (file.modified, file.path),
                                    )
                            else:
                                self._insert(file)
                self._publish()
        except SynoError as exc:
            with self.sql:
                self.sql.execute("UPDATE connection SET last_error=?", (str(exc),))
            raise

    def _publish(self):
        sql = self.sql
        sql.execute(
            """UPDATE nodes AS n SET conflict=CASE
            WHEN EXISTS(SELECT 1 FROM remote r WHERE r.path=n.path) THEN 'changed' ELSE 'deleted' END
            WHERE n.directory=0 AND (n.pinned=1 OR n.conflict!='')
            AND EXISTS(SELECT 1 FROM objects o WHERE """
            + MATCH
            + """)
            AND NOT EXISTS(SELECT 1 FROM remote r WHERE r.path=n.path AND r.directory=0
            AND r.etag=n.etag AND r.size=n.size)"""
        )
        sql.execute("""UPDATE nodes AS n SET conflict='' WHERE conflict!='' AND EXISTS
            (SELECT 1 FROM remote r WHERE r.path=n.path AND r.directory=0 AND r.etag=n.etag AND r.size=n.size)""")
        sql.execute("""CREATE TEMP TABLE protected AS WITH RECURSIVE kept(path,parent) AS (
            SELECT path,parent FROM nodes WHERE conflict!=''
            UNION SELECT n.path,n.parent FROM nodes n JOIN kept k ON n.path=k.parent
            ) SELECT path FROM kept""")
        sql.execute("CREATE UNIQUE INDEX protected_path ON protected(path)")
        if sql.execute("""SELECT 1 FROM protected JOIN nodes USING(path) JOIN remote USING(path)
            WHERE remote.directory!=nodes.directory LIMIT 1""").fetchone():
            raise SynoError(
                "File/directory replacement conflicts with pinned content. Previous index preserved.",
                errno.ESTALE,
            )
        sql.execute("DELETE FROM nodes WHERE path NOT IN (SELECT path FROM protected)")
        sql.execute("DROP TABLE protected")
        sql.execute(f"""INSERT INTO nodes({FIELDS}) SELECT {FIELDS} FROM remote WHERE true ORDER BY rowid
                        ON CONFLICT(path) DO UPDATE SET modified=excluded.modified WHERE nodes.directory=1""")
        sql.execute(
            "UPDATE nodes SET error='No strong ETag' WHERE directory=0 AND NOT strong_etag(etag)"
        )
        self._apply_policies()
        sql.execute("UPDATE connection SET refreshed=?,last_error=''", (int(time.time()),))

    def _apply_policies(self):
        self.sql.execute("""WITH RECURSIVE effective(path,keep) AS (
            SELECT '/',coalesce((SELECT keep FROM policies WHERE path='/'),0)
            UNION ALL SELECT n.path,coalesce(p.keep,e.keep) FROM nodes n
            JOIN effective e ON n.parent=e.path LEFT JOIN policies p ON p.path=n.path)
            UPDATE nodes SET pinned=(SELECT keep FROM effective WHERE effective.path=nodes.path)""")

    def policy(self, path: str, keep: bool):
        self.node(path)
        with self.sql:
            self.sql.execute("INSERT OR REPLACE INTO policies VALUES(?,?)", (path, keep))
            self._apply_policies()

    def files(self, path: str, pinned: bool = False):
        last = 0
        while True:
            rows = self.sql.execute(
                f"SELECT * FROM nodes WHERE {SUBTREE} AND directory=0 AND inode>? AND (?=0 OR pinned=1) ORDER BY inode LIMIT 128",
                (*subtree(path), last, pinned),
            ).fetchall()
            if not rows:
                return
            for row in rows:
                last = row["inode"]
                yield row

    def replacement(self, path: str) -> Entry | None:
        if not self.node(path)["conflict"]:
            raise SynoError("This file has no pending conflict.")
        row = self.sql.execute("SELECT * FROM remote WHERE path=?", (path,)).fetchone()
        return entry(row) if row else None

    def accept(self, path: str):
        incoming = self.replacement(path)
        with self.sql:
            if incoming:
                if self.node(path)["pinned"] and not self.obj(incoming):
                    raise SynoError("Replacement is not available offline.")
                self.sql.execute(
                    "UPDATE nodes SET size=?,modified=?,etag=?,conflict='',error='' WHERE path=?",
                    (incoming.size, incoming.modified, incoming.etag, path),
                )
            else:
                self.sql.execute("DELETE FROM nodes WHERE path=?", (path,))
                self.sql.execute("DELETE FROM policies WHERE path=?", (path,))
                while parent := path.rpartition("/")[0]:
                    result = self.sql.execute(
                        """DELETE FROM nodes WHERE path=? AND directory=1
                        AND NOT EXISTS(SELECT 1 FROM remote WHERE path=?)
                        AND NOT EXISTS(SELECT 1 FROM nodes WHERE parent=?)""",
                        (parent, parent, parent),
                    )
                    if not result.rowcount:
                        break
                    path = parent

    def obj(self, file: Entry):
        return self.sql.execute(
            "SELECT * FROM objects WHERE path=? AND etag=? AND size=?", key(file)
        ).fetchone()

    def error(self, path: str, message: str):
        with self.sql:
            self.sql.execute("UPDATE nodes SET error=? WHERE path=?", (message, path))
