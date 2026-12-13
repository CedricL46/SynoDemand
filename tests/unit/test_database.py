import sqlite3
from dataclasses import replace

import httpx
import pytest
import trio

from synodemand.database import Database, ownership
from synodemand.errors import SynoError


def test_restart(config, backend, dav):
    with ownership(), Database(config) as db:
        trio.run(db.refresh, backend)
        assert db.node("/")["inode"] == 1
        assert db.node("/Docs")["modified"] > 0
        assert not dav.gets
        assert [row["name"] for row in db.children("/Docs", 0)] == ["a.txt", "sub"]
        db.policy("/Docs", True)
        db.policy("/Docs/sub", False)
        assert [r["path"] for r in db.files("/", True)] == ["/Docs/a.txt"]
    dav.tree["/new"] = b"file"
    with Database(config) as db:
        assert db.info["refreshed"]
        assert db.node("/Docs/sub/b")["size"] == 5
        trio.run(db.refresh, backend)
        assert db.node("/Docs/new")["pinned"]
        assert not db.node("/Docs/sub/b")["pinned"]
        assert db.node("/")["inode"] == 1
        assert db.node("/Docs")["modified"] > 0


def test_incomplete_scan(config, backend, dav):
    with Database(config) as db:
        trio.run(db.refresh, backend)
        del dav.tree["/a.txt"]
        dav.interceptor = lambda r: httpx.Response(500) if r.url.path.endswith("/sub/") else None
        with pytest.raises(SynoError):
            trio.run(db.refresh, backend)
        assert db.node("/Docs/a.txt")["size"] == 5 and db.info["last_error"]
        dav.interceptor = None
        trio.run(db.refresh, backend)
        with pytest.raises(SynoError):
            db.node("/Docs/a.txt")


def test_exclusion_and_identity(config):
    with ownership(), Database(config) as db:
        with pytest.raises(SynoError), ownership():
            pytest.fail()
        with db.sql:
            db.sql.execute("UPDATE connection SET identity='invalid'")
    with pytest.raises(SynoError):
        Database(config)
    with Database(replace(config, username="other")) as other:
        assert not other.info["refreshed"]


def test_damaged_db(config):
    with Database(config):
        pass
    path = config.storage / "index.sqlite3"
    path.write_bytes(b"corrupt database")
    with pytest.raises(sqlite3.DatabaseError):
        Database(config)
    assert path.read_bytes() == b"corrupt database"


def test_abrupt_exit_rolls_back_snapshot(config, backend):
    import subprocess
    import sys

    with Database(config) as db:
        trio.run(db.refresh, backend)
        db.policy("/Docs", True)
    program = """import os, sqlite3, sys
db=sqlite3.connect(sys.argv[1])
db.execute("BEGIN IMMEDIATE")
db.execute("DELETE FROM nodes")
db.execute("DELETE FROM policies")
os._exit(29)
"""
    result = subprocess.run([sys.executable, "-c", program, str(config.storage / "index.sqlite3")])
    assert result.returncode == 29
    with Database(config) as db:
        assert db.node("/Docs/a.txt")["pinned"]


def test_type_change_refuses_unsafe_publication(config, backend, dav):
    from synodemand.cache import Cache

    with Database(config) as db:
        trio.run(db.refresh, backend)
        db.policy("/Docs/sub", True)
        trio.run(Cache(db, backend).fill, "/")
        del dav.tree["/sub/b"]
        dav.tree["/sub"] = b"file"
        with pytest.raises(SynoError):
            trio.run(db.refresh, backend)
        assert db.node("/Docs/sub/b")["pinned"]
        dav.tree["/sub"] = None
        trio.run(db.refresh, backend)
        assert db.node("/Docs/sub/b")["conflict"] == "deleted"
