import errno
import hashlib
import os
import uuid
from dataclasses import replace

import httpx
import pytest
import trio

from synodemand.cache import Cache
from synodemand.database import Database, entry
from synodemand.errors import Offline, RevisionError, SynoError


@pytest.fixture
def cache(config, backend):
    with Database(replace(config, budget=8)) as db:
        trio.run(db.refresh, backend)
        yield Cache(db, backend)


A = "/Docs/a.txt"
B = "/Docs/sub/b"


def read(cache, path=A):
    return trio.run(cache.ensure, entry(cache.db.node(path))).read_bytes()


def test_reads_restart(cache, dav):
    assert cache.status(A)["state"] == "online-only"
    assert read(cache) == read(cache) == b"hello"
    assert cache.status(A)["state"] == "cached"
    assert len(dav.gets) == 1
    cache.db.policy(A, True)
    with Database(cache.config) as db:
        offline = Cache(db, None)
        assert read(offline) == b"hello"
        assert offline.status(A)["state"] == "pinned"
        with pytest.raises(Offline):
            read(offline, B)
        assert read(offline) == b"hello"


def test_coalesce(cache, dav):
    async def run():
        async with trio.open_nursery() as nursery:
            for _ in range(10):
                nursery.start_soon(cache.ensure, entry(cache.db.node(A)))

    trio.run(run)
    assert len(dav.gets) == 1 and cache.used == 5 and not cache.transfers


def test_lru_active_and_pins(cache, dav):
    first = entry(cache.db.node(A))
    read(cache)
    cache.hold(first)
    with pytest.raises(SynoError) as error:
        read(cache, B)
    assert error.value.code == errno.ENOSPC
    assert cache.free("/") == 0 and read(cache) == b"hello"
    cache.release(first)
    cache.db.policy(A, True)
    with pytest.raises(SynoError):
        read(cache, B)
    assert cache.free(A) == 0
    cache.db.policy(A, False)
    assert read(cache, B) == b"world"
    assert not cache.status(A)["cached"]
    assert cache.free("/Docs/sub") == 5 and cache.used == 0


def test_recursive_policy(config, backend, dav):
    with Database(config) as db:
        trio.run(db.refresh, backend)
        cache = Cache(db, backend)
        db.policy("/Docs", True)
        assert trio.run(cache.fill, "/Docs")["available"] == 2
        dav.tree["/sub/x"] = b"child"
        trio.run(db.refresh, backend)
        assert cache.status()["incomplete"] == 1
        assert trio.run(cache.fill, "/")["available"] == 3
        assert len(dav.gets) == 3
        assert cache.free("/") == 0
        db.policy("/Docs/sub", False)
        assert cache.free("/") == 10


@pytest.mark.parametrize("deleted", [True, False])
def test_conflict(cache, dav, backend, deleted):
    cache.db.policy(B, True)
    assert read(cache, B) == b"world"
    if deleted:
        del dav.tree["/sub/b"]
        del dav.tree["/sub"]
    else:
        dav.tree["/sub/b"] = b"ok"
        dav.tags["/sub/b"] = '"r2"'
    trio.run(cache.db.refresh, backend)
    assert cache.status()["conflicts"] == 1
    assert cache.db.node("/")["inode"] == 1
    assert cache.db.node("/Docs/sub")["directory"]
    assert cache.free("/") == 0 and read(cache, B) == b"world"
    trio.run(cache.resolve, B)
    if deleted:
        with pytest.raises(SynoError):
            cache.db.node(B)
    else:
        assert read(cache, B) == b"ok"
    assert cache.free("/") == 5


def test_remote_changed(cache, dav):
    dav.tags["/a.txt"] = '"changed"'
    with pytest.raises(RevisionError):
        read(cache)
    assert cache.used == 0 and not list(cache.db.blobs.iterdir())


class Broken(httpx.AsyncByteStream):
    async def __aiter__(self):
        yield b"ab"
        raise httpx.ReadError("disconnected")


def test_interrupted(cache, dav):
    assert read(cache) == b"hello"
    dav.interceptor = lambda req: httpx.Response(200, headers={"ETag": '"rev1"'}, stream=Broken())
    with pytest.raises(SynoError):
        read(cache, B)
    assert cache.used == 5 and cache.reserved == 0 and read(cache) == b"hello"
    assert len(list(cache.db.blobs.iterdir())) == 1


def test_enospc(cache, monkeypatch):
    def fail(fd):
        raise OSError(errno.ENOSPC, "injected")

    monkeypatch.setattr(os, "fsync", fail)
    with pytest.raises(SynoError) as exc:
        read(cache)
    assert exc.value.code == errno.ENOSPC
    assert cache.used == 0 and not list(cache.db.blobs.iterdir())


def test_restart_recovery(cache):
    read(cache)
    path = next(cache.db.blobs.iterdir())
    assert (
        hashlib.sha256(path.read_bytes()).hexdigest()
        == cache.db.obj(entry(cache.db.node(A)))["sha256"]
    )
    path.write_bytes(b"bogus")
    partial = cache.db.blobs / (uuid.uuid4().hex + ".part")
    partial.touch()
    oid = uuid.uuid4().hex
    orphan = cache.db.blobs / oid
    orphan.touch()
    with cache.db.sql:
        cache.db.sql.execute("INSERT INTO pending VALUES(?)", (oid,))
    offline = Cache(cache.db, None)
    assert not partial.exists() and not orphan.exists()
    with pytest.raises(SynoError):
        read(offline)
    assert not offline.status(A)["cached"] and path.read_bytes() == b"bogus"


def test_cancelled_download(cache, dav):
    ready = trio.Event()

    class Waiting(httpx.AsyncByteStream):
        async def __aiter__(self):
            ready.set()
            await trio.sleep_forever()
            yield b"unexpected"

    dav.interceptor = lambda req: httpx.Response(200, headers={"ETag": '"rev1"'}, stream=Waiting())

    async def run():
        async with trio.open_nursery() as nursery:
            nursery.start_soon(cache.ensure, entry(cache.db.node(A)))
            await ready.wait()
            assert cache.status(A)["state"] == "downloading"
            nursery.cancel_scope.cancel()

    trio.run(run)
    assert cache.used == cache.reserved == 0 and not cache.transfers
    assert not list(cache.db.blobs.iterdir())
    dav.interceptor = None
    assert read(cache) == b"hello"


def test_failed_conflict_resolution(cache, dav, backend):
    cache.db.policy(A, True)
    assert read(cache) == b"hello"
    dav.tags["/a.txt"] = '"next"'
    dav.tree["/a.txt"] = b"changed"
    trio.run(cache.db.refresh, backend)
    with pytest.raises(SynoError) as error:
        trio.run(cache.resolve, A)
    assert error.value.code == errno.ENOSPC
    assert cache.status(A)["conflict"] == "changed"
    assert read(cache) == b"hello"


def test_lru_order(config, dav, backend):
    dav.tree["/c"] = b"third"
    with Database(replace(config, budget=10)) as db:
        trio.run(db.refresh, backend)
        cache = Cache(db, backend)
        read(cache, A)
        read(cache, B)
        read(cache, A)
        read(cache, "/Docs/c")
        assert cache.status(A)["cached"]
        assert not cache.status(B)["cached"]
        assert cache.used == 10
