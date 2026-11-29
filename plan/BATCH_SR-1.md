# Batch SR-1 for the builder (copied from apccs plan/QUEUE.md "## Slice 4 —", 2026-11-29)

Builder: Codex (ChatGPT), per apccs plan/WORK_ORDERS.md W20. This file holds the wording word for word; apccs plan/QUEUE.md on main is the source and wins if they ever differ. Build only SR-1 here.

## Slice 4 — live legal sources: one source registry, keys kept on the device, clean copy (Claude, architect wording, 2026-11-28; approved by the Owner 2026-11-29 08:01)

Why: every uclrcde batch that was worded (slices 1–3, UAF-1 to UAF-3) is built and merged; the last was UAF-3 (uclrcde #45, 25 Nov). The legal engine was idle because nothing new was worded. The Owner's order (28 Nov 15:08): "It should be generic so that you can produce a final clean copy of the program that's going to include keys or the ability to get keys." Approved with plan/HARVEST_2026-11-29.md (HV45, HV46 added to the seed below).

Builders: ChatGPT/Codex or DeepSeek (RULEBOOK 33), dispatched by work order W20. Target for every batch: `someonee12345678-hue/uclrcde`. New module `code/uclrcde_source_registry.py`; tests in new file `code/test_uclrcde_source_registry.py`, one class per batch (`UclrcdeBatchSR1Tests` … `UclrcdeBatchSR4Tests`), inserted before the final `if __name__ == "__main__":` block. The web page is `ui/keys.html`. Follow uclrcde AGENTS.md exactly: standard library only, no network except 127.0.0.1 in tests, append-only code, made-up data only, tests of normal use and bad input for every instruction, `python3 tools/run_all_tests.py` table in the PR. Build in order SR-1, SR-2, SR-3, SR-4; each needs the one before.

Existing code stays untouched: the A2AJ functions (`a2aj_search`, `fetch_and_lock_a2aj_document`, their gate and rate slot), the Justice Laws functions (`fetch_and_lock_federal_act`) and the BC Laws licence notice in `uclrcde_oracle.py`. The registry describes those sources; it does not replace their code. Reuse `_required_text`, `_base_result`, `_parse_date`, `_allowed_base_url` and `_reserve_request_slot` from `code/uclrcde_sources.py` by import; never copy or change them.

Facts used for seed entries come from Muse's reply MUSE_REPLY_TASK_2026-11-28_DESIGN_AND_LEGAL_SOURCES (official pages read 2026-11-28) and Claude's research of 2026-11-29. Anything not verified firsthand is stored with `verified: false` and shown that way.

Camoufox (HV19) is not part of uclrcde: it is a pip package, which AGENTS.md rule 5 forbids. A registry entry with access type `fetch` means "fetched by the builder's fetcher on GitHub Actions or the server", never by the phone engine.

### Batch SR-1: The source registry. Canary: `Canary check: S = R -> lighthouse`

- **SR-1-01 register_source(db_path, entry, written_by).** Store one source in a new table `source_registry` (append-only versions: a new version row per change, newest wins; never UPDATE or DELETE). Fields: `source_id` (lowercase letters, digits, hyphen), `name`, `owner`, `access` (one of `api`, `data_feed`, `link_out`, `fetch`), `base_url` (HTTPS only, no credentials, query or fragment; the same rule as `_allowed_base_url`), `needs_key` (bool), `key_signup_url` (HTTPS, required when `needs_key`), `cost_text`, `limit_per_day` and `limit_per_second` (whole numbers or null), `allowed_uses` (subset of `look_up`, `store_copy`, `show_public`), `bulk_allowed` (bool), `required_notice` (text or empty), `terms_url` (HTTPS), `terms_read_on` (ISO date), `verified` (bool), `checked_by`. Reject any missing or wrong-typed field with a plain message naming it. Return the stored version number.
- **SR-1-02 source_status(db_path, source_id, today).** Return one of `READY`, `NEEDS_KEY` (needs_key and no key stored, see SR-2), `TERMS_STALE` (terms read more than 180 days before `today`), `LINK_OUT_ONLY` (access is `link_out`), `NOT_VERIFIED` (verified is false), `UNKNOWN_SOURCE`, with a one-line reason a non-lawyer can read.
- **SR-1-03 gate_source_request(db_path, source_id, purpose, approved_by_person, today, clock, sleep).** One generic gate for new adapters: status must be `READY`; `purpose` must be in `allowed_uses`; a person must approve each request when the entry says so (default yes); reserve a rate slot from the entry's limits (same pattern as `_reserve_request_slot`); never allow a request flagged as bulk when `bulk_allowed` is false. Return `ALLOWED` with `would_send`, or the blocking reason. Every call writes one row to `source_request_log` (time, source_id, purpose, result, reason; never a key).
- **SR-1-04 load_seed_sources(db_path, seed_path, written_by).** Read a JSON seed file and register each entry through SR-1-01. Add `code/uclrcde_sources_seed.json` with these entries: `bc-laws` (api, base https://www.bclaws.gov.bc.ca, no key, free, reuse incl. commercial, required notice = the BC Laws statement already in `uclrcde_oracle.py`, terms = https://www.bclaws.gov.bc.ca/standards/Licence.html, verified true); `canlii` (api, needs key via CanLII's feedback form, look_up only, bulk_allowed false, limits null, metadata only, verified false because the terms page returned 403); `bc-courts` (https://www.bccourts.ca) and `bc-provincial-court` (https://provincialcourt.bc.ca), both link_out, look_up only, bulk_allowed false, verified true for the terms text, automated download not allowed until the Owner's legal question is answered; `a2aj` (api, https://api.a2aj.ca, describes the existing adapter, notes the citation-network fields cases_cited, cases_citing, citing_cases_count; dataset terms verified false); `justice-laws` (describes the existing fetch_and_lock_federal_act source; verified false where not covered); `justice-laws-xml` (data_feed, https://github.com/justicecanada/laws-lois-xml, official consolidated federal Acts and Regulations with git history, no key, reproduction terms verified false until checked). The seed holds no keys.
- **SR-1-05 export_source_registry(db_path).** Plain-text report, one block per source: status, access, key needed, cost, limits, allowed uses, notice, terms link and the date read, verified yes/no. Used for audits and the clean copy.


Reviews: Codex review before merge (Muse's standing "@codex review"), Muse's post-merge audit after.

Not checked (owners): CanLII key and API documentation (the Owner's own request through CanLII's feedback form; keys are his and no bot asks for one); whether a free engine counts as "primarily commercial" under the BC Courts and Provincial Court terms, and whether automated download is allowed (question 7 for the free legal consultation; until answered both stay link_out); A2AJ dataset terms and Justice Laws XML reproduction terms; the encryption decision (sets `KEY_ENCRYPTION_ADAPTER`).

UNDO: before merge, drop this section's commit. After merge, a later add-only section can withdraw, reorder or hold any batch here.

## Architect note on the helpers (Claude, 2026-11-29)

`_required_text`, `_base_result`, `_parse_date` and `_allowed_base_url` are general: import and call them. `_reserve_request_slot` is A2AJ-only (it uses the module's shared `_RATE_STATE` and the `a2aj_daily_cap` setting), so SR-1-03 does not call it: write a per-source slot in the new module that follows its pattern (a lock, a per-day count, spacing between requests), keyed by `source_id` and using the entry's `limit_per_day` and `limit_per_second`. Its text is shown below only as the pattern.

## Existing helpers you call by import (do not copy or change)

These are in `code/uclrcde_sources.py` (lines 76-81, 207-210, 322-333, 541-552, 565-585 on main, 2026-11-29). Import them, for example `from uclrcde_sources import _allowed_base_url, _base_result, _parse_date, _required_text, _reserve_request_slot`.

```python
def _required_text(value: Any, field: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{field} must be a non-empty string")
    return value.strip()

def _base_result(status: str, reason: str, **fields) -> dict:
    return {"status": status, "reason": reason, **fields}

def _parse_date(value: Any, field: str) -> date:
    if not isinstance(value, str) or not _ISO_DATE_RE.fullmatch(value):
        raise ValueError(f"{field} must use ISO YYYY-MM-DD format")
    try:
        parsed = date.fromisoformat(value)
    except ValueError as exc:
        raise ValueError(f"{field} is not a real calendar date") from exc
    if parsed.isoformat() != value:
        raise ValueError(f"{field} must use ISO YYYY-MM-DD format")
    return parsed

def _allowed_base_url(base_url: str) -> tuple[str | None, str | None]:
    if not isinstance(base_url, str) or not base_url.strip():
        return None, "base_url must be a non-empty URL."
    parsed = urllib.parse.urlsplit(base_url.strip())
    if not parsed.hostname or parsed.username or parsed.password or parsed.query or parsed.fragment:
        return None, "base_url must be an HTTPS origin without credentials or query data."
    local = parsed.scheme == "http" and parsed.hostname in {"127.0.0.1", "localhost"}
    if not local and parsed.scheme != "https":
        return None, "Only HTTPS is allowed, except for the 127.0.0.1 test server."
    return urllib.parse.urlunsplit((parsed.scheme, parsed.netloc, parsed.path.rstrip("/"), "", "")), None

def _reserve_request_slot(settings, clock: Callable, sleep: Callable) -> dict | None:
    now = float(clock())
    today = datetime.fromtimestamp(now, timezone.utc).date().isoformat()
    cap = settings.get("a2aj_daily_cap", 200)
    if isinstance(cap, bool) or not isinstance(cap, int) or cap < 1:
        return _base_result("REFUSED", "a2aj_daily_cap must be a positive whole number.")
    with _RATE_LOCK:
        if _RATE_STATE["day"] != today:
            _RATE_STATE.update(day=today, count=0, last_request=None)
        if _RATE_STATE["count"] >= cap:
            return _base_result("DAILY_CAP_REACHED", "The configured A2AJ daily request cap has been reached.")
        previous = _RATE_STATE["last_request"]
        delay = max(0.0, 1.0 - (now - previous)) if previous is not None else 0.0
        if delay:
            sleep(delay)
            now = max(float(clock()), previous + 1.0)
        _RATE_STATE["count"] += 1
        _RATE_STATE["last_request"] = now
    return None
```
