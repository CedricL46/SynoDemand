import tracemalloc
from dataclasses import replace

import httpx
import pytest
import trio

from synodemand.cache import Cache
from synodemand.database import Database
from synodemand.errors import SynoError
from synodemand.webdav import CHUNK, Entry, WebDAV


class Generated(httpx.AsyncByteStream):
    async def __aiter__(self):
        for _ in range(128):
            yield bytes(CHUNK)


def test_bounded_memory(config):
    def handle(req):
        return httpx.Response(200, headers={"ETag": '"v1"'}, stream=Generated())

    async def run():
        async with WebDAV(config, "fixture", httpx.MockTransport(handle)) as backend:
            with Database(config) as db:
                cache = Cache(db, backend)
                file = Entry("/Docs/large", False, 128 * CHUNK, 0, '"v1"')
                tracemalloc.start()
                try:
                    path = await cache.ensure(file)
                    assert path.stat().st_size == 16 * 1024**2
                    assert tracemalloc.get_traced_memory()[1] < 4 * 1024**2
                finally:
                    tracemalloc.stop()

    trio.run(run)


def test_reserve(config, backend, dav):
    with Database(replace(config, reserve=2**62)) as db:
        cache = Cache(db, backend)
        with pytest.raises(SynoError):
            trio.run(cache.ensure, Entry("/Docs/a.txt", False, 5, 0, '"rev1"'))
        assert not dav.gets and cache.used == 0
