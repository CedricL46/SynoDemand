import errno
import re
import ssl
import uuid
from collections.abc import AsyncGenerator, AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass, replace
from email.utils import parsedate_to_datetime
from urllib.parse import urlsplit
from xml.etree.ElementTree import Element, ParseError, TreeBuilder

import httpx
import trio
from defusedxml.common import DefusedXmlException
from defusedxml.ElementTree import DefusedXMLParser

from .config import Config, endpoint
from .errors import Offline, RevisionError, SynoError
from .paths import child, decode_path, encode_path

DAV = "{DAV:}"
PROPERTIES = b"""<?xml version="1.0"?>
<d:propfind xmlns:d="DAV:"><d:prop>
<d:resourcetype/><d:getcontentlength/><d:getlastmodified/><d:getetag/>
</d:prop></d:propfind>"""
MAX_XML = 64 * 1024**2
CHUNK = 128 * 1024


@dataclass(frozen=True)
class Entry:
    path: str
    directory: bool
    size: int = 0
    modified: int = 0
    etag: str = ""


def strong(tag: str) -> bool:
    return re.fullmatch(r'"[!#-~]{0,1024}"', tag) is not None


def timestamp(text: str) -> int:
    try:
        date = parsedate_to_datetime(text)
        if date.tzinfo is not None and 0 <= date.timestamp() < 2**63 / 1e9:
            return int(date.timestamp())
    except (TypeError, ValueError, OverflowError):
        pass
    raise SynoError("Invalid WebDAV modification date.", errno.EPROTO)


def length(value: str) -> int:
    if not re.fullmatch("[0-9]{1,19}", value) or int(value) >= 2**63:
        raise SynoError("Invalid WebDAV content length.", errno.EPROTO)
    return int(value)


def href_path(href: str, requested: str) -> str:
    if not href or any(c in href for c in "?#\\") or any(ord(c) < 32 for c in href):
        raise SynoError("Invalid WebDAV href.")
    try:
        parsed = urlsplit(href)
        base = urlsplit(requested)
        if parsed.scheme or parsed.netloc:
            if not parsed.scheme or endpoint(f"{parsed.scheme}://{parsed.netloc}") != endpoint(
                f"{base.scheme}://{base.netloc}"
            ):
                raise SynoError("WebDAV href changed origin.")
        elif not href.startswith("/") or href.startswith("//"):
            raise SynoError("Expected an absolute WebDAV href.")
    except ValueError:
        raise SynoError("Malformed WebDAV href.") from None
    return decode_path(parsed.path)


def parse_response(node: Element, requested: str, parent: str) -> Entry:
    if len(node.findall(DAV + "href")) != 1 or node.find(DAV + "status") is not None:
        raise SynoError("Incomplete WebDAV response.", errno.EPROTO)
    resource = href_path(node.findtext(DAV + "href") or "", requested)
    folder = decode_path(urlsplit(requested).path)
    if resource == folder:
        path = parent
    else:
        base, _, name = resource.rpartition("/")
        if (base or "/") != folder:
            raise SynoError("WebDAV returned an entry outside the requested directory.")
        path = child(parent, name)
    values: dict[str, Element] = {}
    for group in node.findall(DAV + "propstat"):
        status = (group.findtext(DAV + "status") or "").split()
        if len(status) < 2 or not status[0].startswith("HTTP/") or status[1] not in ("200", "404"):
            raise SynoError("WebDAV property access failed.", errno.EPROTO)
        prop = group.find(DAV + "prop")
        if prop is None:
            raise SynoError("Missing WebDAV properties.", errno.EPROTO)
        for value in prop:
            if value.tag in values:
                raise SynoError("Duplicate WebDAV property.", errno.EPROTO)
            if status[1] == "200":
                values[value.tag] = value
    kind = values.get(DAV + "resourcetype")
    if kind is None or any(item.tag != DAV + "collection" for item in kind):
        raise SynoError("Missing or unsupported WebDAV resource type.", errno.EPROTO)
    directory = kind.find(DAV + "collection") is not None

    def field(name: str) -> str:
        item = values.get(DAV + name)
        return (item.text or "").strip() if item is not None else ""

    date = field("getlastmodified")
    return Entry(
        path,
        directory,
        0 if directory else length(field("getcontentlength")),
        timestamp(date) if date or not directory else 0,
        field("getetag") if not directory else "",
    )


class MultiStatus:
    def __init__(self):
        self.depth = 0
        self.count = 0
        self.nodes = 0
        self.builder = TreeBuilder()
        self.ready: list[Element] = []
        self.field_size = 0

    def start(self, tag, attrs):
        self.depth += 1
        if self.depth == 1:
            if tag != DAV + "multistatus":
                raise SynoError("Expected WebDAV multistatus.")
            return
        if self.depth == 2:
            if tag != DAV + "response":
                raise SynoError("Unexpected WebDAV response element.")
            self.count += 1
            self.nodes = 0
            self.builder = TreeBuilder()
        self.field_size = 0
        self.nodes += 1
        if self.depth > 24 or self.count > 200001 or self.nodes > 256:
            raise SynoError("WebDAV XML complexity limit exceeded.")
        self.builder.start(tag, attrs)

    def data(self, text):
        if self.depth >= 2:
            self.field_size += len(text)
            if self.field_size > 16384:
                raise SynoError("WebDAV property exceeds 16 KiB.")
            self.builder.data(text)

    def end(self, tag):
        if self.depth >= 2:
            self.builder.end(tag)
        if self.depth == 2:
            self.ready.append(self.builder.close())
        self.depth -= 1

    def close(self):
        if not self.count:
            raise SynoError("Empty WebDAV response.")


def tls_context(config: Config) -> ssl.SSLContext:
    ctx = ssl.create_default_context()
    if config.ca_file:
        try:
            ctx.load_verify_locations(cafile=config.ca_file)
        except OSError:
            raise SynoError("Unable to load private CA certificate.") from None
    return ctx


class WebDAV:
    def __init__(
        self, config: Config, password: str, transport: httpx.AsyncBaseTransport | None = None
    ):
        self.config = config
        self.client = httpx.AsyncClient(
            auth=httpx.BasicAuth(config.username, password),
            verify=tls_context(config),
            headers={"Accept-Encoding": "identity"},
            trust_env=False,
            follow_redirects=False,
            timeout=config.timeout,
            transport=transport,
            limits=httpx.Limits(max_connections=config.downloads + 2),
        )

    async def __aenter__(self):
        return self

    async def __aexit__(self, *args):
        await self.client.aclose()

    def url(self, path: str) -> str:
        return self.config.url + encode_path(self.config.remote(path))

    @asynccontextmanager
    async def request(
        self, method: str, url: str, headers: dict[str, str], *, probe_mismatch: bool = False
    ) -> AsyncIterator[httpx.Response]:
        if method not in ("HEAD", "GET", "PROPFIND") or not url.startswith(self.config.url + "/"):
            raise SynoError("Refusing unsafe request.")
        content = PROPERTIES if method == "PROPFIND" else None
        for attempt in range(self.config.retries + 1):
            started = False
            try:
                async with self.client.stream(
                    method, url, headers=headers, content=content
                ) as response:
                    status = response.status_code
                    if status in (401, 403):
                        raise SynoError("WebDAV authentication or permission denied.", errno.EACCES)
                    if status in (404, 410) or (status == 412 and not probe_mismatch):
                        raise RevisionError(
                            "Remote entry is missing or changed. Check the root and refresh."
                        )
                    if status not in (502, 503, 504) or attempt == self.config.retries:
                        if 300 <= status < 400:
                            raise SynoError(
                                "Redirects are disabled. Configure the direct HTTPS endpoint.",
                                errno.EPROTO,
                            )
                        if status >= 500 and not (method == "HEAD" and status == 501):
                            raise SynoError(f"WebDAV server error (HTTP {status}).", errno.EIO)
                        if (
                            response.headers.get("content-encoding", "identity").lower()
                            != "identity"
                        ):
                            raise SynoError("Unexpected encoded response.", errno.EPROTO)
                        started = True
                        yield response
                        return
            except httpx.HTTPError as exc:
                if isinstance(exc.__cause__, ssl.SSLError) or "CERTIFICATE_VERIFY_FAILED" in str(
                    exc
                ):
                    raise SynoError("TLS certificate verification failed.", errno.EACCES) from None
                if started:
                    raise SynoError("WebDAV transfer interrupted.", errno.EIO) from None
                if attempt == self.config.retries:
                    raise Offline() from None
            await trio.sleep(0.25 * 2**attempt)

    async def with_validator(self, entry: Entry) -> Entry:
        if entry.directory or strong(entry.etag):
            return entry
        async with self.request("HEAD", self.url(entry.path), {}) as reply:
            if reply.status_code in (405, 501):
                return entry
            if reply.status_code != 200:
                raise SynoError("WebDAV metadata check failed.", errno.EPROTO)
            if (
                "content-length" in reply.headers
                and length(reply.headers["content-length"]) != entry.size
            ):
                raise RevisionError()
            if (
                "last-modified" in reply.headers
                and timestamp(reply.headers["last-modified"]) != entry.modified
            ):
                raise RevisionError()
            return replace(entry, etag=reply.headers.get("etag", ""))

    async def listing(
        self, path: str, *, probe: bool = False, include_self: bool = False
    ) -> AsyncGenerator[Entry, None]:
        url = self.url(path).rstrip("/") + "/"
        headers = {"Depth": "0" if probe else "1", "Content-Type": "application/xml; charset=utf-8"}
        target = MultiStatus()
        parser = DefusedXMLParser(
            target=target, forbid_dtd=True, forbid_entities=True, forbid_external=True
        )
        found = False
        total = 0
        async with self.request("PROPFIND", url, headers) as reply:
            if reply.status_code != 207:
                raise SynoError(
                    f"Expected WebDAV listing, received HTTP {reply.status_code}.", errno.EPROTO
                )
            try:
                async for block in reply.aiter_bytes(32768):
                    total += len(block)
                    if total > MAX_XML:
                        raise SynoError("WebDAV listing exceeded 64 MiB.")
                    parser.feed(block)
                    for node in target.ready:
                        entry = parse_response(node, url, path)
                        if entry.path == path:
                            if not entry.directory or found:
                                raise SynoError("Inconsistent WebDAV directory.")
                            found = True
                            if include_self:
                                yield entry
                        elif probe:
                            raise SynoError("Unexpected child in probe.")
                        else:
                            yield await self.with_validator(entry)
                    target.ready.clear()
                parser.close()
            except (ParseError, DefusedXmlException, UnicodeError, LookupError):
                raise SynoError("Invalid or unsafe WebDAV XML.", errno.EPROTO) from None
        if not found:
            raise SynoError("Incomplete directory listing.", errno.EPROTO)

    async def connect(self) -> None:
        for alias in self.config.roots:
            async for _ in self.listing("/" + alias, probe=True):
                raise SynoError("Unexpected WebDAV response.")

    async def download(self, entry: Entry) -> AsyncGenerator[bytes, None]:
        if entry.directory or not strong(entry.etag):
            raise RevisionError("No strong ETag. Cannot verify this download.")
        async with self.request("GET", self.url(entry.path), {"If-Match": entry.etag}) as reply:
            if (
                reply.status_code != 200
                or "content-range" in reply.headers
                or reply.headers.get("etag") != entry.etag
            ):
                raise RevisionError("GET did not confirm the indexed revision.")
            if (
                "content-length" in reply.headers
                and length(reply.headers["content-length"]) != entry.size
            ):
                raise RevisionError("Inconsistent file size.")
            total = 0
            async for block in reply.aiter_bytes(CHUNK):
                total += len(block)
                if total > entry.size:
                    raise RevisionError("Excess WebDAV data.")
                yield block
            if total != entry.size:
                raise SynoError("Incomplete WebDAV download.", errno.EIO)

    async def probe_revision(self, file: Entry):
        if file.directory or file.size > 1024**2 or not strong(file.etag):
            raise SynoError("Select an indexed file up to 1 MiB with a strong ETag.")
        mismatch = '"synodemand-' + uuid.uuid4().hex + '"'
        async with self.request(
            "GET", self.url(file.path), {"If-Match": mismatch}, probe_mismatch=True
        ) as reply:
            if reply.status_code != 412:
                raise RevisionError("Server did not reject a deliberately incorrect If-Match.")
        async for _ in self.download(file):
            pass
