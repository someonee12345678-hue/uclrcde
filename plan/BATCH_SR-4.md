# Batch SR-4 for the builder (copied from apccs plan/QUEUE.md, 2026-11-29)

Builder: Codex (ChatGPT), per apccs plan/WORK_ORDERS.md W20. This file holds the wording word for word; apccs plan/QUEUE.md on main is the source and wins if they ever differ. Build only SR-4 here, on a new branch `batch/sr-4` from main, and open your own draft pull request. Do not mark any pull request ready, merge it or close it (AGENTS.md: the owner merges). SR-1 to SR-3 are on main: `code/uclrcde_source_registry.py`, `code/test_uclrcde_source_registry.py`, `code/uclrcde_sources_seed.json`, `code/uclrcde_sources_seed_corrections_2026-11-29.json`. Add SR-4's code to the end of `code/uclrcde_source_registry.py` and its tests as a new class `UclrcdeBatchSR4Tests` before the final `if __name__ == "__main__":` block; change no existing byte of a code file. Made-up data only; 127.0.0.1 only in tests.

## Slice 4 — live legal sources: one source registry, keys kept on the device, clean copy (Claude, architect wording, 2026-11-28; approved by the Owner 2026-11-29 08:01)

Why: every uclrcde batch that was worded (slices 1–3, UAF-1 to UAF-3) is built and merged; the last was UAF-3 (uclrcde #45, 25 Nov). The legal engine was idle because nothing new was worded. The Owner's order (28 Nov 15:08): "It should be generic so that you can produce a final clean copy of the program that's going to include keys or the ability to get keys." Approved with plan/HARVEST_2026-11-29.md (HV45, HV46 added to the seed below).

Builders: ChatGPT/Codex or DeepSeek (RULEBOOK 33), dispatched by work order W20. Target for every batch: `someonee12345678-hue/uclrcde`. New module `code/uclrcde_source_registry.py`; tests in new file `code/test_uclrcde_source_registry.py`, one class per batch (`UclrcdeBatchSR1Tests` … `UclrcdeBatchSR4Tests`), inserted before the final `if __name__ == "__main__":` block. The web page is `ui/keys.html`. Follow uclrcde AGENTS.md exactly: standard library only, no network except 127.0.0.1 in tests, append-only code, made-up data only, tests of normal use and bad input for every instruction, `python3 tools/run_all_tests.py` table in the PR. Build in order SR-1, SR-2, SR-3, SR-4; each needs the one before.

Existing code stays untouched: the A2AJ functions (`a2aj_search`, `fetch_and_lock_a2aj_document`, their gate and rate slot), the Justice Laws functions (`fetch_and_lock_federal_act`) and the BC Laws licence notice in `uclrcde_oracle.py`. The registry describes those sources; it does not replace their code. Reuse `_required_text`, `_base_result`, `_parse_date`, `_allowed_base_url` and `_reserve_request_slot` from `code/uclrcde_sources.py` by import; never copy or change them.

Facts used for seed entries come from Muse's reply MUSE_REPLY_TASK_2026-11-28_DESIGN_AND_LEGAL_SOURCES (official pages read 2026-11-28) and Claude's research of 2026-11-29. Anything not verified firsthand is stored with `verified: false` and shown that way.

Camoufox (HV19) is not part of uclrcde: it is a pip package, which AGENTS.md rule 5 forbids. A registry entry with access type `fetch` means "fetched by the builder's fetcher on GitHub Actions or the server", never by the phone engine.

### Batch SR-4: Clean copy and first-run setup. Canary: `Canary check: C = F -> clean slate`

- **SR-4-01 scan_for_secrets(root_dir, vault_dir).** Scan every file under `root_dir` for any stored key, for key-like strings (long base64 or hex runs next to words like key, token, secret), for `.key` files and for database files. Return each hit with file and line, masked. Written exceptions live in one list with a reason per entry.
- **SR-4-02 build_clean_copy(repo_dir, out_zip).** Make a zip of `code/`, `ui/`, `README.md`, `AGENTS.md`, `uclrcde_sources_seed.json` and a short `SETUP.md`. Leave out vaults, keys, databases, case files, logs and `plan/`. Run SR-4-01 on the staged copy first and refuse to write the zip if anything is found. Return the file list and a SHA-256 for the zip.
- **SR-4-03 first_run_state(db_path, vault_dir, today).** Report what works with no keys (keyless sources and link-outs), which free keys would add more, and the next step. The local server shows this on first open when no key is stored.
- **SR-4-04 ui/keys.html, "Your sources and free keys".** One screen: each source with its status in words (Ready, Needs your free key, Link only, Not checked yet), the sign-up link, a paste box that posts to the local server on 127.0.0.1 only, the masked key once stored, and a Check button (SR-2-03). Large text, high contrast, readable on a phone; the information-not-advice notice. Wire `/api/sources` and `/api/keys` into the existing local server. Passes the existing readability and screen checks.
- **SR-4-05 clean-copy proof test.** In a temporary folder: register the seed, store a made-up key, build the clean copy, unzip it, and prove that no key, vault, database or case data is inside, that the seed and `keys.html` are, and that the test files in the copy pass.

## Also in this batch: from apccs plan/QUEUE.md "Ruling after the SR-2 review" (Claude, architect, 2026-11-29)

5. **SR-4 first-run screen.**
   - The key screen always passes `db_path` (SR-2 now refuses a store without one).
   - After `forget_source_vault`, it offers a new vault folder.
   - Before the person confirms a retirement, it says plainly that the old key may still show in exports and must be replaced with the provider.
   - Keys from any key file that can still be read, even one with the wrong mode, keep being masked after retirement.

## Also in this batch: from apccs plan/QUEUE.md "Ruling after the SR-3 review" (Claude, architect, 2026-11-29)

1. **Corrections file back to valid JSON.** #52 appended a second JSON array to `code/uclrcde_sources_seed_corrections_2026-11-29.json`, so standard JSON tools now reject the file. AGENTS.md rule 3 makes code files append-only, not data files. SR-4 does three things:
   - It returns that file to exactly its 2623b14 content (one list).
   - It moves the CanLII entry to a new file, `code/uclrcde_sources_seed_corrections_2026-11-29b.json`.
   - It appends code so `load_seed_sources`, `_bundled_source_entries` and `court_link_out` read both files in order.

   Test: each seed file parses with `json.loads`, and the registry ends up with the same newest versions as before.
2. **SR-4-03 and SR-4-04 build on SR-3.**
   - `first_run_state` lists what works with no keys from `best_available_route` for each need.
   - The Check button calls `check_canlii_key` for `canlii` and `check_source_key` for every other source.
   - The key routes follow the local server's existing `/api/legal/` pattern (`/api/legal/sources`, `/api/legal/keys`), wired in by append-only re-binding.
   - The page passes the checks in `code/uclrcde_ui.py`.
3. **SR-4 first-run screen.** It carries "Ruling after the SR-2 review" item 5 in full: pass `db_path`, offer a new vault folder after retirement, warn before confirming a retirement, and keep masking readable key files.
4. **SR-4-02 clean copy includes both corrections files.** SR-4-05 proves that the unzipped copy loads the seed and both corrections files, and contains no `.key` or `.check` file.
5. **Builders never touch merges.** AGENTS.md says the Owner merges every change and no AI merges. Four Slice 4 pull requests (#47, #48, #50, #51) were marked ready and merged from the Owner's account 3 to 5 seconds apart, each right after a Codex task started on that pull request. A "@codex review" that Claude did not post also appeared on #52 from the same account. From SR-4 on, each Codex line says: do not mark any pull request ready, merge it or close it. Claude's brief pull requests go through the gate before the build starts, so Codex builds on a fresh branch and opens its own draft.

Reviews: Codex review before merge (Muse's standing "@codex review"), Muse's post-merge audit after.

Not checked (owners): CanLII key and API documentation (the Owner's own request through CanLII's feedback form; keys are his and no bot asks for one); whether a free engine counts as "primarily commercial" under the BC Courts and Provincial Court terms, and whether automated download is allowed (question 7 for the free legal consultation; until answered both stay link_out); A2AJ dataset terms and Justice Laws XML reproduction terms; the encryption decision (sets `KEY_ENCRYPTION_ADAPTER`).

UNDO: before merge, drop this section's commit. After merge, a later add-only section can withdraw, reorder or hold any batch here.
