import pytest
import trio

from synodemand import desktop
from synodemand.cache import Cache
from synodemand.config import save
from synodemand.control import Controller
from synodemand.database import Database
from synodemand.errors import SynoError
from synodemand.service import Service


def test_desktop_boundaries(config, monkeypatch):
    save(config)
    notifications = []
    calls = []

    async def request(cfg, action, path):
        calls.append((action, path))
        return {"freed_bytes": 0}

    monkeypatch.setattr(desktop, "notify", notifications.append)
    monkeypatch.setattr(desktop, "request", request)
    for path in (config.mountpoint + "more/a", config.mountpoint + "/../secret", "/Docs/a"):
        with pytest.raises(SynoError):
            desktop.perform("pin", path)
    desktop.perform("free-space", config.mountpoint + "/Docs/$(choose) 'name' %")
    assert calls == [("free-space", "/Docs/$(choose) 'name' %")]
    assert notifications[-1] == "Released 0 local bytes."


def test_overlay_protocol(config, backend, dav):
    with Database(config) as db:
        trio.run(db.refresh, backend)
        controller = Controller(Service(Cache(db, backend), True))
        result = trio.run(
            controller.dispatch,
            {"command": "overlay", "paths": ["/Docs/a.txt", "/missing", "/Docs"]},
        )
        assert result == {"mountpoint": config.mountpoint, "states": ["online-only", "", ""]}
        assert not dav.gets
        with pytest.raises(SynoError):
            trio.run(controller.dispatch, {"command": "overlay", "paths": ["/"] * 33})
