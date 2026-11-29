# Batch SR-2 for the builder (copied from apccs plan/QUEUE.md, 2026-11-29)

Builder: Codex (ChatGPT), per apccs plan/WORK_ORDERS.md W20. This file holds the wording word for word; apccs plan/QUEUE.md on main is the source and wins if they ever differ. Build only SR-2 here. SR-1 is on main: `code/uclrcde_source_registry.py`, `code/test_uclrcde_source_registry.py`, `code/uclrcde_sources_seed.json`. Add SR-2's code to the end of `code/uclrcde_source_registry.py` and its tests as a new class `UclrcdeBatchSR2Tests` before the final `if __name__ == "__main__":` block; change no existing byte.

## Slice 4 — live legal sources: one source registry, keys kept on the device, clean copy (Claude, architect wording, 2026-11-28; approved by the Owner 2026-11-29 08:01)

Why: every uclrcde batch that was worded (slices 1–3, UAF-1 to UAF-3) is built and merged; the last was UAF-3 (uclrcde #45, 25 Nov). The legal engine was idle because nothing new was worded. The Owner's order (28 Nov 15:08): "It should be generic so that you can produce a final clean copy of the program that's going to include keys or the ability to get keys." Approved with plan/HARVEST_2026-11-29.md (HV45, HV46 added to the seed below).

Builders: ChatGPT/Codex or DeepSeek (RULEBOOK 33), dispatched by work order W20. Target for every batch: `someonee12345678-hue/uclrcde`. New module `code/uclrcde_source_registry.py`; tests in new file `code/test_uclrcde_source_registry.py`, one class per batch (`UclrcdeBatchSR1Tests` … `UclrcdeBatchSR4Tests`), inserted before the final `if __name__ == "__main__":` block. The web page is `ui/keys.html`. Follow uclrcde AGENTS.md exactly: standard library only, no network except 127.0.0.1 in tests, append-only code, made-up data only, tests of normal use and bad input for every instruction, `python3 tools/run_all_tests.py` table in the PR. Build in order SR-1, SR-2, SR-3, SR-4; each needs the one before.

Existing code stays untouched: the A2AJ functions (`a2aj_search`, `fetch_and_lock_a2aj_document`, their gate and rate slot), the Justice Laws functions (`fetch_and_lock_federal_act`) and the BC Laws licence notice in `uclrcde_oracle.py`. The registry describes those sources; it does not replace their code. Reuse `_required_text`, `_base_result`, `_parse_date`, `_allowed_base_url` and `_reserve_request_slot` from `code/uclrcde_sources.py` by import; never copy or change them.

Facts used for seed entries come from Muse's reply MUSE_REPLY_TASK_2026-11-28_DESIGN_AND_LEGAL_SOURCES (official pages read 2026-11-28) and Claude's research of 2026-11-29. Anything not verified firsthand is stored with `verified: false` and shown that way.

Camoufox (HV19) is not part of uclrcde: it is a pip package, which AGENTS.md rule 5 forbids. A registry entry with access type `fetch` means "fetched by the builder's fetcher on GitHub Actions or the server", never by the phone engine.

### Batch SR-2: Keys kept on the device. Canary: `Canary check: K = V -> keyring`

Keys never go through any bot (Owner's standing rule). The person pastes their own key on their own device. The standard library has no proper encryption and the project's encryption decision is still open, so keys are protected by place and permissions, and the code says so honestly.

- **SR-2-01 store_source_key(vault_dir, source_id, key_text).** Write the key to `<vault_dir>/keys/<source_id>.key` with file mode 0600 (directory 0700), outside the repository and outside the case database. Refuse a `vault_dir` inside the repository folder. Refuse empty keys, keys with spaces or line breaks, and keys over 512 characters. Return status and the masked key only. Leave one named hook, `KEY_ENCRYPTION_ADAPTER = None`, documented as "to be set when the encryption decision is made"; while it is None every result carries `encrypted: false`.
- **SR-2-02 key_setup_steps(db_path, vault_dir).** For each source with `needs_key`: name, why the engine uses it, cost text, the sign-up link, what to paste, where it is kept, and whether a key is already stored. Plain language; no key values.
- **SR-2-03 check_source_key(db_path, vault_dir, source_id, test_url, clock, sleep).** Make one gated test request (through SR-1-03 with purpose `look_up`) and report `KEY_OK`, `KEY_REJECTED`, `LIMIT_REACHED` or `UNREACHABLE`. Tests use a 127.0.0.1 server only.
- **SR-2-04 mask_secrets(text, vault_dir).** Replace every stored key that appears in `text` with its last four characters behind asterisks. Apply it to every result, log row, export and error message this module produces. A test stores a key, triggers every function and every error path, and proves the full key appears in none of the outputs.
- **SR-2-05 remove_source_key(vault_dir, source_id) and key_report(db_path, vault_dir).** Remove a key file the person chooses to remove (inside `vault_dir/keys` only). The report lists which sources have a key, when it was last checked and the result; never the key.

## Also in this batch: from apccs plan/QUEUE.md "Ruling after the SR-1 review" (Claude, architect, 2026-11-29)

1. **Device-aware status, part of SR-2-03.** `source_status` and `gate_source_request` report `NEEDS_KEY` for every source that needs a key, because they can't see the device's keys. SR-2-03 also adds `device_source_status(db_path, vault_dir, source_id, today)` and `device_gate_source_request(db_path, vault_dir, source_id, purpose, approved_by_person, today, clock, sleep)`: the same results, except that `NEEDS_KEY` becomes `READY` when `<vault_dir>/keys/<source_id>.key` exists (SR-2-01). `check_source_key` uses the device gate. Tests: the same source with and without a stored key.

Reviews: Codex review before merge (Muse's standing "@codex review"), Muse's post-merge audit after.

Not checked (owners): CanLII key and API documentation (the Owner's own request through CanLII's feedback form; keys are his and no bot asks for one); whether a free engine counts as "primarily commercial" under the BC Courts and Provincial Court terms, and whether automated download is allowed (question 7 for the free legal consultation; until answered both stay link_out); A2AJ dataset terms and Justice Laws XML reproduction terms; the encryption decision (sets `KEY_ENCRYPTION_ADAPTER`).

UNDO: before merge, drop this section's commit. After merge, a later add-only section can withdraw, reorder or hold any batch here.
