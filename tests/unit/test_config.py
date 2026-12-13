from dataclasses import replace
from pathlib import Path

import pytest

from synodemand.config import config_file, data_dir, load, save
from synodemand.errors import SynoError
from synodemand.paths import check_mountpoint, decode_path


def test_config(config):
    save(config)
    assert config == load()
    assert config_file().stat().st_mode & 0o777 == 0o600
    assert config.remote("/Docs/a b") == "/home/documents/a b"
    assert config.virtual(config.mountpoint + "/Docs") == "/Docs"
    assert replace(config, username="another").storage != config.storage
    assert replace(config, roots={"Other": "/data"}).storage != config.storage
    config_file().chmod(0o644)
    with pytest.raises(SynoError):
        load()


@pytest.mark.parametrize(
    "url",
    [
        "http://nas",
        "https://pass@nas",
        "https://nas?a",
        "https://nas/..",
        "https://nas/%2f",
        "https://nas\\user",
        "https://nas:0",
    ],
)
def test_endpoint(config, url):
    with pytest.raises(SynoError):
        replace(config, url=url)


@pytest.mark.parametrize(
    "path", ["/%2e%2e", "/%00", "/%252f", "/x%5c", "/bad%", "/%ff", "/a//b", "/a\n", "/%E2%80%AE"]
)
def test_traversal(path):
    with pytest.raises(SynoError):
        decode_path(path)


def test_overlap(config, tmp_path):
    with pytest.raises(SynoError):
        replace(config, roots={"a": "/Docs", "b": "/Docs/k"})
    with pytest.raises(SynoError):
        check_mountpoint(data_dir(), [data_dir()])
    point = Path(config.mountpoint)
    check_mountpoint(point, [data_dir()])
    link = tmp_path / "link"
    link.symlink_to(point)
    with pytest.raises(SynoError):
        check_mountpoint(link, [])
    (point / "occupied").touch()
    with pytest.raises(SynoError):
        check_mountpoint(point, [])
