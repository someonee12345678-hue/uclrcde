# Backup to a second device (B22, apccs #594)

One phone is one point of failure. `phone/syncthing_backup.sh` copies your
encrypted backups to a second device you own, with Syncthing — free, open
source, device to device, **no cloud in between**. DM-2's rule stands: case
files stay on your devices; nothing goes to a cloud place.

## What actually gets copied

- **Encrypted snapshots only.** Each snapshot is made with SQLite's online
  backup API through SQLCipher, so the copy is encrypted and never a
  half-written live file. The live database and its `-wal`/`-shm` files
  are never shared.
- **A backup counts only after its restore test passes.** Right after each
  snapshot, the engine opens it in a scratch place, runs
  `PRAGMA integrity_check`, and compares row counts, locked-original
  fingerprints and the hash-chain head against the manifest. Only then
  does the snapshot move into the shared folder Syncthing sends from.
- **Fail closed.** A failed restore test marks the snapshot bad, it is
  never sent, the app shows the failure in plain words, and the last good
  snapshot stays the current backup.
- The shared folder's manifest (`manifest.jsonl`, add-only) records each
  snapshot's SHA-256, size, per-table row counts, fingerprints and chain
  head. The key never goes in the folder — files stay SQLCipher-encrypted
  on both devices; Syncthing's own TLS covers the trip.
- DM-2's existing checks stay in charge of the copies: three checked
  copies, the yearly match check, the monthly reminder and the "if
  everything breaks" page (`uclrcde_backup`). The app's backup status
  shows a warning when a restore test has failed or no good backup exists
  in 7 days.

## Settings (set in the config, checked at every start)

- Folder type **Send Only** on the phone, **Receive Only** on the other
  device, with file versioning on the receiving side.
- Global discovery **off**, relays **off**, NAT traversal **off**, usage
  reporting **off**. The two devices find each other by local discovery on
  the same Wi-Fi, or by a fixed address you enter (a Tailscale address
  from part 5 works).
- GUI bound to **127.0.0.1** only, with a password you set on the phone on
  first run. The script never holds the password or the SQLCipher
  passphrase (it prompts without echo, or reads `UCLRCDE_PASSPHRASE`).
- Syncthing runs **on demand** — `syncthing_backup.sh start` makes a
  snapshot, syncs once, and stops. Best run while charging and on Wi-Fi.
  There is no always-on server.

## Your steps to pair the second device

1. On the phone (Termux): `pkg install syncthing` (or
   `syncthing_backup.sh install`), then `syncthing_backup.sh start` once.
   It prints the phone's Syncthing **device ID**.
2. On the second device: install Syncthing from its official download
   page (syncthing.net — Downloads) and start it.
3. In the second device's Syncthing GUI, choose **Add Remote Device** and
   paste the phone's device ID. On the phone's GUI (127.0.0.1:8384 on the
   phone itself), accept the new device.
4. The phone shares one folder, "UCLRCDE encrypted backups". Accept it on
   the second device, set that folder to **Receive Only**, and turn on
   file versioning (for example "Trash Can" or "Staggered") so a bad copy
   can never overwrite a good one.
5. Pairing is yours alone: this script never signs you in, never pairs a
   device, and never sees either password.

## Not checked

- No second device was paired in this run, and no live sync was performed.
  The pairing and the first real sync are the Owner's steps after merge.
- Where no SQLCipher binding exists, snapshot creation reports the exact
  install line instead of faking a snapshot (see part 2).
