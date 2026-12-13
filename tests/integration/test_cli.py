import json

import httpx
import pytest
from click.testing import CliRunner

from synodemand import cli
from synodemand.config import config_file, load
from synodemand.webdav import WebDAV


@pytest.fixture
def invoke(config, monkeypatch, dav):
    monkeypatch.setattr(cli, "password", lambda *a, **kw: "private-test-value")
    monkeypatch.setattr(
        cli, "WebDAV", lambda cfg, pw: WebDAV(cfg, pw, httpx.MockTransport(dav.handle))
    )
    runner = CliRunner()

    def command(*args, code=0):
        result = runner.invoke(cli.main, ["--json", *args], catch_exceptions=False)
        assert result.exit_code == code, result.output
        assert "private-test-value" not in result.output
        return json.loads(result.output)

    command(
        "configure",
        "--url",
        config.url,
        "--username",
        config.username,
        "--root",
        "Docs=/home/documents",
        "--mountpoint",
        config.mountpoint,
    )
    return command


def test_flow(invoke, dav, config):
    assert load().identity == config.identity
    assert "private-test-value" not in config_file().read_text()
    assert invoke("connect")["connected"]
    assert invoke("refresh")["indexed"]
    assert invoke("status", "Docs/a.txt")["state"] == "online-only"
    assert not dav.gets
    assert invoke("pin", config.mountpoint + "/Docs")["available"] == 2
    assert invoke("cache", "status")["used"] == 10
    assert invoke("free-space", "Docs")["freed_bytes"] == 0
    invoke("unpin", "Docs")
    assert invoke("free-space", "Docs/a.txt")["freed_bytes"] == 5
    assert invoke("cache", "clean")["freed_bytes"] == 5
    assert invoke("pin", "Docs", "--offline", code=3)["failed"] == 2
    invoke("unmount", code=1)
    assert len(dav.gets) == 2


def test_probe_ignored_precondition(invoke, dav):
    invoke("refresh")
    assert invoke("connect", "--probe-file", "Docs/a.txt")["revision_tested"]
    assert len(dav.gets) == 2
    dav.interceptor = lambda r: httpx.Response(200, content=b"hello") if r.method == "GET" else None
    assert "If-Match" in invoke("connect", "--probe-file", "Docs/a.txt", code=1)["error"]


def test_reconcile(invoke, dav):
    invoke("refresh")
    invoke("pin", "Docs")
    dav.tree["/a.txt"] = b"updated"
    dav.tags["/a.txt"] = '"next"'
    dav.tree["/new"] = b"new file"
    assert invoke("refresh", code=3)["conflicts"] == 1
    assert invoke("status", "Docs/new")["cached"]
    assert invoke("status", "Docs/a.txt")["size"] == 5
    invoke("resolve", "--accept-remote", "Docs/a.txt")
    assert invoke("status", "Docs/a.txt")["size"] == 7


def test_failure_redaction(invoke, dav):
    dav.interceptor = lambda r: httpx.Response(401, content=b"private-test-value")
    assert "denied" in invoke("refresh", code=1)["error"]
    assert invoke("status")["refreshed"] is None


def test_cli_exit_status():
    result = CliRunner().invoke(cli.main, ["status", "--json"])
    assert result.exit_code == 1
    assert "configure" in json.loads(result.output)["error"]


def test_pending_page(invoke, dav):
    dav.tree.update({f"/x{i}": b"data" for i in range(9)})
    invoke("refresh")
    invoke("pin", "Docs", "--offline", code=3)
    first = invoke("status", "--issues")
    assert len(first["issues"]) == 6
    second = invoke("status", "--issues", "--after", str(first["next_after"]))
    assert not second["next_after"]
    assert len({row["path"] for row in first["issues"] + second["issues"]}) == 11
