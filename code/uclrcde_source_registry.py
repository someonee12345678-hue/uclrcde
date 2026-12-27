"""Versioned legal-source metadata and an offline request gate."""

from __future__ import annotations

import json
import re
import threading
from contextlib import closing
from datetime import date, datetime, timezone
from pathlib import Path
from urllib.parse import urlsplit

from uclrcde_core import open_uclrcde_db
from uclrcde_sources import _allowed_base_url, _base_result, _parse_date, _required_text


_SOURCE_ID = re.compile(r"[a-z0-9-]+")
_ACCESS_TYPES = ("api", "data_feed", "link_out", "fetch")
_USES = ("look_up", "store_copy", "show_public")
_RATE_LOCK = threading.Lock()
# Each value is the UTC day, number of slots reserved that day, and last slot time.
_RATE_STATE: dict[str, tuple[date, int, float]] = {}

_SCHEMA = """
CREATE TABLE IF NOT EXISTS source_registry (
    source_id TEXT NOT NULL,
    version INTEGER NOT NULL,
    entry_json TEXT NOT NULL,
    written_by TEXT NOT NULL,
    PRIMARY KEY (source_id, version)
);
CREATE TABLE IF NOT EXISTS source_request_log (
    time TEXT NOT NULL,
    source_id TEXT NOT NULL,
    purpose TEXT NOT NULL,
    result TEXT NOT NULL,
    reason TEXT NOT NULL
);
"""


def _open_registry(db_path):
    conn = open_uclrcde_db(db_path)
    try:
        conn.executescript(_SCHEMA)
    except Exception:
        conn.close()
        raise
    return conn


def _valid_source_id(value):
    return isinstance(value, str) and _SOURCE_ID.fullmatch(value) is not None


def _https_url(value, field):
    url = _required_text(value, field)
    try:
        parts = urlsplit(url)
        port = parts.port
    except ValueError as exc:
        raise ValueError(f"{field} must be a valid HTTPS URL") from exc
    if (
        parts.scheme != "https" or not parts.hostname or parts.username is not None or port == 0
        or any(char.isspace() or ord(char) < 32 or char == "\\" for char in url)
    ):
        raise ValueError(f"{field} must be an HTTPS URL without credentials")
    if field == "base_url":
        normalized, error = _allowed_base_url(url)
        if error or "?" in url or "#" in url:
            raise ValueError("base_url must be HTTPS without credentials, a query or a fragment")
        return normalized
    return url


def _checked_entry(entry):
    if not isinstance(entry, dict):
        raise ValueError("entry must be an object")
    source_id = entry.get("source_id")
    if not _valid_source_id(source_id):
        raise ValueError("source_id must use lowercase letters, digits or hyphens")
    checked = {"source_id": source_id}
    for field in ("name", "owner", "cost_text", "checked_by"):
        checked[field] = _required_text(entry.get(field), field)
    access = entry.get("access")
    if access not in _ACCESS_TYPES:
        raise ValueError("access must be api, data_feed, link_out or fetch")
    checked["access"] = access
    for field in ("needs_key", "bulk_allowed", "verified", "requires_approval"):
        value = entry.get(field, True if field == "requires_approval" else None)
        if not isinstance(value, bool):
            raise ValueError(f"{field} must be true or false")
        checked[field] = value

    checked["base_url"] = _https_url(entry.get("base_url"), "base_url")
    signup = entry.get("key_signup_url")
    checked["key_signup_url"] = None
    if checked["needs_key"] or signup not in (None, ""):
        checked["key_signup_url"] = _https_url(signup, "key_signup_url")
    for field in ("limit_per_day", "limit_per_second"):
        if field not in entry:
            raise ValueError(f"{field} is required (use null if there is no known limit)")
        value = entry[field]
        if value is not None and (type(value) is not int or value < 0):
            raise ValueError(f"{field} must be a non-negative whole number or null")
        checked[field] = value

    uses = entry.get("allowed_uses")
    if not isinstance(uses, (list, tuple)) or any(use not in _USES for use in uses):
        raise ValueError("allowed_uses must be a list of look_up, store_copy or show_public")
    checked["allowed_uses"] = [use for use in _USES if use in uses]
    for field in ("required_notice", "notes"):
        value = entry.get(field, "" if field == "notes" else None)
        if not isinstance(value, str):
            raise ValueError(f"{field} must be text")
        checked[field] = value
    checked["terms_url"] = _https_url(entry.get("terms_url"), "terms_url")
    checked["terms_read_on"] = _parse_date(entry.get("terms_read_on"), "terms_read_on").isoformat()
    return checked


def _latest_entry(conn, source_id):
    return conn.execute(
        "SELECT version, entry_json FROM source_registry WHERE source_id = ? ORDER BY version DESC LIMIT 1",
        (source_id,),
    ).fetchone()


def _register_source_version(conn, entry, written_by):
    """Apply the SR-1-01 version write inside the caller's transaction."""
    source_id = entry["source_id"]
    encoded = json.dumps(entry, ensure_ascii=False, sort_keys=True)
    previous = _latest_entry(conn, source_id)
    if previous and previous[1] == encoded:
        return previous[0]
    version = previous[0] + 1 if previous else 1
    conn.execute(
        "INSERT INTO source_registry (source_id, version, entry_json, written_by) VALUES (?, ?, ?, ?)",
        (source_id, version, encoded, written_by),
    )
    return version


def register_source(db_path, entry, written_by):
    """Validate an entry and return its current version after recording any change."""
    checked = _checked_entry(entry)
    writer = _required_text(written_by, "written_by")
    with closing(_open_registry(db_path)) as conn, conn:
        conn.execute("BEGIN IMMEDIATE")
        return _register_source_version(conn, checked, writer)


def _status(entry, today):
    if entry is None:
        return _base_result("UNKNOWN_SOURCE", "This source is missing from the registry.")
    if entry["access"] == "link_out":
        return _base_result("LINK_OUT_ONLY", "Open this source on its own website.")
    if not entry["verified"]:
        return _base_result("NOT_VERIFIED", "The source's terms still need to be verified.")
    read_on = _parse_date(entry["terms_read_on"], "terms_read_on")
    if (today - read_on).days > 180:
        return _base_result("TERMS_STALE", "The source's terms were last read more than 180 days ago.")
    if entry["needs_key"]:
        return _base_result("NEEDS_KEY", "This source requires a key stored on your device.")
    return _base_result("READY", "This source can be used for its listed purposes.")


def source_status(db_path, source_id, today):
    """Return the latest source status and reason as of the ISO date supplied."""
    if not _valid_source_id(source_id):
        raise ValueError("source_id must use lowercase letters, digits or hyphens")
    as_of = _parse_date(today, "today")
    with closing(_open_registry(db_path)) as conn:
        row = _latest_entry(conn, source_id)
    return _status(json.loads(row[1]) if row else None, as_of)


def _request_policy(entry, purpose, approved_by_person, bulk, today):
    try:
        as_of = _parse_date(today, "today")
    except ValueError as exc:
        return _base_result("REFUSED", str(exc))
    if not isinstance(approved_by_person, bool):
        return _base_result("REFUSED", "approved_by_person must be true or false.")
    if not isinstance(bulk, bool):
        return _base_result("REFUSED", "bulk must be true or false.")
    status = _status(entry, as_of)
    if status["status"] != "READY":
        return status
    if purpose not in entry["allowed_uses"]:
        return _base_result("PURPOSE_NOT_ALLOWED", "This source does not allow that use.")
    if entry["requires_approval"] and not approved_by_person:
        return _base_result("NEEDS_APPROVAL", "A person must approve this request.")
    if bulk and not entry["bulk_allowed"]:
        return _base_result("BULK_NOT_ALLOWED", "This source does not allow bulk requests.")
    return None


def _reserve_source_slot(entry, now, clock, sleep):
    day = datetime.fromtimestamp(now, timezone.utc).date()
    source_id = entry["source_id"]
    previous_day, count, previous_time = _RATE_STATE.get(source_id, (None, 0, None))
    if previous_day != day:
        count = 0
    daily_limit = entry["limit_per_day"]
    if daily_limit is not None and count >= daily_limit:
        return _base_result("DAILY_CAP_REACHED", "This source's daily request limit has been reached."), None
    per_second = entry["limit_per_second"]
    if per_second == 0:
        return _base_result("RATE_LIMIT_REACHED", "This source's request limit allows zero requests."), None
    if per_second is not None and previous_time is not None:
        next_time = previous_time + 1 / per_second
        if next_time > now:
            sleep(next_time - now)
            now = max(float(clock()), next_time)
            reserved_day = datetime.fromtimestamp(now, timezone.utc).date()
            if reserved_day != day:
                day, count = reserved_day, 0
    return None, (day, count + 1, now)


def gate_source_request(db_path, source_id, purpose, approved_by_person, today, clock, sleep, *, bulk=False):
    """Record a decision for one proposed request using an epoch clock and sleep in seconds."""
    checked_id = source_id if _valid_source_id(source_id) else None
    logged_purpose = purpose if isinstance(purpose, str) and purpose in _USES else "[invalid purpose]"
    with _RATE_LOCK, closing(_open_registry(db_path)) as conn:
        slot = None
        with conn:
            conn.execute("BEGIN IMMEDIATE")
            try:
                now = float(clock())
                timestamp = datetime.fromtimestamp(now, timezone.utc)
            except (TypeError, ValueError, OverflowError, OSError):
                result = _base_result("REFUSED", "clock must give a valid timestamp.")
                timestamp = datetime.now(timezone.utc)
            else:
                result, slot = _gate_decision(conn, checked_id, logged_purpose, approved_by_person, bulk,
                                              today, now, clock, sleep)
            conn.execute(
                "INSERT INTO source_request_log (time, source_id, purpose, result, reason) VALUES (?, ?, ?, ?, ?)",
                (timestamp.isoformat(), checked_id or "[invalid source_id]", logged_purpose,
                 result["status"], result["reason"]),
            )
        if slot is not None:
            _RATE_STATE[checked_id] = slot
    return result


def _gate_decision(conn, source_id, purpose, approved_by_person, bulk, today, now, clock, sleep):
    if source_id is None:
        return _base_result("REFUSED", "source_id must use lowercase letters, digits or hyphens."), None
    row = _latest_entry(conn, source_id)
    entry = json.loads(row[1]) if row else None
    blocked = _request_policy(entry, purpose, approved_by_person, bulk, today)
    if blocked:
        return blocked, None
    if not callable(sleep):
        return _base_result("REFUSED", "sleep must be callable."), None
    try:
        blocked, slot = _reserve_source_slot(entry, now, clock, sleep)
    except (TypeError, ValueError, OverflowError, OSError):
        return _base_result("REFUSED", "The source's request slot could not be reserved."), None
    if blocked:
        return blocked, None
    request = {"source_id": source_id, "base_url": entry["base_url"], "purpose": purpose, "bulk": bulk}
    return _base_result("ALLOWED", "This request is allowed.", would_send=request), slot


def load_seed_sources(db_path, seed_path, written_by):
    """Validate a JSON list of sources, register them, and return their versions by source ID."""
    writer = _required_text(written_by, "written_by")
    try:
        entries = json.loads(Path(seed_path).read_text(encoding="utf-8"))
    except (OSError, TypeError, ValueError) as exc:
        raise ValueError("seed_path must point to a readable JSON seed file") from exc
    if not isinstance(entries, list):
        raise ValueError("The seed must contain a JSON list of source entries")
    checked = [_checked_entry(entry) for entry in entries]
    with closing(_open_registry(db_path)) as conn, conn:
        conn.execute("BEGIN IMMEDIATE")
        return {entry["source_id"]: _register_source_version(conn, entry, writer) for entry in checked}


def export_source_registry(db_path):
    """Return a plain-text audit of the latest version of every source."""
    today = datetime.now(timezone.utc).date()
    with closing(_open_registry(db_path)) as conn:
        rows = conn.execute(
            "SELECT current.entry_json FROM source_registry AS current JOIN "
            "(SELECT source_id, MAX(version) AS version FROM source_registry GROUP BY source_id) AS latest "
            "USING (source_id, version) ORDER BY current.source_id"
        ).fetchall()
    blocks = []
    for (encoded,) in rows:
        entry = json.loads(encoded)
        status = _status(entry, today)
        limits = {field: "not recorded" if entry[field] is None else entry[field]
                  for field in ("limit_per_day", "limit_per_second")}
        lines = [
            f"{entry['name']} ({entry['source_id']})",
            f"Status: {status['status']} — {status['reason']}",
            f"Access: {entry['access']}",
            f"Key needed: {'yes' if entry['needs_key'] else 'no'}",
            f"Cost: {entry['cost_text']}",
            f"Limits: {limits['limit_per_day']} per day, {limits['limit_per_second']} per second",
            f"Allowed uses: {', '.join(entry['allowed_uses']) or 'none'}",
            f"Required notice: {entry['required_notice'] or 'none'}",
            f"Terms: {entry['terms_url']}",
            f"Terms read on: {entry['terms_read_on']}",
            f"Verified: {'yes' if entry['verified'] else 'no'}",
        ]
        if entry["notes"]:
            lines.append(f"Notes: {entry['notes']}")
        blocks.append("\n".join(lines))
    return "\n\n".join(blocks)


# Batch SR-2. To be set when the encryption decision is made.
KEY_ENCRYPTION_ADAPTER = None

import http.client
import os
import sqlite3
import stat
from contextlib import contextmanager
from functools import wraps
from secrets import token_hex
from urllib.parse import unquote


_REPOSITORY = Path(__file__).resolve().parents[1]
_VAULTS = set()
_VAULTS_LOCK = threading.Lock()
_KEY_LIMIT = 512
_CHECK_RESULTS = {"KEY_OK", "KEY_REJECTED", "LIMIT_REACHED", "UNREACHABLE"}


def _vault_path(vault_dir):
    try:
        if not os.fspath(vault_dir):
            raise ValueError
        absolute = Path(os.path.abspath(vault_dir))
        resolved = absolute.resolve()
    except (TypeError, ValueError, OSError, RuntimeError):
        raise ValueError("vault_dir must name a folder on this device.") from None
    if absolute.is_relative_to(_REPOSITORY) or resolved.is_relative_to(_REPOSITORY):
        raise ValueError("vault_dir must be outside the repository.")
    with _VAULTS_LOCK:
        _VAULTS.add(resolved)
    return resolved


@contextmanager
def _keys_directory(vault, *, create=False):
    """Open the private keys directory using a descriptor that cannot follow links."""
    if not hasattr(os, "O_NOFOLLOW") or not hasattr(os, "geteuid"):
        raise ValueError("The device must support private files and folders.")
    flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
    try:
        if create:
            vault.mkdir(mode=0o700, parents=True, exist_ok=True)
        parent = os.open(vault, flags)
        try:
            if create:
                try:
                    os.mkdir("keys", mode=0o700, dir_fd=parent)
                except FileExistsError:
                    pass
            directory = os.open("keys", flags, dir_fd=parent)
        finally:
            os.close(parent)
    except FileNotFoundError:
        if create:
            raise ValueError("The private keys folder could not be created.") from None
        directory = None
    except OSError:
        raise ValueError("The private keys folder could not be opened.") from None
    try:
        if directory is not None:
            info = os.fstat(directory)
            if info.st_uid != os.geteuid() or stat.S_IMODE(info.st_mode) != 0o700:
                raise ValueError("The keys folder must belong to you and have permissions 0700.")
        yield directory
    finally:
        if directory is not None:
            os.close(directory)


def _local_file_info(directory, filename):
    try:
        info = os.stat(filename, dir_fd=directory, follow_symlinks=False)
    except FileNotFoundError:
        return None
    except OSError:
        raise ValueError("The private file could not be opened.") from None
    _require_private_file(info)
    return info


def _require_private_file(info):
    if (
        not stat.S_ISREG(info.st_mode) or stat.S_IMODE(info.st_mode) != 0o600
        or info.st_uid != os.geteuid() or info.st_nlink != 1
    ):
        raise ValueError("The private file must belong to you and have permissions 0600.")


def _read_private_file(directory, filename, max_bytes):
    if directory is None:
        return None, None
    try:
        descriptor = os.open(filename, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=directory)
    except FileNotFoundError:
        return None, None
    except OSError:
        raise ValueError("The private file could not be opened.") from None
    try:
        with os.fdopen(descriptor, "rb") as handle:
            info = os.fstat(handle.fileno())
            _require_private_file(info)
            data = handle.read(max_bytes + 1)
        if len(data) > max_bytes:
            raise ValueError("The private file is too large.")
        return data.decode("utf-8"), [info.st_ino, info.st_mtime_ns]
    except (OSError, UnicodeError):
        raise ValueError("The private file could not be read.") from None


def _write_private_file(directory, filename, text):
    _local_file_info(directory, filename)
    pending = f".pending-{token_hex(16)}"
    try:
        descriptor = os.open(pending, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600, dir_fd=directory)
    except OSError:
        raise ValueError("The private file could not be created.") from None
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
            os.fchmod(handle.fileno(), 0o600)
            handle.write(text)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(pending, filename, src_dir_fd=directory, dst_dir_fd=directory)
    except (OSError, UnicodeError):
        os.unlink(pending, dir_fd=directory)
        raise ValueError("The private file could not be saved.") from None


def _key_filename(source_id):
    if not _valid_source_id(source_id):
        raise ValueError("source_id must use lowercase letters, digits or hyphens.")
    return source_id + ".key"


def _validated_key(value):
    if (
        not isinstance(value, str) or not 1 <= len(value) <= _KEY_LIMIT
        or any(char.isspace() or not char.isprintable() for char in value)
    ):
        raise ValueError("key_text must be 1 to 512 printable characters without spaces or line breaks.")
    return value


def _read_source_key(directory, filename):
    text, identity = _read_private_file(directory, filename, 4 * _KEY_LIMIT)
    if text is None:
        return None, None
    return _validated_key(text), identity


def _vault_secrets(vault):
    with _keys_directory(vault) as directory:
        if directory is None:
            return set()
        secrets = set()
        for filename in os.listdir(directory):
            if not filename.endswith(".key") or not _valid_source_id(filename[:-4]):
                continue
            try:
                value, _ = _read_source_key(directory, filename)
            except ValueError:
                continue
            if value is not None:
                secrets.add(value)
        return secrets


def _masked_key(value):
    return "****" + (value[-4:] if len(value) > 4 else "")


def _redactor(secrets):
    if not secrets:
        return str
    pattern = re.compile("|".join(re.escape(secret) for secret in sorted(secrets, key=lambda item: (-len(item), item))))

    def mask(text):
        def replacement(match):
            masked = _masked_key(match[0])
            return "****" if pattern.search(masked) else masked

        redacted = pattern.sub(replacement, text)
        while pattern.search(redacted):
            redacted = pattern.sub("", redacted)
        return redacted

    return mask


def _registry_redactor(extra=()):
    with _VAULTS_LOCK:
        vaults = tuple(_VAULTS)
    values = set(extra)
    for vault in vaults:
        try:
            values.update(_vault_secrets(vault))
        except (ValueError, OSError):
            continue
    return _redactor(values)


def _mask_errors(function):
    @wraps(function)
    def safe(*args, **kwargs):
        try:
            return function(*args, **kwargs)
        except (TypeError, ValueError, OSError, RuntimeError, sqlite3.Error) as exc:
            error_type = ValueError if isinstance(exc, UnicodeError) else type(exc)
            raise error_type(_registry_redactor()(str(exc))) from None

    return safe


def _mask_result(value, mask):
    if isinstance(value, str):
        return mask(value)
    if isinstance(value, dict):
        return {field: _mask_result(item, mask) for field, item in value.items()}
    if isinstance(value, list):
        return [_mask_result(item, mask) for item in value]
    return value


@_mask_errors
def mask_secrets(text, vault_dir):
    """Mask stored key strings in text using the keys in the specified vault."""
    if not isinstance(text, str):
        raise ValueError("text must be a string.")
    return _redactor(_vault_secrets(_vault_path(vault_dir)))(text)


def _device_result(mask, status, **fields):
    # This batch writes plain text with private filesystem permissions.
    return _mask_result({"status": status, "encrypted": False, **fields}, mask)


@_mask_errors
def store_source_key(vault_dir, source_id, key_text):
    """Store a key on the device and return its masked form and storage status."""
    vault = _vault_path(vault_dir)
    filename = _key_filename(source_id)
    key = _validated_key(key_text)
    with _keys_directory(vault, create=True) as directory:
        _write_private_file(directory, filename, key)
    return _device_result(_registry_redactor((key,)), "KEY_STORED", masked_key=_masked_key(key))


def _registry_entries(db_path):
    with closing(_open_registry(db_path)) as conn:
        rows = conn.execute(
            "SELECT entry_json FROM source_registry AS current WHERE version = "
            "(SELECT MAX(version) FROM source_registry WHERE source_id = current.source_id) ORDER BY source_id"
        ).fetchall()
    return [json.loads(row[0]) for row in rows]


@_mask_errors
def key_setup_steps(db_path, vault_dir):
    """List sign-up and storage instructions for registered sources that need a key."""
    vault = _vault_path(vault_dir)
    entries = _registry_entries(db_path)
    sources = []
    with _keys_directory(vault) as directory:
        for entry in entries:
            if entry["needs_key"]:
                filename = _key_filename(entry["source_id"])
                key, _ = _read_source_key(directory, filename)
                sources.append({
                    "source_id": entry["source_id"],
                    "name": entry["name"],
                    "why": entry["notes"] or "The engine uses this key to access this legal source.",
                    "cost_text": entry["cost_text"],
                    "key_signup_url": entry["key_signup_url"],
                    "what_to_paste": "Paste the access key the source gives you, on this device.",
                    "where_kept": str(vault / "keys" / filename),
                    "key_stored": key is not None,
                })
    return _device_result(_registry_redactor(), "OK", sources=sources)


# Keep the SR-1 operations as the implementation of registration and reporting.
# These entry points add redaction after a vault has been opened in this process.
_sr1_checked_entry = _checked_entry
_sr1_register_source = register_source
_sr1_load_seed_sources = load_seed_sources
_sr1_source_status = source_status


def _without_stored_key(value):
    if value != _mask_result(value, _registry_redactor()):
        raise ValueError("Registry data must be free of stored keys.")
    return value


def _checked_entry(entry):
    return _without_stored_key(_sr1_checked_entry(entry))


def _masked_registry_call(function):
    @_mask_errors
    @wraps(function)
    def masked(*args, vault_dir=None, **kwargs):
        if vault_dir is not None:
            _vault_path(vault_dir)
        mask = _registry_redactor()
        return _mask_result(function(*args, **kwargs), mask)

    return masked


@_masked_registry_call
def register_source(db_path, entry, written_by):
    """Register source metadata with the SR-1 validator and append-only storage."""
    return _sr1_register_source(db_path, entry, _without_stored_key(written_by))


@_masked_registry_call
def load_seed_sources(db_path, seed_path, written_by):
    """Load source metadata through the SR-1 atomic import."""
    return _sr1_load_seed_sources(db_path, seed_path, _without_stored_key(written_by))


source_status = _masked_registry_call(source_status)
export_source_registry = _masked_registry_call(export_source_registry)


@_mask_errors
def device_source_status(db_path, vault_dir, source_id, today):
    """Return source status using the saved key in the selected device vault."""
    vault = _vault_path(vault_dir)
    status = _sr1_source_status(db_path, source_id, today)
    if status["status"] == "NEEDS_KEY":
        with _keys_directory(vault) as directory:
            key, _ = _read_source_key(directory, _key_filename(source_id))
        if key is not None:
            status = _base_result("READY", "This source can be used with the key stored on this device.")
    return _device_result(_registry_redactor(), **status)


def _device_gate_decision(conn, source_id, purpose, approved, today, clock, sleep, bulk, has_key, now):
    if not has_key:
        return _gate_decision(conn, source_id, purpose, approved, bulk, today, now, clock, sleep)
    if source_id is None:
        return _base_result("REFUSED", "source_id must use lowercase letters, digits or hyphens."), None
    row = _latest_entry(conn, source_id)
    entry = json.loads(row[1]) if row else None
    if entry is not None:
        entry["needs_key"] = False
    blocked = _request_policy(entry, purpose, approved, bulk, today)
    if blocked:
        return blocked, None
    if not callable(sleep):
        return _base_result("REFUSED", "sleep must be callable."), None
    try:
        blocked, slot = _reserve_source_slot(entry, now, clock, sleep)
    except (TypeError, ValueError, OverflowError, OSError):
        return _base_result("REFUSED", "The source's request slot could not be reserved."), None
    if blocked:
        return blocked, None
    request = {"source_id": source_id, "base_url": entry["base_url"], "purpose": purpose, "bulk": bulk}
    return _base_result("ALLOWED", "This request is allowed.", would_send=request), slot


def _gate_with_key(db_path, source_id, purpose, approved, today, clock, sleep, bulk, has_key, mask):
    checked_id = source_id if _valid_source_id(source_id) else None
    logged_purpose = purpose if isinstance(purpose, str) and purpose in _USES else "[invalid purpose]"
    with _RATE_LOCK, closing(_open_registry(db_path)) as conn:
        slot = None
        with conn:
            conn.execute("BEGIN IMMEDIATE")
            try:
                now = float(clock())
                timestamp = datetime.fromtimestamp(now, timezone.utc)
            except (TypeError, ValueError, OverflowError, OSError):
                result = _base_result("REFUSED", "clock must give a valid timestamp.")
                timestamp = datetime.now(timezone.utc)
            else:
                result, slot = _device_gate_decision(conn, checked_id, logged_purpose, approved, today,
                                                     clock, sleep, bulk, has_key, now)
            audit = (timestamp.isoformat(), checked_id or "[invalid source_id]", logged_purpose,
                     result["status"], result["reason"])
            conn.execute(
                "INSERT INTO source_request_log (time, source_id, purpose, result, reason) VALUES (?, ?, ?, ?, ?)",
                tuple(mask(value) for value in audit),
            )
        if slot is not None:
            _RATE_STATE[checked_id] = slot
    return result


@_mask_errors
def gate_source_request(db_path, source_id, purpose, approved_by_person, today, clock, sleep, *,
                        bulk=False, vault_dir=None):
    """Apply the SR-1 gate and redact its return value and audit row at the source."""
    if vault_dir is not None:
        _vault_path(vault_dir)
    mask = _registry_redactor()
    result = _gate_with_key(db_path, source_id, purpose, approved_by_person, today, clock, sleep,
                            bulk, False, mask)
    return _mask_result(result, mask)


@_mask_errors
def device_gate_source_request(db_path, vault_dir, source_id, purpose, approved_by_person, today,
                               clock, sleep, *, bulk=False):
    """Apply the SR-1 gate with key availability for this device."""
    vault = _vault_path(vault_dir)
    with _keys_directory(vault) as directory:
        key, _ = _read_source_key(directory, _key_filename(source_id)) if _valid_source_id(source_id) else (None, None)
    mask = _registry_redactor(() if key is None else (key,))
    result = _gate_with_key(db_path, source_id, purpose, approved_by_person, today, clock, sleep,
                            bulk, key is not None, mask)
    return _device_result(mask, **result)


def _probe_endpoint(test_url, base_url, key):
    url = _required_text(test_url, "test_url")
    parts = urlsplit(url)
    local = parts.scheme == "http" and parts.hostname == "127.0.0.1"
    _https_url("https" + url[4:] if local else url, "test_url")
    if "#" in url or key in unquote(url):
        raise ValueError("test_url must be free of fragments and stored keys.")
    base = urlsplit(base_url)
    port = parts.port or (80 if local else 443)
    if (parts.hostname, port) != (base.hostname, base.port or 443):
        raise ValueError("test_url must match the registered source host and port.")
    target = parts.path or "/"
    if parts.query:
        target += "?" + parts.query
    return parts.hostname, port, target, local


def _probe_key(test_url, base_url, key):
    try:
        host, port, target, local = _probe_endpoint(test_url, base_url, key)
    except (TypeError, ValueError):
        return "UNREACHABLE", "The test URL must be safe and match the registered source."
    connection_type = http.client.HTTPConnection if local else http.client.HTTPSConnection
    try:
        with closing(connection_type(host, port, timeout=5)) as connection:
            connection.set_debuglevel(0)
            connection.request("GET", target, headers={"Authorization": b"Bearer " + key.encode("utf-8")})
            with closing(connection.getresponse()) as response:
                status = response.status
    except (OSError, ValueError, http.client.HTTPException):
        return "UNREACHABLE", "The source did not respond to the key check."
    if 200 <= status < 300:
        return "KEY_OK", "The source accepted the key check."
    if status in (401, 403):
        return "KEY_REJECTED", "The source rejected the key."
    if status == 429:
        return "LIMIT_REACHED", "The source reported a request limit."
    return "UNREACHABLE", "The source did not complete the key check."


def _key_check_result(gate, test_url, key):
    status = gate["status"]
    if status == "ALLOWED":
        return _probe_key(test_url, gate["would_send"]["base_url"], key)
    if status in ("DAILY_CAP_REACHED", "RATE_LIMIT_REACHED"):
        return "LIMIT_REACHED", gate["reason"]
    if status == "NEEDS_KEY":
        return "KEY_REJECTED", gate["reason"]
    return "UNREACHABLE", gate["reason"]


def _check_file_name(source_id):
    return source_id + ".check.json"


@_mask_errors
def check_source_key(db_path, vault_dir, source_id, test_url, clock, sleep):
    """Make one device-gated key check and save the result in the private vault."""
    try:
        vault = _vault_path(vault_dir)
        filename = _key_filename(source_id)
        checked_at = datetime.fromtimestamp(float(clock()), timezone.utc)
        with _keys_directory(vault) as directory:
            key, identity = _read_source_key(directory, filename)
    except (TypeError, ValueError, OverflowError, OSError):
        return _device_result(_registry_redactor(), "UNREACHABLE", reason="The key check could not start.")
    mask = _registry_redactor(() if key is None else (key,))
    # Use the same device gate and key snapshot for the log and the request.
    gate = _gate_with_key(db_path, source_id, "look_up", True, checked_at.date().isoformat(), clock, sleep,
                          False, key is not None, mask)
    if key is None and gate["status"] == "ALLOWED":
        status, reason = "KEY_REJECTED", "This device has no stored key for this source."
    else:
        status, reason = _key_check_result(gate, test_url, key)
    timestamp = checked_at.isoformat()
    record = {"checked_at": timestamp, "result": status, "key_file": identity}
    try:
        with _keys_directory(vault, create=True) as directory:
            _write_private_file(directory, _check_file_name(source_id), json.dumps(record))
    except (ValueError, OSError):
        reason += " The result could not be saved on this device."
    return _device_result(mask, status, reason=reason, checked_at=timestamp)


@_mask_errors
def remove_source_key(vault_dir, source_id):
    """Remove only the selected source's private key file in the device vault."""
    vault = _vault_path(vault_dir)
    filename = _key_filename(source_id)
    mask = _registry_redactor()
    with _keys_directory(vault) as directory:
        if directory is None or _local_file_info(directory, filename) is None:
            return _device_result(mask, "KEY_NOT_FOUND")
        try:
            os.unlink(filename, dir_fd=directory)
        except FileNotFoundError:
            return _device_result(mask, "KEY_NOT_FOUND")
        except OSError:
            raise ValueError("The selected key could not be removed.") from None
    return _device_result(mask, "KEY_REMOVED")


def _last_key_check(directory, source_id, identity):
    try:
        text, _ = _read_private_file(directory, _check_file_name(source_id), 2048)
        if text is None:
            return None, None
        record = json.loads(text)
        if identity is not None and record["key_file"] != identity:
            return None, None
        checked_at = datetime.fromisoformat(record["checked_at"])
        result = record["result"]
        if checked_at.utcoffset() is not None and result in _CHECK_RESULTS:
            return checked_at.isoformat(), result
    except (KeyError, TypeError, ValueError):
        pass
    return None, None


@_mask_errors
def key_report(db_path, vault_dir):
    """Report key availability and the last check without reading secrets into the report."""
    vault = _vault_path(vault_dir)
    entries = {entry["source_id"]: entry for entry in _registry_entries(db_path)}
    sources = []
    with _keys_directory(vault) as directory:
        source_ids = {source_id for source_id, entry in entries.items() if entry["needs_key"]}
        if directory is not None:
            source_ids.update(filename[:-4] for filename in os.listdir(directory)
                              if filename.endswith(".key") and _valid_source_id(filename[:-4]))
        for source_id in sorted(source_ids):
            key, identity = _read_source_key(directory, _key_filename(source_id))
            checked_at, result = _last_key_check(directory, source_id, identity)
            sources.append({
                "source_id": source_id,
                "name": entries.get(source_id, {}).get("name", source_id),
                "key_stored": key is not None,
                "last_checked_at": checked_at,
                "last_result": result,
            })
    return _device_result(_registry_redactor(), "OK", sources=sources)


# SR-2-04 review fix: scope redaction to the vault paths saved with the registry.
from contextvars import ContextVar


_REDACTION_DB = ContextVar("source_registry_redaction_db", default=None)
_OPENED_REGISTRIES = set()
_SR2_OPEN_REGISTRY = _open_registry
_SR2_REGISTRY_REDACTOR = _registry_redactor
_SR2_GATE_WITH_KEY = _gate_with_key


def _open_registry(db_path):
    conn = _SR2_OPEN_REGISTRY(db_path)
    try:
        database = Path(db_path).resolve()
    except (OSError, RuntimeError):
        conn.close()
        raise
    with _VAULTS_LOCK:
        _OPENED_REGISTRIES.add(database)
    return conn


def _default_key_registry():
    with _VAULTS_LOCK:
        _OPENED_REGISTRIES.intersection_update(path for path in _OPENED_REGISTRIES if path.is_file())
        if len(_OPENED_REGISTRIES) > 1:
            raise ValueError("Pass db_path when more than one source registry is open.")
        return next(iter(_OPENED_REGISTRIES), None)


def _recorded_vaults(db_path):
    if db_path is None:
        return ()
    try:
        database = Path(db_path).resolve()
        if not database.is_file():
            return ()
        with closing(sqlite3.connect(database.as_uri() + "?mode=ro", uri=True)) as conn:
            has_index = conn.execute(
                "SELECT 1 FROM sqlite_schema WHERE type = 'table' AND name = 'source_key_vaults'"
            ).fetchone()
            if not has_index:
                return ()
            return tuple(Path(row[0]) for row in conn.execute("SELECT vault_path FROM source_key_vaults"))
    except (OSError, RuntimeError, TypeError, ValueError, sqlite3.Error):
        raise ValueError("The registry's saved vault paths could not be read.") from None


def _recorded_vault_keys(vault):
    try:
        if not vault.is_absolute() or vault.is_relative_to(_REPOSITORY) or vault.resolve() != vault:
            raise ValueError
        with _keys_directory(vault) as directory:
            if directory is None:
                raise ValueError
            keys = set()
            for filename in os.listdir(directory):
                if filename.endswith(".key") and _valid_source_id(filename[:-4]):
                    key, _ = _read_source_key(directory, filename)
                    if key is not None:
                        keys.add(key)
            return keys
    except (OSError, RuntimeError, ValueError):
        raise ValueError("A saved vault could not be read. Its folder must use 0700 and key files 0600.") from None


def _registry_redactor(extra=()):
    keys = set(extra)
    for vault in _recorded_vaults(_REDACTION_DB.get()):
        keys.update(_recorded_vault_keys(vault))
    return _SR2_REGISTRY_REDACTOR(keys)


def _with_recorded_vaults(function):
    @wraps(function)
    def scoped(db_path, *args, **kwargs):
        scope = _REDACTION_DB.set(db_path)
        try:
            result = function(db_path, *args, **kwargs)
            return _mask_result(result, _registry_redactor())
        finally:
            _REDACTION_DB.reset(scope)

    return scoped


@_mask_errors
def store_source_key(vault_dir, source_id, key_text, *, db_path=None):
    """Store a key locally and record the vault path in the selected registry."""
    vault = _vault_path(vault_dir)
    filename = _key_filename(source_id)
    key = _validated_key(key_text)
    database = db_path if db_path is not None else _default_key_registry()
    scope = _REDACTION_DB.set(database)
    try:
        mask = _registry_redactor((key,))
        if database is not None and mask(str(vault)) != str(vault):
            raise ValueError("The vault path must be free of stored keys.")
        with _keys_directory(vault, create=True) as directory:
            if database is None:
                _write_private_file(directory, filename, key)
            else:
                _local_file_info(directory, filename)
                with closing(_open_registry(database)) as conn:
                    with conn:
                        conn.execute("CREATE TABLE IF NOT EXISTS source_key_vaults (vault_path TEXT PRIMARY KEY NOT NULL)")
                        conn.execute("INSERT OR IGNORE INTO source_key_vaults (vault_path) VALUES (?)", (str(vault),))
                    # The association must survive a crash during the file write.
                    # Hold the registry writer lock while the new key becomes visible.
                    with conn:
                        conn.execute("BEGIN IMMEDIATE")
                        _write_private_file(directory, filename, key)
        return _device_result(_registry_redactor((key,)), "KEY_STORED", masked_key=_masked_key(key))
    finally:
        _REDACTION_DB.reset(scope)


def _gate_with_key(db_path, source_id, purpose, approved, today, clock, sleep, bulk, has_key, mask):
    latest_mask = None

    def mask_audit(value):
        nonlocal latest_mask
        if latest_mask is None:
            latest_mask = _registry_redactor()
        return latest_mask(mask(value))

    return _SR2_GATE_WITH_KEY(db_path, source_id, purpose, approved, today, clock, sleep,
                              bulk, has_key, mask_audit)


register_source = _with_recorded_vaults(register_source)
load_seed_sources = _with_recorded_vaults(load_seed_sources)
source_status = _with_recorded_vaults(source_status)
export_source_registry = _with_recorded_vaults(export_source_registry)
gate_source_request = _with_recorded_vaults(gate_source_request)
device_source_status = _with_recorded_vaults(device_source_status)
device_gate_source_request = _with_recorded_vaults(device_gate_source_request)
key_setup_steps = _with_recorded_vaults(key_setup_steps)
check_source_key = _with_recorded_vaults(check_source_key)
key_report = _with_recorded_vaults(key_report)


# SR-2-04 review follow-up: require a registry and preserve vault retirements.
_SOURCE_VAULT_INDEX = "CREATE TABLE IF NOT EXISTS source_key_vaults (vault_path TEXT PRIMARY KEY NOT NULL)"
_SOURCE_VAULT_RETIREMENTS = """
CREATE TABLE IF NOT EXISTS source_key_vault_retirements (
    vault_path TEXT PRIMARY KEY NOT NULL REFERENCES source_key_vaults(vault_path),
    retired_at TEXT NOT NULL
)
"""
_READ_SAVED_VAULT_KEYS = _recorded_vault_keys


def _vault_table_exists(conn, name):
    return conn.execute(
        "SELECT 1 FROM sqlite_schema WHERE type = 'table' AND name = ?", (name,),
    ).fetchone() is not None


def _recorded_vaults(db_path):
    if db_path is None:
        return ()
    try:
        database = Path(db_path).resolve()
        if not database.is_file():
            return ()
        with closing(sqlite3.connect(database.as_uri() + "?mode=ro", uri=True)) as conn:
            if not _vault_table_exists(conn, "source_key_vaults"):
                return ()
            query = "SELECT vault_path FROM source_key_vaults AS saved"
            if _vault_table_exists(conn, "source_key_vault_retirements"):
                query += (
                    " WHERE NOT EXISTS (SELECT 1 FROM source_key_vault_retirements AS retired"
                    " WHERE retired.vault_path = saved.vault_path)"
                )
            return tuple(Path(row[0]) for row in conn.execute(query))
    except (OSError, RuntimeError, TypeError, ValueError, sqlite3.Error):
        raise ValueError("The registry's saved vault paths could not be read.") from None


def _recorded_vault_keys(vault):
    try:
        return _READ_SAVED_VAULT_KEYS(vault)
    except ValueError:
        raise ValueError(
            "A saved vault could not be read. Restore the vault with folder mode 0700 and private file "
            "mode 0600, or confirm its retirement."
        ) from None


def _vault_is_retired(conn, vault):
    return _vault_table_exists(conn, "source_key_vault_retirements") and conn.execute(
        "SELECT 1 FROM source_key_vault_retirements WHERE vault_path = ?", (str(vault),),
    ).fetchone() is not None


def _require_vault_for_storage(conn, vault):
    if _vault_is_retired(conn, vault):
        raise ValueError("This vault was retired. Choose a new vault folder for the replacement key.")


@_mask_errors
def store_source_key(vault_dir, source_id, key_text, *, db_path=None):
    """Save a device key only when its vault can be recorded in a registry."""
    vault = _vault_path(vault_dir)
    filename = _key_filename(source_id)
    key = _validated_key(key_text)
    database = db_path if db_path is not None else _default_key_registry()
    if database is None:
        raise ValueError("Pass db_path when no source registry is open to save this key safely.")
    scope = _REDACTION_DB.set(database)
    try:
        mask = _registry_redactor((key,))
        if mask(str(vault)) != str(vault):
            raise ValueError("The vault path must be free of stored keys.")
        with closing(_open_registry(database)) as conn, conn:
            conn.execute("BEGIN IMMEDIATE")
            _require_vault_for_storage(conn, vault)
            with _keys_directory(vault, create=True) as directory:
                _local_file_info(directory, filename)
                conn.execute(_SOURCE_VAULT_INDEX)
                conn.execute("INSERT OR IGNORE INTO source_key_vaults (vault_path) VALUES (?)", (str(vault),))
                # Commit the association before writing the key. Recheck it under the write lock.
                conn.commit()
                conn.execute("BEGIN IMMEDIATE")
                _require_vault_for_storage(conn, vault)
                _write_private_file(directory, filename, key)
        return _device_result(_registry_redactor((key,)), "KEY_STORED", masked_key=_masked_key(key))
    finally:
        _REDACTION_DB.reset(scope)


def _unavailable_vault_path(vault_dir):
    try:
        if not os.fspath(vault_dir):
            raise ValueError
        # Match the stored path even if it now points at a broken link.
        return Path(os.path.abspath(vault_dir))
    except (TypeError, ValueError, OSError):
        raise ValueError("vault_dir must name a recorded vault folder.") from None


def _find_saved_vault(conn, vault):
    if not _vault_table_exists(conn, "source_key_vaults"):
        return None
    try:
        resolved = vault.resolve()
    except (OSError, RuntimeError):
        resolved = vault
    row = conn.execute(
        "SELECT vault_path FROM source_key_vaults WHERE vault_path IN (?, ?) "
        "ORDER BY (vault_path = ?) DESC LIMIT 1", (str(vault), str(resolved), str(vault)),
    ).fetchone()
    return Path(row[0]) if row else None


@_mask_errors
def forget_source_vault(db_path, vault_dir, confirmed):
    """Retire a recorded vault that cannot be read, leaving its history in SQLite."""
    if confirmed is not True:
        raise ValueError("Confirm that you want to retire this vault and replace its key with the provider.")
    vault = _unavailable_vault_path(vault_dir)
    path_error = "That vault path is not recorded in this registry."
    if db_path is None or not Path(db_path).is_file():
        raise ValueError(path_error)
    with closing(_open_registry(db_path)) as conn, conn:
        conn.execute("BEGIN IMMEDIATE")
        vault = _find_saved_vault(conn, vault)
        if vault is None:
            raise ValueError(path_error)
        if _vault_is_retired(conn, vault):
            raise ValueError("That saved vault is already retired.")
        try:
            _recorded_vault_keys(vault)
        except ValueError:
            pass
        else:
            raise ValueError("That saved vault is still readable and must remain active.")
        retired_at = datetime.now(timezone.utc).isoformat(timespec="seconds")
        conn.execute(_SOURCE_VAULT_RETIREMENTS)
        conn.execute(
            "INSERT INTO source_key_vault_retirements (vault_path, retired_at) VALUES (?, ?)",
            (str(vault), retired_at),
        )
    return _device_result(
        _registry_redactor(), "VAULT_RETIRED", retired_at=retired_at,
        reason="Replace the key with the provider and save the replacement in a new vault folder.",
    )


# Batch SR-3: gated source adapters, routes and citation labels.
import xml.etree.ElementTree as ElementTree
from urllib.parse import urlencode

import uclrcde_core as core
from uclrcde_oracle import BC_KPL_STATEMENT, source_notice_for
from uclrcde_sources import check_public_law_query


# CiviX Server API, read 2026-11-29:
# https://www.bclaws.gov.bc.ca/civix/template/complete/api/API_search.html
# https://www.bclaws.gov.bc.ca/civix/template/complete/api/API_document.html
_CIVIX_SEARCH = "/civix/search/complete/fullsearch"
_CIVIX_DOCUMENT = "/civix/document/id/complete/{}/{}/xml"
_CIVIX_HIT_LIMIT = 10
_CIVIX_MAX_BYTES = 5_000_000

# https://github.com/canlii/API_documentation/blob/master/EN.md, read 2026-11-29.
# Paths checked against the documentation. Live behaviour NOT CHECKED.
_CANLII_HOST = "api.canlii.org"
_CANLII_DATABASES = "/v1/caseBrowse/en/"
_CANLII_CASE = _CANLII_DATABASES + "{}/{}/"
_CANLII_MAX_BYTES = 256_000
_ADAPTER_ID = re.compile(r"[A-Za-z0-9_-][A-Za-z0-9_.-]{0,199}")

_ADAPTER_REQUEST = ContextVar("source_adapter_request", default=None)
_SR2_DEVICE_GATE_DECISION = _device_gate_decision


def _device_gate_decision(conn, source_id, purpose, approved, today, clock, sleep, bulk, has_key, now):
    adapter = _ADAPTER_REQUEST.get()
    if adapter is None or adapter[0] != source_id:
        return _SR2_DEVICE_GATE_DECISION(conn, source_id, purpose, approved, today, clock, sleep,
                                         bulk, has_key, now)

    inside_window = False

    def refuse_delay(_seconds):
        nonlocal inside_window
        inside_window = True
        raise ValueError("The CanLII request window is still closed.")

    wait = refuse_delay if source_id == "canlii" and callable(sleep) else sleep
    result, slot = _SR2_DEVICE_GATE_DECISION(conn, source_id, purpose, approved, today, clock, wait,
                                             bulk, has_key, now)
    if inside_window:
        result = _base_result("RATE_LIMIT_REACHED", "Wait for the next CanLII request window.")
    if result["status"] == "ALLOWED":
        try:
            _adapter_endpoint(adapter[2], result["would_send"]["base_url"], canlii=source_id == "canlii")
        except ValueError:
            result = _base_result("REFUSED", "base_url must match the registered source endpoint.")
            slot = None
    # The existing gate writes this reason and masks it before it hits SQLite.
    return {**result, "reason": f"{result['reason']} Request path {adapter[1]}."}, slot


def _adapter_gate(db_path, vault, source_id, purpose, approved, timestamp, clock, sleep, path, base_url):
    _without_stored_key(path)
    scope = _ADAPTER_REQUEST.set((source_id, path, base_url))
    try:
        today = timestamp.date().isoformat()
        if vault is None:
            return gate_source_request(db_path, source_id, purpose, approved, today, clock, sleep)
        return device_gate_source_request(db_path, vault, source_id, purpose, approved, today, clock, sleep)
    finally:
        _ADAPTER_REQUEST.reset(scope)


def _adapter_ids(value, field):
    if (not isinstance(value, (tuple, list)) or len(value) != 2
            or any(not isinstance(part, str) or not _ADAPTER_ID.fullmatch(part) for part in value)):
        raise ValueError(f"{field} must contain two valid identifiers.")
    return tuple(value)


def _adapter_endpoint(base_url, registered_url, *, canlii=False):
    url = _required_text(base_url, "base_url")
    parts = urlsplit(url)
    local = parts.scheme == "http" and parts.hostname == "127.0.0.1"
    _https_url("https" + url[4:] if local else url, "base_url")
    port = parts.port or (80 if local else 443)
    registered = urlsplit(registered_url)
    paths = ("", "/v1") if canlii else ("",)
    if ((parts.hostname, port) != (registered.hostname, registered.port or 443)
            or parts.path.rstrip("/") not in paths or registered.path.rstrip("/") not in paths):
        raise ValueError("base_url must match the registered source endpoint.")
    if canlii and parts.hostname != "127.0.0.1" and (parts.hostname, port) != (_CANLII_HOST, 443):
        raise ValueError("CanLII requests must use its HTTPS API endpoint.")
    return parts.hostname, port, local


def _adapter_get(endpoint, path, params, accept, max_bytes):
    """Send one request. Keep any query credentials inside the HTTP call."""
    host, port, local = endpoint
    connection_type = http.client.HTTPConnection if local else http.client.HTTPSConnection
    try:
        with closing(connection_type(host, port, timeout=5)) as conn:
            conn.set_debuglevel(0)
            conn.request("GET", path + ("?" + urlencode(params) if params else ""),
                         headers={"Accept": accept})
            with closing(conn.getresponse()) as reply:
                body = reply.read(max_bytes + 1) if reply.status == 200 and max_bytes else None
                if body is not None and len(body) > max_bytes:
                    body = None
                return reply.status, body
    except (OSError, ValueError, http.client.HTTPException):
        return None, None


class _CivixTreeBuilder(ElementTree.TreeBuilder):
    def doctype(self, name, public_id, system_id):
        raise ValueError("CiviX XML must be free of document type declarations.")


def _civix_root(body):
    if body is None:
        raise ValueError("The CiviX XML reply exceeded the size limit.")
    return ElementTree.fromstring(body, parser=ElementTree.XMLParser(target=_CivixTreeBuilder()))


def _civix_hits(root):
    if root.tag != "results":
        raise ValueError("The CiviX search reply must contain a results element.")
    hits = []
    for hit in root.findall("doc")[:_CIVIX_HIT_LIMIT]:
        title = _required_text(hit.findtext("CIVIX_DOCUMENT_TITLE"), "CIVIX_DOCUMENT_TITLE")
        index_id, document_id = _adapter_ids(
            (hit.findtext("CIVIX_INDEX_ID"), hit.findtext("CIVIX_DOCUMENT_ID")), "CiviX hit"
        )
        hits.append({"title": title, "CIVIX_INDEX_ID": index_id, "CIVIX_DOCUMENT_ID": document_id})
    return hits


_CIVIX_TEXT_BLOCKS = frozenset({
    "title", "part", "division", "section", "subsection", "paragraph", "subparagraph",
    "num", "text", "marginalnote", "definition", "chapter", "yearenacted", "assentedto",
})


def _civix_document(root):
    if root.tag.rsplit("}", 1)[-1] not in {"act", "regulation", "bylaw", "document"}:
        raise ValueError("The CiviX reply must be a legislative document.")
    title_tag = root.find("{*}title")
    title = _required_text(" ".join(title_tag.itertext()) if title_tag is not None else None, "title")
    pieces = []

    def collect(node):
        block = node.tag.rsplit("}", 1)[-1] in _CIVIX_TEXT_BLOCKS
        if block:
            pieces.append("\n")
        if node.text:
            pieces.append(node.text)
        for child in node:
            collect(child)
            if child.tail:
                pieces.append(child.tail)
        if block:
            pieces.append("\n")

    collect(root)
    lines = (" ".join(line.split()) for line in "".join(pieces).splitlines())
    text = "\n".join(line for line in lines if line)
    if text == " ".join(title.split()):
        raise ValueError("The CiviX document must contain text beyond its title.")
    return title, text


_BC_LAWS_PROVENANCE = (
    "CREATE TABLE IF NOT EXISTS bc_laws_provenance ("
    "doc_id TEXT PRIMARY KEY NOT NULL REFERENCES source_documents(doc_id), "
    "civix_index_id TEXT NOT NULL, civix_document_id TEXT NOT NULL, title TEXT NOT NULL, "
    "source_url TEXT NOT NULL, licence TEXT NOT NULL, fetched_at TEXT NOT NULL)"
)


def _lock_civix_document(db_path, matter, ids, title, text, source_url, timestamp):
    _without_stored_key([matter, *ids, title, text, source_url])
    source_type = "UNOFFICIAL_COPY_BC_LAWS"
    doc_id = ":".join(("BC-LAWS", matter, *ids, core._sha256_text(text)))
    with closing(open_uclrcde_db(db_path)) as conn:
        conn.execute(_BC_LAWS_PROVENANCE)
        try:
            locked = core.ingest_and_lock_legal_source_document(db_path, matter, doc_id, title, text, source_type)
        except sqlite3.IntegrityError:
            # The locker may have raced another copy of the same document.
            locked = core.ingest_and_lock_legal_source_document(db_path, matter, doc_id, title, text, source_type)
        with conn:
            stored = conn.execute("SELECT title, source_type FROM source_documents WHERE doc_id = ?", (doc_id,)).fetchone()
            if tuple(stored) != (title, source_type):
                raise ValueError("The locked document does not match this BC Laws copy.")
            # An identical fetch can fill in provenance after a retry.
            conn.execute(
                "INSERT INTO bc_laws_provenance VALUES (?, ?, ?, ?, ?, ?, ?) ON CONFLICT(doc_id) DO NOTHING",
                (doc_id, *ids, title, source_url, BC_KPL_STATEMENT, timestamp.isoformat()),
            )
            row = conn.execute(
                "SELECT source_url, licence, fetched_at FROM bc_laws_provenance WHERE doc_id = ?", (doc_id,),
            ).fetchone()
    provenance = dict(zip(("source_url", "licence", "fetched_at"), row))
    return _base_result("LOCKED", "BC Laws text was sealed in the matter.",
                        document={**locked, "required_notice": BC_KPL_STATEMENT},
                        provenance={"doc_id": doc_id, "civix_index_id": ids[0],
                                    "civix_document_id": ids[1], "title": title, **provenance})


@_with_recorded_vaults
@_mask_errors
def bc_laws_lookup(db_path, library_case_id, query, approved_by_person, base_url, clock, sleep, document=None):
    """Search CiviX for up to ten hits or lock one selected (index_id, document_id) in a matter."""
    try:
        timestamp = datetime.fromtimestamp(float(clock()), timezone.utc)
        if document is None:
            query = _required_text(query, "query")
            privacy = check_public_law_query(query)
            if not privacy["allowed"]:
                return _base_result("REFUSED", privacy["reason"])
            _without_stored_key([query, unquote(query)])
            path = _CIVIX_SEARCH
            params = {"q": query, "s": 0, "e": _CIVIX_HIT_LIMIT, "nFrag": 1, "lFrag": 100}
        else:
            ids = _adapter_ids(document, "document")
            path = _CIVIX_DOCUMENT.format(*ids)
            params = None
            with closing(open_uclrcde_db(db_path)) as conn:
                matter = core._require_matter(conn, library_case_id)["matter_id"]
        purpose = "look_up" if document is None else "store_copy"
        gate = _adapter_gate(db_path, None, "bc-laws", purpose, approved_by_person, timestamp, clock, sleep, path, base_url)
        if gate["status"] != "ALLOWED":
            return gate
        origin = gate["would_send"]["base_url"]
        endpoint = _adapter_endpoint(base_url, origin)
    except (TypeError, ValueError, OverflowError, OSError) as exc:
        return _base_result("REFUSED", str(exc))

    status, body = _adapter_get(endpoint, path, params, "application/xml", _CIVIX_MAX_BYTES)
    if status != 200:
        return _base_result("UNREACHABLE", "BC Laws did not return the requested XML.")
    try:
        root = _civix_root(body)
        if document is None:
            return _base_result("OK", "BC Laws search completed.", hits=_civix_hits(root))
        title, text = _civix_document(root)
    except (ElementTree.ParseError, ValueError, RecursionError):
        return _base_result("FORMAT_ERROR", "BC Laws returned XML outside the expected CiviX format.")
    try:
        return _lock_civix_document(db_path, matter, ids, title, text, origin + path, timestamp)
    except (ValueError, sqlite3.Error):
        return _base_result("REFUSED", "The BC Laws copy and its provenance could not be recorded.")


_CANLII_CASE_METADATA = (
    "CREATE TABLE IF NOT EXISTS canlii_case_metadata ("
    "database_id TEXT NOT NULL, case_id TEXT NOT NULL, title TEXT NOT NULL, "
    "decision_date TEXT NOT NULL, citation TEXT NOT NULL, url TEXT NOT NULL, fetched_at TEXT NOT NULL, "
    "PRIMARY KEY (database_id, case_id))"
)


def _canlii_metadata(body, reference, mask):
    reply = json.loads(body)
    if not isinstance(reply, dict) or (reply.get("databaseId", reference[0]),
                                      reply.get("caseId", reference[1])) != reference:
        raise ValueError("The reply must describe the requested case.")
    title = _required_text(reply.get("title"), "title")
    decision_date = _parse_date(reply.get("decisionDate"), "decisionDate").isoformat()
    citation = _required_text(reply.get("citation"), "citation")
    url = _required_text(reply.get("url"), "url")
    # The documented short link can use HTTP. Return its HTTPS equivalent.
    if url.startswith("http://canlii.ca/"):
        url = "https" + url[4:]
    url = _https_url(url, "url")
    parts = urlsplit(url)
    if (parts.hostname not in {"canlii.ca", "www.canlii.org", "canlii.org"}
            or parts.port not in (None, 443) or not parts.path.strip("/") or "?" in url or "#" in url):
        raise ValueError("The reply must include a public CanLII case link.")
    metadata = {"title": title, "date": decision_date, "citation": citation, "url": url}
    for value in metadata.values():
        if mask(value) != value or mask(unquote(value)) != unquote(value):
            raise ValueError("The case metadata must be free of stored keys.")
    return metadata


def _canlii_request(db_path, vault, reference, approved, base_url, timestamp, clock, sleep):
    path = _CANLII_DATABASES if reference is None else _CANLII_CASE.format(*reference)
    with closing(_open_registry(db_path)) as conn:
        if _vault_is_retired(conn, vault):
            return _base_result("NEEDS_KEY", "This vault was retired. Use a replacement key in a new vault."), None
    with _keys_directory(vault) as directory:
        _, identity = _read_source_key(directory, _key_filename("canlii"))
    gate = _adapter_gate(db_path, vault, "canlii", "look_up", approved, timestamp, clock, sleep, path, base_url)
    if gate["status"] != "ALLOWED":
        return gate, identity
    with _keys_directory(vault) as directory:
        key, identity = _read_source_key(directory, _key_filename("canlii"))
    if key is None:
        return _base_result("NEEDS_KEY", "This device has no stored CanLII key."), None
    mask = _registry_redactor((key,))
    if mask(path) != path:
        return _base_result("REFUSED", "The CanLII request path must be free of stored keys."), identity
    endpoint = _adapter_endpoint(base_url, gate["would_send"]["base_url"], canlii=True)
    max_bytes = 0 if reference is None else _CANLII_MAX_BYTES
    status, body = _adapter_get(endpoint, path, {"api_key": key}, "application/json", max_bytes)
    if status in (401, 403):
        return _base_result("KEY_REJECTED", "CanLII rejected the key."), identity
    if status == 429:
        return _base_result("LIMIT_REACHED", "CanLII reported a request limit."), identity
    if status is None or not 200 <= status < 300:
        return _base_result("UNREACHABLE", "CanLII did not complete the request."), identity
    if reference is None:
        return _base_result("KEY_OK", "CanLII accepted the key check."), identity
    try:
        metadata = _canlii_metadata(body, reference, mask)
    except (TypeError, ValueError, RecursionError):
        return _base_result("FORMAT_ERROR", "CanLII did not return usable metadata for this case."), identity
    return _base_result("OK", "CanLII case metadata was found.", metadata=metadata), identity


@_with_recorded_vaults
@_mask_errors
def canlii_metadata_lookup(db_path, vault_dir, case_reference, approved_by_person, base_url, clock, sleep):
    """Fetch and store metadata for one (databaseId, caseId), with a public link to the text."""
    try:
        reference = _adapter_ids(case_reference, "case_reference")
        vault = _vault_path(vault_dir)
        timestamp = datetime.fromtimestamp(float(clock()), timezone.utc)
        result, _ = _canlii_request(db_path, vault, reference, approved_by_person, base_url, timestamp, clock, sleep)
        if result["status"] != "OK":
            return result
        metadata = result["metadata"]
        _without_stored_key([*reference, metadata])
        with closing(open_uclrcde_db(db_path)) as conn, conn:
            conn.execute(_CANLII_CASE_METADATA)
            conn.execute(
                "INSERT INTO canlii_case_metadata VALUES (?, ?, ?, ?, ?, ?, ?) "
                "ON CONFLICT(database_id, case_id) DO UPDATE SET title = excluded.title, "
                "decision_date = excluded.decision_date, citation = excluded.citation, "
                "url = excluded.url, fetched_at = excluded.fetched_at "
                "WHERE excluded.fetched_at >= canlii_case_metadata.fetched_at",
                (*reference, metadata["title"], metadata["date"], metadata["citation"],
                 metadata["url"], timestamp.isoformat()),
            )
    except (TypeError, ValueError, OverflowError, OSError, sqlite3.Error):
        return _base_result("REFUSED", "The CanLII lookup could not be completed with these inputs.")
    return result


@_with_recorded_vaults
@_mask_errors
def check_canlii_key(db_path, vault_dir, base_url, clock, sleep):
    """Run one gated database-list request and record the SR-2 key check status locally."""
    try:
        vault = _vault_path(vault_dir)
        checked_at = datetime.fromtimestamp(float(clock()), timezone.utc)
        result, identity = _canlii_request(db_path, vault, None, True, base_url, checked_at, clock, sleep)
    except (TypeError, ValueError, OverflowError, OSError, sqlite3.Error):
        return _device_result(_registry_redactor(), "UNREACHABLE", reason="The CanLII key check could not start.")
    status = {
        "DAILY_CAP_REACHED": "LIMIT_REACHED", "RATE_LIMIT_REACHED": "LIMIT_REACHED", "NEEDS_KEY": "KEY_REJECTED",
    }.get(result["status"], result["status"])
    if status not in _CHECK_RESULTS:
        status = "UNREACHABLE"
    reason = result["reason"]
    timestamp = checked_at.isoformat()
    record = {"checked_at": timestamp, "result": status, "key_file": identity}
    try:
        with closing(_open_registry(db_path)) as conn, conn:
            conn.execute("BEGIN IMMEDIATE")
            if not _vault_is_retired(conn, vault):
                with _keys_directory(vault, create=True) as directory:
                    _write_private_file(directory, _check_file_name("canlii"), json.dumps(record))
    except (ValueError, OSError, sqlite3.Error):
        reason += " The result could not be saved on this device."
    return _device_result(_registry_redactor(), status, reason=reason, checked_at=timestamp)


_SOURCE_SEED = Path(__file__).with_name("uclrcde_sources_seed.json")
_SOURCE_CORRECTIONS = Path(__file__).with_name("uclrcde_sources_seed_corrections_2026-11-29.json")

# Court websites checked 2026-11-29. Only the person enters the search text there.
_COURT_SEARCH_LINKS = {
    "bc-courts": "https://www.bccourts.ca/search_judgments.aspx",
    "bc-provincial-court": "https://provincialcourt.bc.ca/judgments-decisions",
}
_BCPC_DECISIONS_LINK = "https://www.canlii.org/en/bc/bcpc/"
_COURT_LINK_REASON = "Automated downloads are on hold while permission under the court's terms is checked."


def _bundled_source_entries(*paths):
    return {entry["source_id"]: entry for path in paths for entry in json.loads(path.read_text(encoding="utf-8"))}


@_with_recorded_vaults
@_mask_errors
def _court_link_out(db_path, source_id, case_name):
    if not isinstance(source_id, str) or source_id not in _COURT_SEARCH_LINKS:
        return _base_result("REFUSED", "Choose bc-courts or bc-provincial-court for a court search link.")
    try:
        case_name = _required_text(case_name, "case_name")
    except ValueError as exc:
        return _base_result("REFUSED", str(exc))
    entry = None
    if db_path is not None:
        with closing(_open_registry(db_path)) as conn:
            latest = _latest_entry(conn, source_id)
        if latest:
            entry = json.loads(latest[1])
    if entry is None:
        entry = _bundled_source_entries(_SOURCE_CORRECTIONS)[source_id]
    result = _base_result("LINK_OUT_ONLY", _COURT_LINK_REASON, source_id=source_id, name=entry["name"],
                          search_url=_COURT_SEARCH_LINKS[source_id], terms_url=entry["terms_url"], case_name=case_name)
    if source_id == "bc-provincial-court":
        result["decisions_url"] = _BCPC_DECISIONS_LINK
    return result


def court_link_out(source_id, case_name, *, db_path=None):
    """Give manual court links and local search text, using the newest registered terms if a DB is supplied."""
    return _court_link_out(db_path, source_id, case_name)


_ROUTE_SOURCES = {
    "statute": ("bc-laws", "justice-laws", "justice-laws-xml", "a2aj"),
    "case_metadata": ("canlii", "a2aj", *_COURT_SEARCH_LINKS),
    "case_text": ("a2aj", *_COURT_SEARCH_LINKS),
    "court_judgment": tuple(_COURT_SEARCH_LINKS),
}
_STATUTE_LINKS = {
    "bc-laws": ("BC Laws", "https://www.bclaws.gov.bc.ca/"),
    "justice-laws": ("Justice Laws", "https://laws-lois.justice.gc.ca/eng/"),
}


@_with_recorded_vaults
@_mask_errors
def best_available_route(db_path, vault_dir, need, today):
    """List ready sources, manual links, and sign-up steps for a supported research need."""
    if not isinstance(need, str) or need not in _ROUTE_SOURCES:
        return _base_result("REFUSED", "need must be statute, case_metadata, case_text or court_judgment.")
    try:
        _parse_date(today, "today")
        vault = _vault_path(vault_dir) if vault_dir is not None else None
    except ValueError as exc:
        return _base_result("REFUSED", str(exc))
    entries = {entry["source_id"]: entry for entry in _registry_entries(db_path)}
    routes = {"READY": [], "LINK_OUT_ONLY": [], "NEEDS_KEY": []}
    keyless = set()
    for source_id in _ROUTE_SOURCES[need]:
        entry = entries.get(source_id)
        if entry is None or "look_up" not in entry["allowed_uses"] or entry["access"] == "fetch":
            continue
        if vault is not None and entry["needs_key"]:
            status = device_source_status(db_path, vault, source_id, today)
        else:
            status = source_status(db_path, source_id, today)
        if status["status"] not in routes:
            continue
        route = {"source_id": source_id, "name": entry["name"], "access": entry["access"],
                 "status": status["status"], "reason": status["reason"], "needs_key": entry["needs_key"]}
        if status["status"] == "NEEDS_KEY":
            route["key_signup_url"] = entry["key_signup_url"]
            route["signup_step"] = "Request a key from the source and save it on this device."
        if status["status"] == "LINK_OUT_ONLY":
            route["url"] = _COURT_SEARCH_LINKS.get(source_id, entry["base_url"])
            route["terms_url"] = entry["terms_url"]
            if source_id == "bc-provincial-court":
                route["decisions_url"] = _BCPC_DECISIONS_LINK
        routes[status["status"]].append(route)
        if not entry["needs_key"] or status["status"] == "LINK_OUT_ONLY":
            keyless.add(source_id)

    if need == "statute":
        for source_id, (name, url) in _STATUTE_LINKS.items():
            if source_id not in keyless:
                routes["LINK_OUT_ONLY"].append(_base_result(
                    "LINK_OUT_ONLY", "Look up the statute on the publisher's website.",
                    source_id=source_id, name=name, access="link_out", needs_key=False, url=url,
                ))
    elif not routes["LINK_OUT_ONLY"]:
        source_id = "bc-courts"
        routes["LINK_OUT_ONLY"].append(_base_result(
            "LINK_OUT_ONLY", _COURT_LINK_REASON, source_id=source_id, name="BC Courts",
            access="link_out", needs_key=False, url=_COURT_SEARCH_LINKS[source_id],
        ))
    ordered = routes["READY"] + routes["LINK_OUT_ONLY"] + routes["NEEDS_KEY"]
    return _base_result("OK", "Available source routes are listed in order.", need=need, routes=ordered)


_ANSWER_PROVENANCE = (
    ("bc_laws_provenance", "bc-laws"),
    ("official_law_provenance", "justice-laws"),
    ("source_provenance", "a2aj"),
)


def _refuse_source_labels(reason):
    return _base_result("REFUSED", reason, label="REFUSED", reasons=[reason],
                        answer_text=None, quotes=[], source_labels=[], notice=core.LEGAL_INFORMATION_NOTICE)


@_with_recorded_vaults
@_mask_errors
def _label_answer_sources(db_path, answer):
    if not isinstance(answer, dict) or not isinstance(answer.get("source_doc_ids"), list) or not isinstance(answer.get("quotes"), list):
        return _refuse_source_labels("The answer must contain source_doc_ids and quotes from the answer gate.")
    try:
        ids = [_required_text(doc_id, "doc_id") for doc_id in answer["source_doc_ids"]]
        ids.extend(_required_text(quote["doc_id"], "doc_id") for quote in answer["quotes"])
    except (TypeError, KeyError, ValueError):
        return _refuse_source_labels("Every citation must identify a locked document.")
    if not ids and answer.get("answer_text") is not None:
        return _refuse_source_labels("An answer with text must cite a locked document.")

    labels = []
    if ids:
        entries = _bundled_source_entries(_SOURCE_SEED, _SOURCE_CORRECTIONS)
        entries.update((entry["source_id"], entry) for entry in _registry_entries(db_path))
        with closing(open_uclrcde_db(db_path)) as conn:
            tables = [(table, source_id) for table, source_id in _ANSWER_PROVENANCE if _vault_table_exists(conn, table)]
            for doc_id in dict.fromkeys(ids):
                for table, source_id in tables:
                    row = conn.execute(f"SELECT fetched_at FROM {table} WHERE doc_id = ?", (doc_id,)).fetchone()
                    if row and isinstance(row[0], str) and row[0].strip():
                        break
                else:
                    return _refuse_source_labels(f"Cited document {doc_id!r} has no source provenance label.")
                entry = entries[source_id]
                try:
                    core._verified_document(conn, doc_id)
                    notice = BC_KPL_STATEMENT if source_id == "bc-laws" else source_notice_for(db_path, doc_id)
                except ValueError:
                    return _refuse_source_labels(f"Cited document {doc_id!r} could not be verified as a locked copy.")
                if entry["required_notice"] and entry["required_notice"] not in notice:
                    notice += "\n" + entry["required_notice"]
                labels.append({"doc_id": doc_id, "source_id": source_id, "source_name": entry["name"],
                               "access": entry["access"], "fetched_at": row[0],
                               "verified": entry["verified"], "required_notice": notice})
    return {**answer, "source_labels": labels}


def label_answer_sources(answer, db_path):
    """Label every distinct document cited by label_answer, or withhold the answer if a label is missing."""
    return _label_answer_sources(db_path, answer)


# SR-3 review follow-up: share CiviX provenance with the notice and receipt readers.
from uclrcde_sources import _ensure_tables


_SR3_CIVIX_DOCUMENT = _civix_document
_SR3_BC_LAWS_LOOKUP = bc_laws_lookup
_CIVIX_DATASET = ContextVar("civix_dataset", default=None)
_CIVIX_LICENCE = "King's Printer Licence – British Columbia"


def _civix_document(root):
    parsed = _SR3_CIVIX_DOCUMENT(root)
    kind = root.tag.rsplit("}", 1)[-1]
    _CIVIX_DATASET.set("REGULATIONS-BC" if kind == "regulation" else "LEGISLATION-BC")
    return parsed


@wraps(_SR3_BC_LAWS_LOOKUP)
def bc_laws_lookup(*args, **kwargs):
    scope = _CIVIX_DATASET.set(None)
    try:
        return _SR3_BC_LAWS_LOOKUP(*args, **kwargs)
    finally:
        _CIVIX_DATASET.reset(scope)


def _lock_civix_document(db_path, matter, ids, title, text, source_url, timestamp):
    _without_stored_key([matter, *ids, title, text, source_url])
    dataset = _CIVIX_DATASET.get()
    source_type = "UNOFFICIAL_COPY_BC_LAWS"
    doc_id = ":".join(("BC-LAWS", matter, *ids, core._sha256_text(text)))
    _ensure_tables(db_path)
    try:
        locked = core.ingest_and_lock_legal_source_document(db_path, matter, doc_id, title, text, source_type)
    except sqlite3.IntegrityError:
        # A concurrent fetch may have sealed the same copy first.
        locked = core.ingest_and_lock_legal_source_document(db_path, matter, doc_id, title, text, source_type)

    with closing(open_uclrcde_db(db_path)) as conn, conn:
        conn.execute("BEGIN IMMEDIATE")
        sealed = core._verified_document(conn, doc_id)
        if (sealed["title"], sealed["source_type"]) != (title, source_type):
            raise ValueError("The locked document does not match this BC Laws copy.")
        conn.execute(_BC_LAWS_PROVENANCE)
        conn.execute(
            "INSERT INTO bc_laws_provenance VALUES (?, ?, ?, ?, ?, ?, ?) ON CONFLICT(doc_id) DO NOTHING",
            (doc_id, *ids, title, source_url, BC_KPL_STATEMENT, timestamp.isoformat()),
        )
        source_url, licence, fetched_at = conn.execute(
            "SELECT source_url, licence, fetched_at FROM bc_laws_provenance WHERE doc_id = ?", (doc_id,),
        ).fetchone()
        # Use the first fetch's provenance when refetching a copy sealed before this fix.
        licence_layers = json.dumps({"text": _CIVIX_LICENCE}, ensure_ascii=False)
        conn.execute(
            "INSERT INTO source_provenance (doc_id, citation, dataset, source_url, upstream_license, "
            "license_layers, noncommercial, label, fetched_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?) "
            "ON CONFLICT(doc_id) DO NOTHING",
            (doc_id, title, dataset, source_url, _CIVIX_LICENCE, licence_layers, 0, licence, fetched_at),
        )
        shared = conn.execute(
            "SELECT dataset, source_url, upstream_license, fetched_at FROM source_provenance WHERE doc_id = ?",
            (doc_id,),
        ).fetchone()
        if tuple(shared) != (dataset, source_url, _CIVIX_LICENCE, fetched_at):
            raise ValueError("Existing provenance does not match this BC Laws copy.")
    return _base_result("LOCKED", "BC Laws text was sealed in the matter.",
                        document={**locked, "required_notice": BC_KPL_STATEMENT},
                        provenance={"doc_id": doc_id, "civix_index_id": ids[0], "civix_document_id": ids[1],
                                    "title": title, "source_url": source_url, "licence": licence,
                                    "fetched_at": fetched_at})


_SR3_LOAD_SEED_SOURCES = load_seed_sources


def _read_correction_entries(path):
    """Read the corrections as successive JSON arrays in append order."""
    decoder = json.JSONDecoder()
    text = path.read_text(encoding="utf-8").lstrip()
    if not text:
        raise ValueError("The corrections seed must contain a JSON list of source entries.")
    entries = []
    while text:
        block, end = decoder.raw_decode(text)
        if not isinstance(block, list):
            raise ValueError("Each corrections block must contain a JSON list of source entries.")
        entries.extend(block)
        text = text[end:].lstrip()
    return entries


@_with_recorded_vaults
@_masked_registry_call
def _load_correction_entries(db_path, path, written_by):
    writer = _required_text(_without_stored_key(written_by), "written_by")
    try:
        entries = _read_correction_entries(path)
    except (OSError, ValueError) as exc:
        raise ValueError("seed_path must point to readable JSON corrections") from exc
    checked = [_checked_entry(entry) for entry in entries]
    with closing(_open_registry(db_path)) as conn, conn:
        conn.execute("BEGIN IMMEDIATE")
        return {entry["source_id"]: _register_source_version(conn, entry, writer) for entry in checked}


def load_seed_sources(db_path, seed_path, written_by, *, vault_dir=None):
    """Register seed versions. The SR-3 corrections file supports appended JSON arrays."""
    try:
        path = Path(seed_path)
    except TypeError:
        path = None
    if path is not None and path.name == _SOURCE_CORRECTIONS.name:
        return _load_correction_entries(db_path, path, written_by, vault_dir=vault_dir)
    return _SR3_LOAD_SEED_SOURCES(db_path, seed_path, written_by, vault_dir=vault_dir)


def _bundled_source_entries(*paths):
    entries = {}
    for path in paths:
        source_list = (_read_correction_entries(path) if path.name == _SOURCE_CORRECTIONS.name
                       else json.loads(path.read_text(encoding="utf-8")))
        entries.update((entry["source_id"], entry) for entry in source_list)
    return entries


# Batch SR-4: clean copy and source setup.
import hashlib
import io
import shutil
import tempfile
import time
import zipfile


_CANLII_CORRECTIONS = _SOURCE_CORRECTIONS.with_name("uclrcde_sources_seed_corrections_2026-11-29b.json")
_SR3_LOAD_SOURCES = load_seed_sources
_SR3_REDACTOR = _registry_redactor


def _seed_paths(path):
    if path.name == _SOURCE_CORRECTIONS.name:
        companion = path.with_name(_CANLII_CORRECTIONS.name)
        if companion.exists():
            return path, companion
    return (path,)


def _seed_entries(paths):
    for path in paths:
        entries = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(entries, list):
            raise ValueError("The seed must contain a JSON list of source entries.")
        yield from entries


@_with_recorded_vaults
@_masked_registry_call
def _load_split_corrections(db_path, paths, written_by):
    writer = _required_text(_without_stored_key(written_by), "written_by")
    try:
        entries = list(_seed_entries(paths))
    except (OSError, ValueError):
        raise ValueError("seed_path must point to readable JSON corrections.") from None
    checked = [_checked_entry(entry) for entry in entries]
    with closing(_open_registry(db_path)) as conn, conn:
        conn.execute("BEGIN IMMEDIATE")
        return {entry["source_id"]: _register_source_version(conn, entry, writer) for entry in checked}


def load_seed_sources(db_path, seed_path, written_by, *, vault_dir=None):
    """Register a seed. Loading the first corrections file also applies its companion when present."""
    try:
        paths = _seed_paths(Path(seed_path))
    except TypeError:
        paths = ()
    if len(paths) == 2:
        return _load_split_corrections(db_path, paths, written_by, vault_dir=vault_dir)
    return _SR3_LOAD_SOURCES(db_path, seed_path, written_by, vault_dir=vault_dir)


def _bundled_source_entries(*paths):
    actual = dict.fromkeys(item for path in paths for item in _seed_paths(path))
    return {entry["source_id"]: entry for entry in _seed_entries(actual)}


def _retired_source_vaults(db_path):
    if db_path is None:
        return ()
    database = Path(db_path).resolve()
    if not database.is_file():
        return ()
    with closing(sqlite3.connect(database.as_uri() + "?mode=ro", uri=True)) as conn:
        if not _vault_table_exists(conn, "source_key_vault_retirements"):
            return ()
        rows = conn.execute("SELECT vault_path FROM source_key_vault_retirements ORDER BY retired_at, vault_path")
        return tuple(Path(row[0]) for row in rows)


def _read_key_for_masking(filename, directory=None):
    if not hasattr(os, "O_NOFOLLOW"):
        return None
    try:
        descriptor = os.open(filename, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=directory)
        with os.fdopen(descriptor, "rb") as handle:
            if stat.S_ISREG(os.fstat(handle.fileno()).st_mode):
                raw = handle.read(4 * _KEY_LIMIT + 1)
                if len(raw) <= 4 * _KEY_LIMIT:
                    return _validated_key(raw.decode("utf-8"))
    except (OSError, ValueError):
        return None
    return None


def _readable_vault_keys(vault):
    """Collect readable keys for redaction, including keys with unsafe file modes."""
    if not hasattr(os, "O_NOFOLLOW"):
        return set()
    flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
    try:
        if not vault.is_absolute() or vault.is_relative_to(_REPOSITORY) or vault.resolve() != vault:
            return set()
        root = os.open(vault, flags)
        try:
            directory = os.open("keys", flags, dir_fd=root)
        finally:
            os.close(root)
        try:
            keys = {_read_key_for_masking(name, directory) for name in os.listdir(directory)
                    if name.endswith(".key")}
            keys.discard(None)
            return keys
        finally:
            os.close(directory)
    except (OSError, ValueError, RuntimeError):
        return set()


def _registry_redactor(extra=()):
    keys = set(extra)
    for vault in _retired_source_vaults(_REDACTION_DB.get()):
        keys.update(_readable_vault_keys(vault))
    return _SR3_REDACTOR(keys)


@_mask_errors
def mask_secrets(text, vault_dir):
    """Mask every readable key from the given vault, including files with unsafe modes."""
    if not isinstance(text, str):
        raise ValueError("text must be a string.")
    return _redactor(_readable_vault_keys(_vault_path(vault_dir)))(text)


_KEY_LIKE_TEXT = re.compile(
    r"(?i)\b(?:[a-z0-9]+[_-])*(?:key|token|secret)(?:[\"']?[ \t]*[:=][ \t]*|[ \t]+)"
    r"[\"']?([a-z0-9+/_-]{24,}={0,2})(?![a-z0-9+/_=-])"
)
_DATABASE_NAME = re.compile(r"\.(?:db3?|sqlite3?)(?:-wal|-shm|-journal)?$", re.I)
_SQLITE_HEADER = b"SQLite format 3\x00"
# Exact (relative path, value SHA-256, reason) entries exempt only known synthetic matches.
_SECRET_SCAN_EXCEPTIONS = (
    ("code/test_uclrcde_source_registry.py", "4b92d335187efae3775406aff8f2d3b8569bc25bd3ab85c45a5b01c3da1da6cb",
     "Made-up SR-2 key for local vault tests."),
    ("code/test_uclrcde_source_registry.py", "beab5c1fd3676a4cd5bef83792ba34592714d72d13fad6a8b7720119995457cc",
     "Made-up SR-2 key for the fresh-process vault test."),
    ("code/test_uclrcde_source_registry.py", "2088daf76f9cbe3284d613172c67282fcb6025159a692c0c21ed6663a2684477",
     "Made-up SR-2 key for the retirement test."),
    ("code/test_uclrcde_source_registry.py", "2fb5a1f8788f79276dbeafc0711a141063d11a8f203a5e8499497641fcbcfffb",
     "Base64-shaped part of the made-up SR-3 query-encoding key."),
)
_STAGED_COPY_KEYS = ContextVar("staged_copy_keys", default=())


def _scan_key_values(vault_dir):
    with _VAULTS_LOCK:
        vaults = set(_VAULTS)
        registries = tuple(_OPENED_REGISTRIES)
    if vault_dir is not None:
        vaults.add(_vault_path(vault_dir))
    for db_path in registries:
        try:
            vaults.update(_recorded_vaults(db_path))
            vaults.update(_retired_source_vaults(db_path))
        except (OSError, ValueError, sqlite3.Error):
            continue
    keys = set(_STAGED_COPY_KEYS.get())
    for vault in vaults:
        keys.update(_readable_vault_keys(vault))
    return keys


def _secret_file_kind(path):
    name = path.name.lower()
    if name.endswith(".key"):
        return "key_file"
    if name.endswith((".check", ".check.json")):
        return "key_check_file"
    if _DATABASE_NAME.search(name):
        return "database_file"
    return None


def _open_regular_file(path):
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
    handle = os.fdopen(os.open(path, flags), "rb")
    if not stat.S_ISREG(os.fstat(handle.fileno()).st_mode):
        handle.close()
        raise OSError("A regular file is required.")
    return handle


def scan_for_secrets(root_dir, vault_dir):
    """Return masked file and line hits for stored keys, likely keys and private file types."""
    try:
        root = Path(root_dir).resolve()
    except (TypeError, ValueError, OSError, RuntimeError):
        raise ValueError("root_dir must name a readable folder.") from None
    if not root.is_dir():
        raise ValueError("root_dir must name a readable folder.")
    keys = _scan_key_values(vault_dir)
    mask = _redactor(keys)
    exceptions = {(file, digest) for file, digest, _reason in _SECRET_SCAN_EXCEPTIONS}
    hits = []

    def check_line(relative, line_number, line, report):
        stored = {key for key in keys if key in line}
        for key in sorted(stored):
            report("stored_key", mask(key), line_number)
        for match in _KEY_LIKE_TEXT.finditer(line):
            value = match[1]
            if not any(key in value for key in stored) and (relative, core._sha256_text(value)) not in exceptions:
                report("key_like", mask(_masked_key(value)), line_number)

    def unreadable(error):
        file = Path(error.filename).relative_to(root).as_posix()
        hits.append({"file": mask(file), "line": 1, "kind": "unreadable", "masked": "[unreadable]"})

    for base, dirs, files in os.walk(root, onerror=unreadable):
        for name in sorted(dirs + files):
            path = Path(base) / name
            relative = path.relative_to(root).as_posix()
            filename = _KEY_LIKE_TEXT.sub(lambda match: match[0].replace(match[1], _masked_key(match[1])), mask(relative))

            def report(kind, value, line=1):
                hits.append({"file": filename, "line": line, "kind": kind, "masked": value})

            if path.is_symlink():
                report("symbolic_link", "[symbolic link]")
                continue
            if name in dirs:
                continue
            check_line(relative, 1, relative, report)
            kind = _secret_file_kind(path)
            if kind:
                report(kind, "[private file]")
            try:
                with _open_regular_file(path) as handle:
                    prefix = handle.peek(16)
                    if prefix.startswith(_SQLITE_HEADER) and kind != "database_file":
                        report("database_file", "[SQLite database]")
                    if prefix.startswith((b"\xff\xfe", b"\xfe\xff")):
                        lines = io.TextIOWrapper(handle, encoding="utf-16", errors="replace")
                    else:
                        lines = (line.decode("utf-8", errors="replace") for line in handle)
                    for number, line in enumerate(lines, 1):
                        check_line(relative, number, line, report)
            except OSError:
                report("unreadable", "[unreadable]")
    return sorted(hits, key=lambda hit: (hit["file"], hit["line"], hit["kind"], hit["masked"]))


_CLEAN_COPY_PRIVATE_DIRS = frozenset({
    ".git", "__pycache__", "backups", "case_files", "case-files", "casefiles", "cases", "data",
    "keys", "logs", "plan", "private", "state", "vault", "vaults",
})
_CLEAN_COPY_UI_TYPES = frozenset({".css", ".html", ".js", ".svg", ".webmanifest"})
_CLEAN_COPY_SETUP = """# Set up UCLRCDE

Use Python 3.11 or newer. Open a terminal in `code/` and run the following
command. This example keeps the registry and its key vault outside the program folder.

```sh
python3 -B -c 'from pathlib import Path; from uclrcde_ui import run_legal_server; run_legal_server({"db_path": Path.home() / "uclrcde-device" / "sources.db", "ui_dir": "../ui"})'
```

Open `http://127.0.0.1:8530` in your browser. The Sources and free keys page
lists what works without a key, and links to any provider's sign-up page.
You can open the Legal workspace directly from that screen.

The shipped registry uses `code/uclrcde_sources_seed.json` and both corrections
files in `code/`. To check this copy, run any `python3 -B test_*.py` file by its
exact filename from `code/`.

This is procedural legal information, not legal advice.
"""


def _clean_copy_members(repo):
    seed_names = {_SOURCE_SEED.name, _SOURCE_CORRECTIONS.name, _CANLII_CORRECTIONS.name}
    required = {"README.md", "AGENTS.md", "ui/keys.html", "ui/keys.js", *("code/" + name for name in seed_names)}
    names = {"AGENTS.md", "README.md"}

    def fail(error):
        raise error

    for area in ("code", "ui"):
        folder = repo / area
        if folder.is_symlink() or not folder.is_dir():
            raise ValueError("The program folder needs regular code and ui directories.")
        for base, dirs, files in os.walk(folder, onerror=fail):
            dirs[:] = sorted(name for name in dirs if name.lower() not in _CLEAN_COPY_PRIVATE_DIRS)
            if any((Path(base) / name).is_symlink() for name in dirs):
                raise ValueError("A program directory is a symbolic link.")
            for name in files:
                path = Path(base) / name
                if _secret_file_kind(path):
                    continue
                if (area == "code" and (path.suffix == ".py" or name in seed_names)
                        or area == "ui" and path.suffix in _CLEAN_COPY_UI_TYPES):
                    names.add(path.relative_to(repo).as_posix())
    if not required <= names:
        raise ValueError("The program folder is missing a required clean-copy file.")
    paths = [repo / name for name in sorted(names)]
    if any(path.is_symlink() or not path.is_file() for path in paths):
        raise ValueError("A clean-copy member is missing or is a symbolic link.")
    return paths


def build_clean_copy(repo_dir, out_zip):
    """Stage, scan and publish the clean ZIP. Return its file list and SHA-256 on success."""
    try:
        repo = Path(repo_dir).resolve()
        target = Path(out_zip).absolute()
        if target.suffix.lower() != ".zip" or not target.parent.is_dir():
            raise ValueError("out_zip must name a ZIP in an existing output folder.")
        if target.exists() or target.is_symlink():
            raise ValueError("The output ZIP path is already in use.")
        members = _clean_copy_members(repo)
    except (TypeError, ValueError, OSError, RuntimeError):
        return _base_result("REFUSED", "Choose a complete program folder and an unused ZIP path.")

    try:
        keys = {_read_key_for_masking(path) for path in repo.rglob("*.key") if path.is_file() and not path.is_symlink()}
        keys.discard(None)
        with tempfile.TemporaryDirectory(prefix="uclrcde-copy-", dir=target.parent) as temporary:
            stage = Path(temporary) / "stage"
            for path in members:
                copy = stage / path.relative_to(repo)
                copy.parent.mkdir(parents=True, exist_ok=True)
                with _open_regular_file(path) as source, copy.open("xb") as staged:
                    shutil.copyfileobj(source, staged)
            shutil.copyfile(stage / "code" / _SOURCE_SEED.name, stage / _SOURCE_SEED.name)
            (stage / "SETUP.md").write_text(_CLEAN_COPY_SETUP, encoding="utf-8")
            scope = _STAGED_COPY_KEYS.set(keys)
            try:
                hits = scan_for_secrets(stage, None)
            finally:
                _STAGED_COPY_KEYS.reset(scope)
            if hits:
                return _base_result("REFUSED", "The staged copy contains files or values that cannot be shared.", hits=hits)

            names = sorted(path.relative_to(stage).as_posix() for path in stage.rglob("*") if path.is_file())
            archive = Path(temporary) / "copy.zip"
            with zipfile.ZipFile(archive, "w", compression=zipfile.ZIP_DEFLATED) as bundle:
                for name in names:
                    bundle.write(stage / name, arcname=name)
            with archive.open("rb") as handle:
                digest = hashlib.file_digest(handle, "sha256").hexdigest()
            os.link(archive, target)
    except (OSError, RuntimeError, ValueError, zipfile.BadZipFile):
        return _base_result("REFUSED", "The clean ZIP could not be staged, checked and written.")
    return _base_result("OK", "The clean ZIP is ready.", files=names, sha256=digest)


_SOURCE_STATUS_WORDS = {
    "READY": "Ready", "NEEDS_KEY": "Needs your free key", "LINK_OUT_ONLY": "Link only",
}
_VAULT_RETIREMENT_WARNING = (
    "The old key may still show in exports if the engine can no longer read it for masking. "
    "Replace that key with the provider before using a new vault folder."
)


def _default_source_vault(db_path):
    directory = Path(db_path).resolve().parent / "source-vault"
    if directory.is_relative_to(_REPOSITORY):
        directory = Path.home() / "uclrcde-device" / "source-vault"
    return directory


def _seed_new_source_registry(db_path):
    with closing(_open_registry(db_path)) as conn, conn:
        conn.execute("BEGIN IMMEDIATE")
        if conn.execute("SELECT 1 FROM source_registry LIMIT 1").fetchone() is None:
            paths = (_SOURCE_SEED, _SOURCE_CORRECTIONS, _CANLII_CORRECTIONS)
            for entry in _seed_entries(paths):
                _register_source_version(conn, _checked_entry(entry), "UCLRCDE bundled seed")


@_with_recorded_vaults
@_mask_errors
def first_run_state(db_path, vault_dir, today):
    """Report keyless routes, source and key status, and the next setup step."""
    _parse_date(today, "today")
    vault = _vault_path(vault_dir if vault_dir is not None else _default_source_vault(db_path))
    _seed_new_source_registry(db_path)
    if vault in _retired_source_vaults(db_path):
        raise ValueError("Choose a new vault folder for a replacement key.")

    routes = {}
    for need in _ROUTE_SOURCES:
        choices = best_available_route(db_path, None, need, today)["routes"]
        routes[need] = [route for route in choices if route["status"] == "LINK_OUT_ONLY"
                        or (route["status"] == "READY" and not route["needs_key"])]
    entries = _registry_entries(db_path)
    steps = key_setup_steps(db_path, vault)["sources"]
    sources = []
    with _keys_directory(vault) as directory:
        for entry in entries:
            source_id = entry["source_id"]
            source = {field: entry[field] for field in ("source_id", "name", "cost_text", "needs_key", "key_signup_url")}
            status = device_source_status(db_path, vault, source_id, today)
            source.update(status=status["status"], status_text=_SOURCE_STATUS_WORDS.get(status["status"], "Not checked yet"),
                          reason=status["reason"], key_stored=False)
            if entry["needs_key"]:
                key, identity = _read_source_key(directory, _key_filename(source_id))
                checked_at, result = _last_key_check(directory, source_id, identity)
                source.update(key_stored=key is not None, masked_key=_masked_key(key) if key is not None else None,
                              last_checked_at=checked_at, last_result=result)
            sources.append(source)
    first_run = not any(source["key_stored"] for source in sources)
    step = ("Start with a source that needs no key. Use a provider's sign-up link when you want more sources."
            if first_run else "Check a saved key or open the legal workspace.")
    return _base_result("OK", "Source setup is available.", first_run=first_run, keyless_routes=routes,
                        free_keys=steps, sources=sources, next_step=step, notice=core.LEGAL_INFORMATION_NOTICE)


def _source_screen_vault(db_path, configured):
    retired = _retired_source_vaults(db_path)
    active = _recorded_vaults(db_path)
    for vault in active:
        try:
            _recorded_vault_keys(vault)
        except ValueError:
            return vault, "UNAVAILABLE"
    if configured is None and active:
        return sorted(active)[0], "ACTIVE"
    base = _unavailable_vault_path(configured) if configured is not None else _default_source_vault(db_path)
    vault = _vault_path(base) if base not in retired else base
    if vault not in retired:
        return vault, "NEW_FOLDER" if retired and vault not in active else "ACTIVE"
    # Use the first replacement that has not itself been retired. Its selection survives a restart.
    for number in range(2, len(retired) + 3):
        candidate = base.with_name(f"{base.name}-{number}")
        if candidate not in retired:
            candidate = _vault_path(candidate)
            if candidate not in retired:
                return candidate, "ACTIVE" if candidate in active else "NEW_FOLDER"
    raise ValueError("A replacement vault folder could not be selected.")


def _source_screen_state(db_path, vault, vault_state):
    mask = _redactor(_scan_key_values(None) | _readable_vault_keys(vault))
    location = {"state": vault_state, "folder": mask(str(vault))}
    if vault_state == "UNAVAILABLE":
        return _base_result("VAULT_UNAVAILABLE", "The saved vault could not be read.", first_run=True,
                            vault={**location, "retirement_warning": _VAULT_RETIREMENT_WARNING})
    result = first_run_state(db_path, vault, datetime.now(timezone.utc).date().isoformat())
    return {**result, "vault": location}


def _source_screen_action(config, method, resource, query, body):
    """Handle source setup after the existing local server has validated the request."""
    if query or (resource == "sources" and method == "POST"):
        return 400, _base_result("REFUSED", "Use the source setup form to make this request.")
    db_path = config["db_path"]
    try:
        vault, vault_state = _source_screen_vault(db_path, config.get("vault_dir"))
        if method == "GET":
            return 200, _source_screen_state(db_path, vault, vault_state)
        action = body.get("action")
        if action == "retire":
            if set(body) != {"action", "confirmed"} or body["confirmed"] is not True or vault_state != "UNAVAILABLE":
                return 400, _base_result("REFUSED", "Review the vault retirement warning and confirm the retirement.")
            retired = forget_source_vault(db_path, vault, True)
            next_vault, next_state = _source_screen_vault(db_path, config.get("vault_dir"))
            return 200, {**retired, "setup": _source_screen_state(db_path, next_vault, next_state)}

        if vault_state == "UNAVAILABLE":
            return 409, _base_result("REFUSED", "Restore the saved vault or confirm its retirement.")
        fields = {"action", "source_id", "key_text"} if action == "store" else {"action", "source_id"}
        if action not in ("store", "check") or set(body) != fields or not _valid_source_id(body.get("source_id")):
            return 400, _base_result("REFUSED", "Choose a registered source and a valid key action.")
        _seed_new_source_registry(db_path)
        source_id = body["source_id"]
        entry = next((item for item in _registry_entries(db_path) if item["source_id"] == source_id), None)
        if entry is None or not entry["needs_key"]:
            return 400, _base_result("REFUSED", "Choose a source that uses a key.")
        if action == "store":
            return 200, store_source_key(vault, source_id, body["key_text"], db_path=db_path)
        url = entry["base_url"]
        if urlsplit(url).hostname == "127.0.0.1":
            url = "http" + url[5:]
        if source_id == "canlii":
            return 200, check_canlii_key(db_path, vault, url, time.time, time.sleep)
        return 200, check_source_key(db_path, vault, source_id, url, time.time, time.sleep)
    except (TypeError, ValueError, RuntimeError, OSError, sqlite3.Error):
        return 400, _base_result("REFUSED", "Source setup could not use this registry, vault or key. Check the local setup.")


# SR-4-02 follow-up for clean copies built after a restart.
_SR4_SCAN_KEY_VALUES = _scan_key_values
_SR4_BUILD_CLEAN_COPY = build_clean_copy
_USE_OPEN_REGISTRY = object()


def _scan_key_values(vault_dir):
    keys = _SR4_SCAN_KEY_VALUES(vault_dir)
    database = _REDACTION_DB.get()
    if database is not None:
        if not Path(database).is_file():
            raise ValueError("The source registry database is unavailable.")
        for vault in _recorded_vaults(database):
            keys.update(_recorded_vault_keys(vault))
        for vault in _retired_source_vaults(database):
            keys.update(_readable_vault_keys(vault))
    return keys


def build_clean_copy(repo_dir, out_zip, *, db_path=_USE_OPEN_REGISTRY):
    """Build a clean ZIP using the source registry at db_path or the sole open registry.

    Pass db_path=None for a standalone program that has no device registry.
    An unknown or unreadable registry context prevents publishing the ZIP.
    """
    try:
        if db_path is _USE_OPEN_REGISTRY:
            db_path = _default_key_registry()
            if db_path is None:
                return _base_result("REFUSED", "Pass db_path for the source registry, or pass db_path=None "
                                    "for a standalone program without a registry.")
        database = None if db_path is None else Path(db_path).resolve(strict=True)
        scope = _REDACTION_DB.set(database)
        try:
            return _SR4_BUILD_CLEAN_COPY(repo_dir, out_zip)
        finally:
            _REDACTION_DB.reset(scope)
    except (OSError, RuntimeError, TypeError, ValueError, sqlite3.Error):
        return _base_result("REFUSED", "Pass a readable db_path for the source registry.")


_program_members = _clean_copy_members


def _clean_copy_members(repo: Path) -> list[Path]:
    """Inputs: program root. Outputs: program files including the Ask guide. Errors: unsafe or missing guide."""
    members = _program_members(repo)
    guide = repo / "code" / "local-review" / "SKILL.md"
    if (repo / "ui" / "app2.html").is_file():
        if guide.parent.is_symlink() or guide.is_symlink() or not guide.is_file():
            raise ValueError("The local Ask guide must be a regular file.")
        members.append(guide)
    return members


# ---------------------------------------------------------------- B25 job 6 (apccs #602, step 6)
# Existing bytes above are unchanged. Three places in this module opened the
# database file directly with sqlite3 in read-only mode, which can never open
# a SQLCipher vault. They now go through the one opener in uclrcde_core,
# which uses the vault (with the passphrase remembered for this process)
# when the file is encrypted and a plain connection when it is not.

def _b25_open_registry_db(db_path):
    """Open the registry database through the one core opener.

    Inputs: a database path. Outputs: an open connection (read queries only
    are run on it by the callers below). Errors: ValueError in plain words
    when an encrypted database has no remembered passphrase."""
    return open_uclrcde_db(db_path)


def _recorded_vaults(db_path):
    if db_path is None:
        return ()
    try:
        database = Path(db_path).resolve()
        if not database.is_file():
            return ()
        with closing(_b25_open_registry_db(db_path)) as conn:
            if not _vault_table_exists(conn, "source_key_vaults"):
                return ()
            query = "SELECT vault_path FROM source_key_vaults AS saved"
            if _vault_table_exists(conn, "source_key_vault_retirements"):
                query += (
                    " WHERE NOT EXISTS (SELECT 1 FROM source_key_vault_retirements AS retired"
                    " WHERE retired.vault_path = saved.vault_path)"
                )
            return tuple(Path(row[0]) for row in conn.execute(query))
    except (OSError, RuntimeError, TypeError, ValueError, sqlite3.Error):
        raise ValueError("The registry's saved vault paths could not be read.") from None


def _retired_source_vaults(db_path):
    if db_path is None:
        return ()
    database = Path(db_path).resolve()
    if not database.is_file():
        return ()
    with closing(_b25_open_registry_db(db_path)) as conn:
        if not _vault_table_exists(conn, "source_key_vault_retirements"):
            return ()
        rows = conn.execute("SELECT vault_path FROM source_key_vault_retirements ORDER BY retired_at, vault_path")
        return tuple(Path(row[0]) for row in rows)
