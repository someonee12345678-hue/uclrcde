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
