"""Start the existing legal workspace on the phone's loopback address."""

import argparse
import errno
import os
import stat
import threading
from pathlib import Path

from uclrcde_ui import run_legal_server


REPOSITORY = Path(__file__).resolve().parents[1]
HOST = "127.0.0.1"
FIRST_PORT = 8530
PRACTICE_NOTICE = "Practice mode: use made-up details only."


def prepare_workspace(path: str | Path | None = None) -> Path:
    """Create or reuse a private directory outside this checkout."""
    folder = Path.home() / "uclrcde_data" if path is None else Path(path).expanduser()
    folder = folder.resolve()
    if folder.is_relative_to(REPOSITORY) or REPOSITORY.is_relative_to(folder):
        raise ValueError("Choose a workspace folder outside the repository that does not contain the checkout.")
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    permissions = folder.stat()
    if os.name == "posix" and (permissions.st_uid != os.getuid() or stat.S_IMODE(permissions.st_mode) != 0o700):
        raise ValueError("Choose a workspace folder you own with permissions 700.")
    return folder


class _StartupNotice(threading.Event):
    """Print the address once the server has bound its socket."""

    server_port: int

    def set(self) -> None:
        print(f"Open in Chrome: http://{HOST}:{self.server_port}/", flush=True)
        super().set()


def start(workspace: str | Path | None = None, host: str = HOST) -> None:
    """Serve from port 8530 or the next free port until the server stops."""
    if host != HOST:
        raise ValueError(f"The address must be {HOST}.")
    folder = prepare_workspace(workspace)
    database = folder / "uclrcde.sqlite3"
    if database.is_symlink():
        raise ValueError("The workspace database must be a file inside the workspace folder.")
    config = {"db_path": database, "ui_dir": REPOSITORY / "ui"}
    ready = _StartupNotice()
    print(PRACTICE_NOTICE, flush=True)
    for port in range(FIRST_PORT, 65536):
        try:
            run_legal_server(config, host=host, port=port, ready_event=ready)
        except OSError as error:
            if error.errno != errno.EADDRINUSE or ready.is_set():
                raise
        else:
            return
    raise OSError(errno.EADDRINUSE, f"No free port from {FIRST_PORT} through 65535.")


def main(argv: list[str] | None = None) -> None:
    """Read the launch options and report any startup error on the command line."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--workspace", type=Path, help="private folder outside the checkout (default ~/uclrcde_data)")
    parser.add_argument("--host", default=HOST, help=f"listen address, always {HOST}")
    args = parser.parse_args(argv)
    try:
        start(args.workspace, args.host)
    except (OSError, ValueError) as error:
        parser.exit(1, f"Could not start UCLRCDE: {error}\n")


if __name__ == "__main__":
    main()
