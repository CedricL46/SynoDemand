import errno


class SynoError(Exception):
    def __init__(self, message: str, code: int = errno.EINVAL):
        super().__init__(message)
        self.code = code


class RevisionError(SynoError):
    def __init__(self, message: str = "Remote revision changed. Unmount and refresh."):
        super().__init__(message, errno.ESTALE)


class Offline(SynoError):
    def __init__(self):
        super().__init__("Offline and no complete local copy is available.", errno.ENETUNREACH)


def io_error(error: OSError) -> SynoError:
    return SynoError(
        f"Local I/O failure ({errno.errorcode.get(error.errno or 0, 'EIO')}).",
        error.errno or errno.EIO,
    )
