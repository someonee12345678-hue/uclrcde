"""Privacy-gated, suggestion-only Gate 3 decisions for UCLRCDE.

This standalone module uses Python's standard library and UCLRCDE's own
legal-information notice. It does not import APCCS or contact a provider
unless a caller explicitly requests a decision.
"""

from __future__ import annotations

import hashlib
import ipaddress
import json
import os
import re
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from enum import Enum
from pathlib import Path
from typing import Any

try:
    from uclrcde_core import LEGAL_INFORMATION_NOTICE
except ImportError:  # Support importing as code.uclrcde_decisions from repo root.
    from code.uclrcde_core import LEGAL_INFORMATION_NOTICE


class DecisionDataClass(str, Enum):
    MADE_UP = "MADE_UP"
    PUBLIC_LAW = "PUBLIC_LAW"
    CASE_FILE = "CASE_FILE"


MADE_UP = DecisionDataClass.MADE_UP
PUBLIC_LAW = DecisionDataClass.PUBLIC_LAW
CASE_FILE = DecisionDataClass.CASE_FILE


class CaseFileForbiddenError(ValueError):
    """Raised when case-file data is about to leave the device."""


GATE3_TAGS = (
    "RESOLVED",
    "UNRESOLVED",
    "ONGOING",
    "UNKNOWN",
    "SUPPORTING",
    "SCAFFOLDING",
)
_TAG_DESCRIPTIONS = {
    "RESOLVED": "The point appears addressed by the cited material.",
    "UNRESOLVED": "The point appears unanswered by the cited material.",
    "ONGOING": "The point appears to describe an active process or issue.",
    "UNKNOWN": "The cited material does not establish the point's state.",
    "SUPPORTING": "The cited material appears to support another point.",
    "SCAFFOLDING": "The cited material appears to provide background context.",
}
_ALLOWED_PROVIDERS = frozenset({"systemone_http", "gradio_space"})
_EMAIL_RE = re.compile(r"(?i)\b[A-Z0-9._%+-]+@[A-Z0-9.-]+\.[A-Z]{2,}\b")
_PHONE_RE = re.compile(r"(?<!\w)(?:\+?\d[\d ().-]{7,}\d)(?!\w)")
_ADDRESS_RE = re.compile(
    r"(?i)\b\d{1,6}\s+[A-Z0-9.'-]+(?:\s+[A-Z0-9.'-]+){0,5}\s+"
    r"(?:Street|St\.?|Avenue|Ave\.?|Road|Rd\.?|Boulevard|Blvd\.?|"
    r"Drive|Dr\.?|Lane|Ln\.?|Court|Ct\.?|Crescent|Way|Terrace|Place|Pl\.?)\b"
)
_UNIX_PATH_RE = re.compile(r"(?<![A-Za-z0-9])/(?:[^\s<>\"']+/)*[^\s<>\"']*")
_WINDOWS_PATH_RE = re.compile(r"(?i)\b[A-Z]:\\(?:[^\s<>\"']+\\)*[^\s<>\"']*")


def _data_class(value: Any) -> DecisionDataClass:
    if isinstance(value, DecisionDataClass):
        return value
    if isinstance(value, str):
        try:
            return DecisionDataClass(value.strip().upper())
        except ValueError:
            pass
    raise ValueError("data_class must be MADE_UP, PUBLIC_LAW, or CASE_FILE")


def check_remote_decision_allowed(data_class: Any, settings: dict | None = None) -> bool:
    """Return whether this data class may be sent to an off-device provider."""
    kind = _data_class(data_class)
    if kind is CASE_FILE:
        return False
    return isinstance(settings, dict) and settings.get("remote_decisions_enabled") is True


def _clean_text(value: Any, field: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{field} must be a non-empty string")
    cleaned = value
    for pattern in (_EMAIL_RE, _PHONE_RE, _ADDRESS_RE, _WINDOWS_PATH_RE, _UNIX_PATH_RE):
        cleaned = pattern.sub("[REDACTED]", cleaned)
    if not cleaned.strip() or cleaned.strip() == "[REDACTED]":
        raise ValueError(f"{field} contains no usable text after privacy scrubbing")
    return cleaned.strip()


def _sha256(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def _safe_url(endpoint: str) -> urllib.parse.SplitResult:
    if not isinstance(endpoint, str) or not endpoint.strip():
        raise ValueError("endpoint must be a non-empty URL")
    parsed = urllib.parse.urlsplit(endpoint.strip())
    if parsed.scheme not in {"http", "https"} or not parsed.hostname:
        raise ValueError("endpoint must be an absolute HTTP or HTTPS URL")
    if parsed.username or parsed.password or parsed.fragment:
        raise ValueError("endpoint must not contain credentials or a fragment")
    try:
        parsed.port
    except ValueError as exc:
        raise ValueError("endpoint has an invalid port") from exc
    return parsed


def _is_loopback(parsed: urllib.parse.SplitResult) -> bool:
    host = (parsed.hostname or "").lower().rstrip(".")
    if host == "localhost":
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def _check_endpoint_access(endpoint: str, data_class: Any, settings: dict | None) -> urllib.parse.SplitResult:
    parsed = _safe_url(endpoint)
    if _is_loopback(parsed):
        return parsed
    kind = _data_class(data_class)
    if kind is CASE_FILE:
        raise CaseFileForbiddenError("CASE_FILE data cannot be sent to an off-device provider")
    if not check_remote_decision_allowed(kind, settings):
        raise PermissionError("Remote decisions are disabled for this data class")
    return parsed


def build_gate3_tag_request(point_text: str, quote: str, page: str, data_class: Any) -> dict:
    """Build one six-choice request using only the supplied, verified quote."""
    kind = _data_class(data_class)
    if not isinstance(point_text, str) or not isinstance(quote, str):
        raise ValueError("point_text and quote must be non-empty strings")
    point = _clean_text(point_text, "point_text")
    quoted = _clean_text(quote, "quote")
    if quote not in point_text:
        raise ValueError("quote must appear verbatim inside point_text")
    if not isinstance(page, str) or not page.strip():
        raise ValueError("page must be a non-empty page reference from Gate 2 search")
    choices = [
        {
            "tag": tag,
            "description": _TAG_DESCRIPTIONS[tag],
            "draft_status": "Draft description; pending owner confirmation.",
        }
        for tag in GATE3_TAGS
    ]
    return {
        "question": "Choose exactly one Gate 3 tag. Do not add or apply a tag.",
        "point_text": point,
        "quote": quoted,
        "page": page.strip(),
        "data_class": kind.value,
        "choices": choices,
        "response_format": {"tag": "one listed tag", "probability": "number from 0 to 1"},
    }


def _append_decision_log(
    *,
    data_class: Any,
    point_text: str,
    quote: str,
    provider: str,
    sent_off_device: bool,
    status: str,
    path: str | os.PathLike | None = None,
) -> dict:
    kind = _data_class(data_class)
    if kind is CASE_FILE and sent_off_device:
        raise CaseFileForbiddenError("CASE_FILE decision log cannot record an off-device send")
    if path is None:
        root = Path(os.environ.get("UCLRCDE_DATA_ROOT", Path(__file__).resolve().parents[1] / "state"))
        path = root / "uclrcde_decision_ledger.jsonl"
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    entry = {
        "timestamp": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "data_class": kind.value,
        "point_sha256": _sha256(point_text),
        "quote_sha256": _sha256(quote),
        "question_sha256": _sha256("Choose exactly one Gate 3 tag. " + point_text + " " + quote),
        "provider": str(provider),
        "sent_off_device": bool(sent_off_device),
        "status": str(status),
    }
    with target.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(entry, sort_keys=True, separators=(",", ":")) + "\n")
    return entry


def audit_decision_log(path: str | os.PathLike) -> dict:
    """Count entries that claim CASE_FILE data was sent off-device."""
    target = Path(path)
    count = 0
    entries = 0
    if target.exists():
        with target.open("r", encoding="utf-8") as handle:
            for line_number, line in enumerate(handle, 1):
                if not line.strip():
                    continue
                try:
                    entry = json.loads(line)
                except json.JSONDecodeError as exc:
                    raise ValueError(f"decision log line {line_number} is not valid JSON") from exc
                if not isinstance(entry, dict):
                    raise ValueError(f"decision log line {line_number} must be a JSON object")
                entries += 1
                if entry.get("data_class") == CASE_FILE.value and entry.get("sent_off_device") is True:
                    count += 1
    return {"entries": entries, "case_file_off_device_count": count, "passed": count == 0}


def _read_json_response(response) -> Any:
    raw = response.read()
    try:
        return json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ValueError("provider returned invalid JSON") from exc


def systemone_http_request(
    endpoint: str,
    request: dict,
    *,
    data_class: Any = MADE_UP,
    settings: dict | None = None,
    timeout: float = 10.0,
) -> Any:
    """POST a JSON Gate 3 request to a System One HTTP endpoint."""
    parsed = _check_endpoint_access(endpoint, data_class, settings)
    if not isinstance(request, dict):
        raise ValueError("request must be a JSON object")
    body = json.dumps(request, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(
        urllib.parse.urlunsplit(parsed), data=body,
        headers={"Content-Type": "application/json", "Accept": "application/json"}, method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as response:
            return _read_json_response(response)
    except urllib.error.URLError as exc:
        raise ConnectionError("System One request failed") from exc


def _parse_gradio_event_stream(text: str) -> Any:
    event_name = None
    data_lines = []
    result = None
    for line in text.splitlines() + [""]:
        if line.startswith("event:"):
            event_name = line.partition(":")[2].strip()
        elif line.startswith("data:"):
            data_lines.append(line.partition(":")[2].lstrip())
        elif not line:
            if data_lines and event_name in {"complete", "completion", "message", None}:
                joined = "\n".join(data_lines)
                try:
                    result = json.loads(joined)
                except json.JSONDecodeError:
                    result = joined
                if event_name in {"complete", "completion"}:
                    return result
            event_name, data_lines = None, []
    if result is not None:
        return result
    raise ValueError("Gradio event stream did not contain a completion result")


def gradio_space_systemone_call(
    endpoint: str,
    request: dict,
    *,
    data_class: Any = MADE_UP,
    settings: dict | None = None,
    timeout: float = 15.0,
) -> Any:
    """Call a Gradio Space using POST /call/systemone, then GET its SSE stream."""
    parsed = _check_endpoint_access(endpoint, data_class, settings)
    if not isinstance(request, dict):
        raise ValueError("request must be a JSON object")
    base = urllib.parse.urlunsplit((parsed.scheme, parsed.netloc, parsed.path.rstrip("/"), "", ""))
    post_url = base + "/gradio_api/call/systemone"
    post = urllib.request.Request(
        post_url,
        data=json.dumps({"data": [request]}, ensure_ascii=False).encode("utf-8"),
        headers={"Content-Type": "application/json", "Accept": "application/json"}, method="POST",
    )
    try:
        with urllib.request.urlopen(post, timeout=timeout) as response:
            payload = _read_json_response(response)
        if not isinstance(payload, dict) or not isinstance(payload.get("event_id"), str):
            raise ValueError("Gradio did not return a valid event id")
        event_id = payload["event_id"]
        if not re.fullmatch(r"[A-Za-z0-9_-]{1,200}", event_id):
            raise ValueError("Gradio returned an unsafe event id")
        get_url = post_url + "/" + urllib.parse.quote(event_id, safe="")
        get_req = urllib.request.Request(get_url, headers={"Accept": "text/event-stream"}, method="GET")
        with urllib.request.urlopen(get_req, timeout=timeout) as response:
            stream = response.read().decode("utf-8")
        return _parse_gradio_event_stream(stream)
    except urllib.error.URLError as exc:
        raise ConnectionError("Gradio Space request failed") from exc


def _extract_result(payload: Any) -> dict:
    """Accept JSON objects or Gradio's one-element result list."""
    value = payload
    if isinstance(value, list) and len(value) == 1:
        value = value[0]
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except json.JSONDecodeError as exc:
            raise ValueError("provider result was not a JSON object") from exc
    if not isinstance(value, dict):
        raise ValueError("provider result must be a JSON object")
    return value


def suggest_gate3_tag(
    point_text: str,
    quote: str,
    page: str,
    data_class: Any,
    *,
    provider: str = "human_owner",
    endpoint: str | None = None,
    settings: dict | None = None,
    timeout: float = 15.0,
    ledger_path: str | os.PathLike | None = None,
) -> dict:
    """Return a tentative suggestion; it never applies a Gate 3 tag."""
    kind = _data_class(data_class)
    try:
        request_data = build_gate3_tag_request(point_text, quote, page, kind)
        point = request_data["point_text"]
        quoted = request_data["quote"]
    except (TypeError, ValueError) as exc:
        point = point_text if isinstance(point_text, str) else ""
        quoted = quote if isinstance(quote, str) else ""
        _append_decision_log(
            data_class=kind, point_text=point, quote=quoted, provider=str(provider),
            sent_off_device=False, status="refused", path=ledger_path,
        )
        return _empty_suggestion(str(provider), "Request refused: " + str(exc))

    if provider == "human_owner":
        _append_decision_log(
            data_class=kind, point_text=point, quote=quoted, provider=provider,
            sent_off_device=False, status="human_review_required", path=ledger_path,
        )
        return _empty_suggestion(provider, "Please choose a tag after checking the source and rules.")
    if provider not in _ALLOWED_PROVIDERS:
        _append_decision_log(
            data_class=kind, point_text=point, quote=quoted, provider=str(provider),
            sent_off_device=False, status="refused", path=ledger_path,
        )
        return _empty_suggestion(str(provider), "Provider refused: choose System One HTTP, a Gradio Space, or human_owner.")
    if not endpoint:
        _append_decision_log(
            data_class=kind, point_text=point, quote=quoted, provider=provider,
            sent_off_device=False, status="refused", path=ledger_path,
        )
        return _empty_suggestion(provider, "Provider refused: an endpoint URL is required.")

    remote = False
    try:
        parsed = _check_endpoint_access(endpoint, kind, settings)
        remote = not _is_loopback(parsed)
        if provider == "systemone_http":
            payload = systemone_http_request(
                endpoint, request_data, data_class=kind, settings=settings, timeout=timeout
            )
        else:
            payload = gradio_space_systemone_call(
                endpoint, request_data, data_class=kind, settings=settings, timeout=timeout
            )
        result = _extract_result(payload)
        tag = result.get("tag")
        probability = result.get("probability")
        confidence = result.get("confidence", probability)
        if tag not in GATE3_TAGS:
            raise ValueError("provider returned a tag outside the six confirmed choices")
        for field, number in (("probability", probability), ("confidence", confidence)):
            if isinstance(number, bool) or not isinstance(number, (int, float)) or not 0 <= number <= 1:
                raise ValueError(f"provider returned an invalid {field}")
        _append_decision_log(
            data_class=kind, point_text=point, quote=quoted, provider=provider,
            sent_off_device=remote, status="suggested", path=ledger_path,
        )
        return {
            "tag": tag,
            "probability": float(probability),
            "confidence": float(confidence),
            "quote": quoted,
            "page": request_data["page"],
            "provider": provider,
            "needs_person_confirmation": True,
            "notice": LEGAL_INFORMATION_NOTICE,
            "reason": "Suggestion only; a person must confirm against the source.",
        }
    except (CaseFileForbiddenError, PermissionError, ValueError, ConnectionError, OSError, TimeoutError) as exc:
        _append_decision_log(
            data_class=kind, point_text=point, quote=quoted, provider=provider,
            sent_off_device=remote, status="failed_or_refused", path=ledger_path,
        )
        return _empty_suggestion("human_owner", "Remote suggestion unavailable: " + str(exc))


def _empty_suggestion(provider: str, reason: str) -> dict:
    return {
        "tag": None,
        "probability": None,
        "confidence": None,
        "quote": None,
        "page": None,
        "provider": provider,
        "needs_person_confirmation": True,
        "notice": LEGAL_INFORMATION_NOTICE,
        "reason": reason,
    }


__all__ = [
    "DecisionDataClass", "MADE_UP", "PUBLIC_LAW", "CASE_FILE", "CaseFileForbiddenError",
    "GATE3_TAGS", "check_remote_decision_allowed", "build_gate3_tag_request",
    "systemone_http_request", "gradio_space_systemone_call", "suggest_gate3_tag",
    "audit_decision_log",
]
