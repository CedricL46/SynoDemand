import errno
import importlib.util
import json
import os
import shutil
import sqlite3
import sys
from contextlib import ExitStack
from pathlib import Path

import click
import trio

from . import control
from .cache import Cache
from .config import GIB, Config, config_file, data_dir, load, runtime_dir, save
from .credentials import password
from .database import Database, entry, ownership
from .errors import SynoError, io_error
from .paths import check_mountpoint
from .service import Service
from .webdav import WebDAV


def output(data: dict, *, error: bool = False):
    if click.get_current_context().find_root().obj:
        click.echo(json.dumps(data, ensure_ascii=True, sort_keys=True))
    else:
        for key, value in data.items():
            if value is None or value == "":
                continue
            if key == "issues":
                for item in value:
                    click.echo(f"{item['state']}  {item['path']!r}  {item['error']}")
                if not value:
                    click.echo("No outstanding issues.")
                continue
            text = str(value)
            if not text.isprintable():
                text = ascii(text)
            click.echo(f"{key.replace('_', ' ').capitalize()}  {text}", err=error)


def failure(exc: SynoError):
    output({"error": str(exc), "errno": exc.code}, error=True)
    raise click.exceptions.Exit(1)


class Commands(click.Group):
    def invoke(self, ctx):
        try:
            return super().invoke(ctx)
        except SynoError as exc:
            failure(exc)
        except OSError as exc:
            failure(io_error(exc))
        except sqlite3.Error as exc:
            failure(
                SynoError(
                    f"SQLite failure ({getattr(exc, 'sqlite_errorname', 'error')}). Store preserved.",
                    errno.EIO,
                )
            )
        except ExceptionGroup as exc:
            cause = exc.exceptions[0]
            while isinstance(cause, ExceptionGroup):
                cause = cause.exceptions[0]
            if isinstance(cause, SynoError):
                failure(cause)
            if isinstance(cause, OSError):
                failure(io_error(cause))
            failure(SynoError(f"Background operation failed ({type(cause).__name__}).", errno.EIO))


def json_option(fn):
    def enable(ctx, param, value):
        if value:
            ctx.find_root().obj = True

    return click.option(
        "--json",
        "as_json",
        is_flag=True,
        expose_value=False,
        callback=enable,
        help="Output machine-readable JSON.",
    )(fn)


@click.group(cls=Commands)
@click.version_option(package_name="synodemand")
@json_option
def main():
    """Browse a read-only WebDAV snapshot and keep selected files offline."""
    old = os.umask(0o077)
    click.get_current_context().call_on_close(lambda: os.umask(old))


@main.command()
@json_option
def doctor():
    """Check local prerequisites without network or wallet access."""
    checks = {
        "python": sys.version.split()[0],
        "non_root": os.geteuid() != 0,
        "fuse_device": os.access("/dev/fuse", os.R_OK | os.W_OK),
        "fusermount3": bool(shutil.which("fusermount3")),
        "pyfuse3": importlib.util.find_spec("pyfuse3") is not None,
        "configured": config_file().exists(),
        "wallet_library": importlib.util.find_spec("secretstorage") is not None,
    }
    if checks["configured"]:
        load()
    output(checks)
    if not all(checks[name] for name in ("non_root", "fuse_device", "fusermount3", "pyfuse3")):
        raise click.exceptions.Exit(1)


@main.command()
@click.option("--url", prompt="HTTPS WebDAV URL")
@click.option("--username", prompt="WebDAV username")
@click.option("--root", "folders", multiple=True, metavar="ALIAS=/REMOTE/PATH")
@click.option(
    "--mountpoint", type=click.Path(path_type=Path), default=lambda: Path.home() / "SynoDemand"
)
@click.option("--ca-file", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@click.option("--wallet/--no-wallet", default=False)
@click.option("--budget-gib", type=click.IntRange(1), default=10)
@click.option("--reserve-gib", type=click.IntRange(1), default=2)
@click.option("--replace", is_flag=True, help="Replace existing settings, keeping all data.")
def configure(
    url, username, folders, mountpoint, ca_file, wallet, budget_gib, reserve_gib, replace
):
    """Save settings. Use --root repeatedly for a combined mount."""
    if not folders:
        values = []
        while True:
            values.append(click.prompt("Folder (Alias=/remote/path)"))
            if not click.confirm("Add another folder?", default=False):
                break
        folders = values
    roots = {}
    for folder in folders:
        alias, sep, remote = folder.partition("=")
        if not sep or alias in roots:
            raise SynoError("Use a unique Alias=/remote/path for every folder.")
        roots[alias] = remote
    config = Config(
        url,
        username,
        roots,
        str(mountpoint.expanduser().absolute()),
        str(ca_file.absolute()) if ca_file else "",
        wallet,
        budget_gib * GIB,
        reserve_gib * GIB,
    )
    with ownership():
        if config_file().exists() and not replace:
            raise SynoError("Settings already exist. Review them before using --replace.")
        check_mountpoint(
            Path(config.mountpoint),
            [data_dir(), config_file().parent, runtime_dir(), *([ca_file] if ca_file else [])],
        )
        save(config)
    output({"configuration": str(config_file()), "mountpoint": config.mountpoint})


async def online(config: Config, command: str, path: str | None, secret: str, db: Database) -> dict:
    async with WebDAV(config, secret) as backend:
        if command == "connect":
            await backend.connect()
            if path is not None:
                await backend.probe_revision(entry(db.node(path)))
            return {
                "connected": True,
                "folders": len(config.roots),
                "revision_tested": path is not None,
            }
        cache = Cache(db, backend)
        if command == "mount":
            await control.mount(cache)
            return {"unmounted": True}
        return await Service(cache).execute(command, path)


def execute(
    command: str,
    path: str | None = None,
    *,
    offline: bool = False,
    replace_password: bool = False,
    after: int = 0,
):
    config = load()
    if path is not None:
        path = config.virtual(path)
    with ExitStack() as stack:
        try:
            stack.enter_context(ownership())
        except SynoError as exc:
            if exc.code != errno.EBUSY or command not in control.COMMANDS:
                raise
            if offline and command == "pin":
                raise SynoError(
                    "The active mount controls network access. Use pin without --offline or unmount first."
                ) from None
            result = trio.run(control.request, config, command, path, after)
            if command == "unmount":
                control.wait_unmounted(config)
                result = {"unmounted": True}
        else:
            if command == "unmount":
                raise SynoError("No active SynoDemand owner.", errno.ENODEV)
            db = stack.enter_context(Database(config))
            if command == "mount":
                if not db.info["refreshed"]:
                    raise SynoError("Run synodemand refresh first.")
                if not os.access("/dev/fuse", os.R_OK | os.W_OK):
                    raise SynoError("No usable /dev/fuse. Run synodemand doctor.", errno.ENODEV)
            if command in ("connect", "refresh", "pin", "resolve", "mount") and not offline:
                result = trio.run(
                    online, config, command, path, password(config, replace=replace_password), db
                )
            else:
                cache = Cache(db, None)
                if command == "mount":
                    trio.run(control.mount, cache)
                    result = {"unmounted": True}
                elif command == "issues":
                    result = cache.issues(path or "/", after)
                elif command in ("status", "cache-status"):
                    result = {
                        **cache.status(path),
                        "mounted": False,
                        "mountpoint": config.mountpoint,
                    }
                elif command == "free-space" or command == "cache-clean":
                    result = {"freed_bytes": cache.free(path or "/")}
                elif command == "unpin" and path is not None:
                    db.policy(path, False)
                    result = {"pinned": False, "local_files_retained": True}
                else:
                    result = trio.run(Service(cache).execute, command, path)
    output(result)
    if command in ("pin", "refresh") and (result.get("failed") or result.get("conflicts")):
        raise click.exceptions.Exit(3)


@main.command()
@click.option(
    "--probe-file",
    metavar="PATH",
    help="Verify GET preconditions on an indexed file of at most 1 MiB.",
)
@click.option(
    "--replace-password", is_flag=True, help="Replace this connection's saved wallet password."
)
@json_option
def connect(probe_file, replace_password):
    """Verify access to selected folders using metadata only by default."""
    execute("connect", probe_file, replace_password=replace_password)


@main.command()
@json_option
def refresh():
    """While unmounted, publish a complete snapshot and fill inherited pins."""
    execute("refresh")


@main.command()
@click.option("--offline", is_flag=True, help="Never contact the server or open the wallet.")
def mount(offline):
    """Mount the last index in the foreground."""
    execute("mount", offline=offline)


@main.command()
@json_option
def unmount():
    """Ask the owning process to stop the mount."""
    execute("unmount")


@main.command()
@click.argument("path", required=False)
@click.option("--issues", is_flag=True, help="List conflicts, failures and incomplete pins.")
@click.option(
    "--after",
    type=click.IntRange(0, 2**63 - 1),
    default=0,
    help="Continue from next_after in the same index.",
)
@json_option
def status(path, issues, after):
    """Show local availability and last refresh information."""
    if after and not issues:
        raise click.UsageError("--after requires --issues.")
    execute("issues" if issues else "status", path, after=after)


@main.command()
@click.argument("path")
@click.option(
    "--offline", is_flag=True, help="Record pin intent without a connection while unmounted."
)
@json_option
def pin(path, offline):
    """Keep a file or tree offline, with persistent inheritance."""
    execute("pin", path, offline=offline)


@main.command()
@click.argument("path")
@json_option
def unpin(path):
    """Allow eviction without deleting local data."""
    execute("unpin", path)


@main.command()
@click.argument("path")
@json_option
def free_space(path):
    """Release unprotected local copies under PATH."""
    execute("free-space", path)


@main.command()
@click.argument("path")
@click.option(
    "--accept-remote",
    is_flag=True,
    required=True,
    help="Accept the indexed change or deletion and release the old revision.",
)
@json_option
def resolve(path, accept_remote):
    """Accept an indexed conflict while unmounted."""
    execute("resolve", path)


@main.group(name="cache")
def cache_commands():
    """Inspect and release local storage."""


@cache_commands.command(name="status")
@json_option
def cache_status():
    """Show content usage and pin counts."""
    execute("cache-status")


@cache_commands.command(name="clean")
@json_option
def cache_clean():
    """Release all eligible local copies."""
    execute("cache-clean")


@main.command(hidden=True)
@click.argument("action", type=click.Choice(["pin", "unpin", "free-space", "status"]))
@click.argument("path")
def dolphin(action, path):
    from .desktop import perform

    result = perform(action, path)
    if action == "pin" and (result["failed"] or result["conflicts"]):
        raise click.exceptions.Exit(3)
