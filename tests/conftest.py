import httpx
import pytest
from dav import Dav

from synodemand.config import Config
from synodemand.webdav import WebDAV


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    for name in ("XDG_CONFIG_HOME", "XDG_DATA_HOME", "XDG_RUNTIME_DIR"):
        directory = tmp_path / name
        directory.mkdir(mode=0o700)
        monkeypatch.setenv(name, str(directory))


@pytest.fixture
def config(tmp_path):
    return Config(
        "https://nas.test:5006",
        "reader",
        {"Docs": "/home/documents"},
        str(tmp_path / "mount"),
        reserve=0,
        retries=0,
    )


@pytest.fixture
def dav():
    return Dav()


@pytest.fixture
def backend(config, dav):
    return WebDAV(config, "synthetic", httpx.MockTransport(dav.handle))
