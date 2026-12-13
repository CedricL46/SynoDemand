import base64
import errno
import importlib.util
import os
import ssl
import subprocess
import sys
import threading
import time
from contextlib import closing
from dataclasses import replace
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import httpx
import pytest
import trio

from synodemand.cache import Cache
from synodemand.config import save
from synodemand.control import request, socket_path
from synodemand.database import Database
from synodemand.errors import SynoError
from synodemand.webdav import WebDAV, tls_context


@pytest.fixture
def cert(tmp_path):
    cert = tmp_path / "cert.pem"
    key = tmp_path / "key.pem"
    subprocess.run(
        [
            "openssl",
            "req",
            "-x509",
            "-newkey",
            "rsa:2048",
            "-nodes",
            "-days",
            "1",
            "-keyout",
            str(key),
            "-out",
            str(cert),
            "-subj",
            "/CN=localhost",
            "-addext",
            "subjectAltName=DNS:localhost,IP:127.0.0.1",
        ],
        check=True,
        capture_output=True,
    )
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.load_cert_chain(cert, key)
    return str(cert), context


def handshake(client, server, host):
    cin, cout, sin, sout = [ssl.MemoryBIO() for _ in range(4)]
    c = client.wrap_bio(cin, cout, server_hostname=host)
    s = server.wrap_bio(sin, sout, server_side=True)
    for _ in range(12):
        for peer, output, destination in [(c, cout, sin), (s, sout, cin)]:
            try:
                peer.do_handshake()
            except ssl.SSLWantReadError:
                pass
            destination.write(output.read())
        if c.version() and s.version():
            return
    pytest.fail("TLS handshake did not finish")


def test_tls_validation_in_memory(config, cert):
    name, server = cert
    trusted = tls_context(replace(config, ca_file=name))
    handshake(trusted, server, "localhost")
    with pytest.raises(ssl.SSLCertVerificationError):
        handshake(tls_context(config), server, "localhost")
    with pytest.raises(ssl.SSLCertVerificationError):
        handshake(trusted, server, "another.invalid")


@pytest.fixture
def https_server(config, cert, dav):
    class Handler(BaseHTTPRequestHandler):
        def handle_dav(self):
            self.rfile.read(int(self.headers.get("Content-Length", "0")))
            if self.headers.get("Authorization") != (
                "Basic " + base64.b64encode(b"reader:fixture").decode()
            ):
                self.send_error(401)
                return
            req = httpx.Request(
                self.command, "https://nas.test" + self.path, headers=dict(self.headers)
            )
            response = dav.handle(req)
            self.send_response(response.status_code)
            for key, value in response.headers.items():
                self.send_header(key, value)
            self.end_headers()
            if self.command != "HEAD":
                self.wfile.write(response.content)

        do_PROPFIND = do_GET = do_HEAD = handle_dav

    name, context = cert
    try:
        server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    except PermissionError:
        pytest.skip("Loopback sockets are not permitted")
    with closing(server):
        server.socket = context.wrap_socket(server.socket, server_side=True)
        worker = threading.Thread(target=server.serve_forever, daemon=True)
        worker.start()
        try:
            yield replace(config, url=f"https://127.0.0.1:{server.server_port}", ca_file=name)
        finally:
            server.shutdown()
            worker.join(5)


@pytest.mark.https
def test_https(https_server, dav):
    async def run():
        async with WebDAV(https_server, "fixture") as backend:
            await backend.connect()
            with Database(https_server) as db:
                await db.refresh(backend)
                assert not dav.gets
                cache = Cache(db, backend)
                db.policy("/Docs", True)
                assert (await cache.fill("/Docs"))["available"] == 2
        for settings, pw in [
            (replace(https_server, ca_file=""), "fixture"),
            (https_server, "wrong"),
        ]:
            async with WebDAV(settings, pw) as backend:
                with pytest.raises(SynoError) as error:
                    await backend.connect()
                assert error.value.code == errno.EACCES

    trio.run(run)


@pytest.mark.fuse
@pytest.mark.skipif(
    not os.access("/dev/fuse", os.R_OK | os.W_OK)
    or not importlib.util.find_spec("pyfuse3")
    or os.geteuid() == 0,
    reason="Requires non-root FUSE and pyfuse3",
)
@pytest.mark.parametrize("offline", [False, True])
def test_kernel_mount(https_server, dav, offline):
    config = https_server
    save(config)

    async def index():
        async with WebDAV(config, "fixture") as backend:
            with Database(config) as db:
                await db.refresh(backend)
                if offline:
                    db.policy("/Docs/a.txt", True)
                    await Cache(db, backend).fill("/Docs")

    trio.run(index)
    dav.requests.clear()
    point = Path(config.mountpoint)
    script = "from synodemand import cli; cli.password=lambda *a,**kw:'fixture'; cli.main()"
    args = [sys.executable, "-c", script, "mount"] + (["--offline"] if offline else [])
    with subprocess.Popen(args, stdout=subprocess.PIPE, stderr=subprocess.PIPE) as owner:
        try:
            deadline = time.monotonic() + 10
            while not (point.is_mount() and socket_path().exists()):
                assert owner.poll() is None, owner.communicate()
                assert time.monotonic() < deadline
                time.sleep(0.05)
            folder = point / "Docs"
            assert sorted(os.listdir(folder)) == ["a.txt", "sub"]
            path = folder / "a.txt"
            assert path.stat().st_size == 5 and not dav.gets
            with path.open("rb") as f:
                f.seek(2)
                assert f.read(2) == b"ll"
            assert path.read_bytes() == b"hello"
            assert len(dav.gets) == (0 if offline else 1)
            if offline:
                with pytest.raises(OSError) as error:
                    (folder / "sub" / "b").read_bytes()
                assert error.value.errno in (errno.ENETUNREACH, errno.EIO)
            for action in (
                lambda: path.open("wb"),
                path.unlink,
                lambda: path.rename(folder / "new"),
                lambda: (folder / "x").mkdir(),
            ):
                with pytest.raises(OSError) as denial:
                    action()
                assert denial.value.errno in (errno.EROFS, errno.EACCES)
            assert trio.run(request, config, "status", "/Docs/a.txt")["cached"]
            assert trio.run(request, config, "unmount", None)["unmounting"]
            assert owner.wait(10) == 0
        finally:
            if owner.poll() is None:
                owner.terminate()
                try:
                    owner.wait(5)
                except subprocess.TimeoutExpired:
                    owner.kill()
    assert not point.is_mount() and not socket_path().exists()
