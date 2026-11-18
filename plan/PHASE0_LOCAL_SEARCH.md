# Phase 0 local search and backups (Batch P0-6)

Procedural legal information, not legal advice.

## What it does

`code/uclrcde_p0_search.py` adds five offline helpers around the existing locked-source search:

1. `check_p0_search_capability` observes whether the local database can run FTS5 search. It installs nothing and never pretends a keyword fallback is FTS5.
2. `build_p0_local_search` reuses `search_locked_documents`, returns bounded hits (1 to 100) with source hashes and exact stored excerpts, and refuses unknown matters, empty queries, bad limits and tampered or cross-matter documents.
3. `build_p0_sqlite_snapshot` uses the SQLite backup API into an empty destination and emits an open JSON manifest of schema and content digests. A live database file is never copied byte for byte.
4. `check_p0_sqlite_restore` restores into an empty isolated connection, checks integrity and the manifest, and re-runs a real search on the restored copy.
5. `build_p0_search_control_receipt` returns the full result only to `127.0.0.1`. For `server-control` it emits only a public run ID, the operation kind and success or blocked.

## Privacy boundary

Search text, excerpts, matter and document identifiers, names, paths, counts and backup digests stay on the device. The Oracle (O1 to O7) and every original locked text are unchanged. No APCCS code is imported.

## Not checked

The owner's phone SQLite build, phone storage capacity, `VACUUM INTO` as an alternative, corpus-wide search quality, real-device crash recovery and device-network enforcement. Tests use made-up records only.

## Undo

Delete the snapshot and restored copies (they are separate local files or connections). The working database is never touched by a snapshot or restore. Reverting the pull request removes the three new files.
