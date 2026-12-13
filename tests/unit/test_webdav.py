import errno

import httpx
import pytest
import trio

from synodemand.errors import RevisionError, SynoError
from synodemand.webdav import Entry, WebDAV, href_path


def test_listing_and_conditional_download(dav, backend):
    dav.tree["/100% #é"] = b"data"

    async def run():
        await backend.connect()
        entries = [f async for f in backend.listing("/Docs")]
        assert not dav.gets
        assert [e.path for e in entries] == ["/Docs/a.txt", "/Docs/sub", "/Docs/100% #é"]
        assert entries[0].size == 5 and entries[0].modified > 0
        assert b"".join([b async for b in backend.download(entries[-1])]) == b"data"
        assert dav.gets[0].url.raw_path == b"/home/documents/100%25%20%23%C3%A9"

    trio.run(run)


@pytest.mark.parametrize(
    "href",
    [
        "https://evil.test/share/a",
        "//nas.test/share",
        "/share/../b",
        "/share%2Ftest",
        "/share/%252e%252e",
        "/share/x?y",
        "/share/#x",
        "http://nas.test/share/x",
    ],
)
def test_unsafe_href(href):
    with pytest.raises(SynoError):
        href_path(href, "https://nas.test/share")


def test_missing_tag(backend, dav):
    dav.tags["/a.txt"] = 'W/"weak"'

    async def run():
        entries = [e async for e in backend.listing("/Docs")]
        assert dav.requests[-1].method == "HEAD"
        with pytest.raises(RevisionError):
            _ = [b async for b in backend.download(entries[0])]
        assert not dav.gets

    trio.run(run)


@pytest.mark.parametrize("status", [301, 401, 403, 404, 500])
def test_rejected_http(backend, dav, status):
    dav.interceptor = lambda req: httpx.Response(
        status, headers={"Location": "https://other.test/"}
    )
    with pytest.raises(SynoError) as exc:
        trio.run(backend.connect)
    if status in (401, 403):
        assert exc.value.code == errno.EACCES
    assert len(dav.requests) == 1


@pytest.mark.parametrize(
    "payload",
    [
        b"<!DOCTYPE d [<!ENTITY x 'test'>]><d/>",
        b"<x/>",
        b"<multistatus xmlns='DAV:'/>",
        b"<broken",
        b"<multistatus xmlns='DAV:'><response/></multistatus>",
    ],
)
def test_bad_xml(backend, dav, payload):
    dav.interceptor = lambda req: httpx.Response(207, content=payload)
    with pytest.raises(SynoError):
        trio.run(backend.connect)


@pytest.mark.parametrize(
    ("etag", "body"),
    [('"rev2"', b"hello"), ('"rev1"', b"bad"), ('"rev1"', b"toolong"), ("", b"hello")],
)
def test_bad_get(backend, dav, etag, body):
    dav.interceptor = lambda req: httpx.Response(200, headers={"ETag": etag}, content=body)

    async def run():
        with pytest.raises(RevisionError):
            _ = [b async for b in backend.download(Entry("/Docs/a.txt", False, 5, 0, '"rev1"'))]

    trio.run(run)


def test_non_read_operations(config):
    async def run():
        async with WebDAV(config, "fake", httpx.MockTransport(lambda req: pytest.fail())) as client:
            with pytest.raises(SynoError):
                async with client.request("PUT", config.url + "/", {}):
                    pytest.fail()

    trio.run(run)


def test_head_recovery_and_limits(backend, dav, monkeypatch):
    dav.tags["/a.txt"] = ""
    dav.interceptor = lambda req: (
        httpx.Response(200, headers={"ETag": '"strong"', "Content-Length": "5"})
        if req.method == "HEAD"
        else None
    )

    async def run():
        entries = [e async for e in backend.listing("/Docs")]
        assert entries[0].etag == '"strong"'
        assert not dav.gets
        monkeypatch.setattr("synodemand.webdav.MAX_XML", 10)
        with pytest.raises(SynoError):
            await backend.connect()

    trio.run(run)


def test_changed_head(backend, dav):
    dav.tags["/a.txt"] = ""
    dav.interceptor = lambda req: (
        httpx.Response(200, headers={"ETag": '"strong"', "Content-Length": "6"})
        if req.method == "HEAD"
        else None
    )

    async def run():
        with pytest.raises(RevisionError):
            _ = [e async for e in backend.listing("/Docs")]

    trio.run(run)
