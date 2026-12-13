import errno

from .cache import Cache
from .errors import SynoError
from .paths import absolute


class Service:
    def __init__(self, cache: Cache, mounted: bool = False):
        self.cache = cache
        self.db = cache.db
        self.mounted = mounted

    def local(self, command: str, path: str | None = None, after: int = 0) -> dict:
        if path is not None:
            absolute(path)
        if command == "issues":
            return self.cache.issues(path or "/", after)
        if command in ("status", "cache-status"):
            return {
                **self.cache.status(path),
                "mounted": self.mounted,
                "mountpoint": self.db.config.mountpoint,
                "network_enabled": self.cache.backend is not None,
            }
        if command == "cache-clean":
            return {"freed_bytes": self.cache.free("/")}
        if path is not None and command == "unpin":
            self.db.policy(path, False)
            return {"pinned": False, "local_files_retained": True}
        if path is not None and command == "free-space":
            return {"freed_bytes": self.cache.free(path)}
        raise SynoError("Unsupported local operation.")

    async def execute(self, command: str, path: str | None = None, after: int = 0) -> dict:
        if command == "refresh":
            if self.mounted:
                raise SynoError("Unmount before refreshing the index.", errno.EBUSY)
            if self.cache.backend is None:
                raise SynoError("Refresh needs an online connection.")
            await self.db.refresh(self.cache.backend)
            return {"indexed": True, **await self.cache.fill("/")}
        if path is not None and command == "pin":
            self.db.policy(path, True)
            return await self.cache.fill(path)
        if path is not None and command == "resolve":
            if self.mounted:
                raise SynoError("Unmount before resolving conflicts.", errno.EBUSY)
            await self.cache.resolve(path)
            return {"resolved": True}
        return self.local(command, path, after)
