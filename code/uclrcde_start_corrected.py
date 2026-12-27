"""Start the legal workspace with the corrected server (UAF-3 fixes live).

Same workspace rules as uclrcde_start: a private folder outside the checkout,
loopback only, first free port from 8530. The only difference is the server:
uclrcde_ui_corrections.run_corrected_legal_server, so the corrected creator,
guide and review screens are the ones actually served.
"""

import argparse
import errno
from pathlib import Path

from uclrcde_start import HOST, FIRST_PORT, PRACTICE_NOTICE, _StartupNotice, prepare_workspace
from uclrcde_ui_corrections import run_corrected_legal_server

REPOSITORY = Path(__file__).resolve().parents[1]


def start_corrected(workspace: str | Path | None = None, host: str = HOST) -> None:
    """Serve the corrected server from port 8530 or the next free port until it stops."""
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
            run_corrected_legal_server(config, host=host, port=port, ready_event=ready)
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
        start_corrected(args.workspace, args.host)
    except (OSError, ValueError) as error:
        parser.exit(1, f"Could not start UCLRCDE: {error}\n")


if __name__ == "__main__":
    main()


def practice_notice_for(database) -> str:
    """The practice line is lifted only when the database on disk is encrypted."""
    import uclrcde_vault as vault

    if vault.is_encrypted_database(database):
        return "Encrypted case database: the practice-only line is lifted for this workspace."
    return PRACTICE_NOTICE


# ---------------------------------------------------------------- B25 job 6 (apccs #602, step 9)
# Practice mode stays on until a case on this workspace has been encrypted,
# opened with the passphrase, backed up and restored once: the lift above is
# not enough on its own. The proof of the backup-and-restore cycle is a PASS
# entry in the workspace's add-only backup manifest (backups_shared/
# manifest.jsonl, written only after a snapshot passes its restore test).

_B25_PREV_PRACTICE_NOTICE_FOR = practice_notice_for


def practice_notice_for(database) -> str:
    """The practice line, lifted only after the full encrypt-open-backup-restore cycle.

    Inputs: the workspace database path. Outputs: the lifted line when the
    database is encrypted and its workspace manifest holds a PASS snapshot
    entry; otherwise PRACTICE_NOTICE. Errors: none; any unreadable manifest
    keeps practice mode on."""
    lifted = _B25_PREV_PRACTICE_NOTICE_FOR(database)
    if lifted == PRACTICE_NOTICE:
        return lifted
    try:
        import uclrcde_syncthing as syncthing

        entries = syncthing.read_manifest(Path(database).resolve().parent)
    except Exception:
        return PRACTICE_NOTICE
    if any(entry.get("status") == "PASS" for entry in entries):
        return lifted
    return PRACTICE_NOTICE
