# Batch SR-3 for the builder (copied from apccs plan/QUEUE.md, 2026-11-29)

Builder: Codex (ChatGPT), per apccs plan/WORK_ORDERS.md W20. This file holds the wording word for word; apccs plan/QUEUE.md on main is the source and wins if they ever differ. Build only SR-3 here. SR-1 and SR-2 are on main: `code/uclrcde_source_registry.py`, `code/test_uclrcde_source_registry.py`, `code/uclrcde_sources_seed.json`. Add SR-3's code to the end of `code/uclrcde_source_registry.py` and its tests as a new class `UclrcdeBatchSR3Tests` before the final `if __name__ == "__main__":` block; change no existing byte. Every SR-3 function goes through the SR-1/SR-2 gate and masking (use `device_gate_source_request` and the existing wrappers), and every test uses a 127.0.0.1 server and made-up data only.

## Slice 4 — live legal sources: one source registry, keys kept on the device, clean copy (Claude, architect wording, 2026-11-28; approved by the Owner 2026-11-29 08:01)

Why: every uclrcde batch that was worded (slices 1–3, UAF-1 to UAF-3) is built and merged; the last was UAF-3 (uclrcde #45, 25 Nov). The legal engine was idle because nothing new was worded. The Owner's order (28 Nov 15:08): "It should be generic so that you can produce a final clean copy of the program that's going to include keys or the ability to get keys." Approved with plan/HARVEST_2026-11-29.md (HV45, HV46 added to the seed below).

Builders: ChatGPT/Codex or DeepSeek (RULEBOOK 33), dispatched by work order W20. Target for every batch: `someonee12345678-hue/uclrcde`. New module `code/uclrcde_source_registry.py`; tests in new file `code/test_uclrcde_source_registry.py`, one class per batch (`UclrcdeBatchSR1Tests` … `UclrcdeBatchSR4Tests`), inserted before the final `if __name__ == "__main__":` block. The web page is `ui/keys.html`. Follow uclrcde AGENTS.md exactly: standard library only, no network except 127.0.0.1 in tests, append-only code, made-up data only, tests of normal use and bad input for every instruction, `python3 tools/run_all_tests.py` table in the PR. Build in order SR-1, SR-2, SR-3, SR-4; each needs the one before.

Existing code stays untouched: the A2AJ functions (`a2aj_search`, `fetch_and_lock_a2aj_document`, their gate and rate slot), the Justice Laws functions (`fetch_and_lock_federal_act`) and the BC Laws licence notice in `uclrcde_oracle.py`. The registry describes those sources; it does not replace their code. Reuse `_required_text`, `_base_result`, `_parse_date`, `_allowed_base_url` and `_reserve_request_slot` from `code/uclrcde_sources.py` by import; never copy or change them.

Facts used for seed entries come from Muse's reply MUSE_REPLY_TASK_2026-11-28_DESIGN_AND_LEGAL_SOURCES (official pages read 2026-11-28) and Claude's research of 2026-11-29. Anything not verified firsthand is stored with `verified: false` and shown that way.

Camoufox (HV19) is not part of uclrcde: it is a pip package, which AGENTS.md rule 5 forbids. A registry entry with access type `fetch` means "fetched by the builder's fetcher on GitHub Actions or the server", never by the phone engine.

### Batch SR-3: Adapters through the registry. Canary: `Canary check: A = L -> bridge`

- **SR-3-01 bc_laws_lookup(db_path, query, approved_by_person, base_url, clock, sleep).** Search and fetch-and-lock a BC Laws document through the CiviX API via the SR-1-03 gate (`bc-laws`). Store the locked copy like the existing locked documents and attach the BC Laws required notice to it. Endpoint paths go in one constant block with the source link and date; tests run against a 127.0.0.1 server that serves made-up XML.
- **SR-3-02 canlii_metadata_lookup(db_path, vault_dir, case_reference, approved_by_person, base_url, clock, sleep).** Look up one case's metadata (title, date, citation, link) through the gate (`canlii`) with the stored key. Store metadata only and give the CanLII link for the full text (the CanLII API gives metadata only). Never loops over listings, never downloads in bulk; a test proves a second request inside the rate window is refused. Endpoint paths are marked NOT CHECKED until the Owner has the key and CanLII's API documentation; the adapter is built and tested against the 127.0.0.1 server.
- **SR-3-03 court_link_out(source_id, case_name).** For `bc-courts` and `bc-provincial-court`: return the court's own search link for a made-up or user-typed case name, and the reason no automatic download happens. No network call at all.
- **SR-3-04 best_available_route(db_path, vault_dir, need, today).** For a need (`statute`, `case_metadata`, `case_text`, `court_judgment`), list the sources that can serve it in order: READY sources first, then link-outs, then sources waiting for a key with their sign-up step. The engine always has a keyless route for statutes (BC Laws, Justice Laws) and a link-out for cases.
- **SR-3-05 label_answer_sources(answer, db_path).** Add to every answer from the answer gate a source label per cited item: source name, access type, date fetched, verified yes/no, and its required notice. An answer citing a source with no label is refused.

## Also in this batch: from apccs plan/QUEUE.md "Ruling after the SR-1 review" (Claude, architect, 2026-11-29)

2. **Terms links and access type, part of SR-3-03.** Add `code/uclrcde_sources_seed_corrections_2026-11-29.json`, loaded with `load_seed_sources` after the first seed, which registers new versions of: `bc-courts` with terms_url https://www.bccourts.ca/Privacy%20Statement.html; `bc-provincial-court` with terms_url https://provincialcourt.bc.ca/website-terms-use (both read by Muse on 2026-11-28); and `justice-laws` with access `data_feed` (the Slice 4 wording keeps `fetch` for the builder's off-phone fetcher). `court_link_out` reads the newest versions. Test: after both files load, the export shows the corrected links and access.

## Also in this batch: from apccs plan/QUEUE.md "Ruling after the SR-2 review" (Claude, architect, 2026-11-29)

1. **SR-3-01 BC Laws: endpoints and signature.** Endpoint constants come from the official CiviX Server API pages, read 2026-11-29: https://www.bclaws.gov.bc.ca/civix/template/complete/api/API_search.html and API_document.html.
   - Search: `/civix/search/complete/fullsearch?q=<words>&s=0&e=<n>&nFrag=<k>&lFrag=<len>`, with e − s ≤ 100, nFrag < 10 and lFrag < 200.
   - Document: `/civix/document/id/complete/<CIVIX_INDEX_ID>/<CIVIX_DOCUMENT_ID>/xml`.
   - The signature becomes `bc_laws_lookup(db_path, library_case_id, query, approved_by_person, base_url, clock, sleep, document=None)`. Locked documents belong to a matter, as in `fetch_and_lock_federal_act`.
   - Without `document`, the function makes one gated search request (at most 10 hits) and returns title, CIVIX_DOCUMENT_ID and CIVIX_INDEX_ID per hit.
   - With `document=(index_id, document_id)` taken from a hit, it makes one gated fetch, locks the text with `core.ingest_and_lock_legal_source_document`, and attaches `BC_KPL_STATEMENT` (imported from `uclrcde_oracle.py`, not copied).
   - It writes one row to a new `bc_laws_provenance` table: doc_id, CIVIX ids, title, source_url, licence, fetched_at.
2. **SR-3-02 CanLII: how the key is sent.** CanLII's own API documentation (github.com/canlii/API_documentation, EN.md, read 2026-11-29) passes the key as the query parameter `api_key`. It names no header. Base `https://api.canlii.org/v1/`; case metadata `caseBrowse/<language>/<databaseId>/<caseId>/`; HTTPS only. `case_reference` is `(databaseId, caseId)`.
   - The full URL containing the key exists only inside the call that sends it. It is never stored, logged, returned or put in an error. The request log keeps the path without the query.
   - SR-2's `check_source_key` sends a Bearer header, which does not match CanLII. SR-3-02 also adds `check_canlii_key(db_path, vault_dir, base_url, clock, sleep)`: one gated database-list request (`caseBrowse/en/`) that reports the SR-2-03 statuses.
   - Paths are now CHECKED against that documentation. Live behaviour stays NOT CHECKED until the Owner has his own key.
3. **SR-3-03 court links, plus one more correction.**
   - `bc-courts` links to https://www.bccourts.ca/search_judgments.aspx (Court of Appeal and Supreme Court).
   - `bc-provincial-court` links to https://provincialcourt.bc.ca/judgments-decisions. That page says the court's judgments are on CanLII, so the result also gives https://www.canlii.org/en/bc/bcpc/ as the place they are kept. All three were read 2026-11-29.
   - The case name comes back as text for the person to type. It is never put into a URL.
   - The corrections file also registers a new version of `justice-laws-xml`: terms_url https://github.com/justicecanada/laws-lois-xml/blob/main/LICENSE.md (Open Government Licence – Canada; read firsthand 2026-11-29), verified true.
4. **SR-3-05: where answers and dates come from.**
   - Answers come from `label_answer` in `code/uclrcde_answer_gate.py`. Cited items are its `source_doc_ids` and `quotes[].doc_id`.
   - Labels come from `source_provenance` (A2AJ), `official_law_provenance` (Justice Laws) and `bc_laws_provenance` (SR-3-01).
   - If any cited doc_id has no label, the result is `REFUSED`, carries no answer text, and gives the reason.

Reviews: Codex review before merge (Muse's standing "@codex review"), Muse's post-merge audit after.

Not checked (owners): CanLII key and API documentation (the Owner's own request through CanLII's feedback form; keys are his and no bot asks for one); whether a free engine counts as "primarily commercial" under the BC Courts and Provincial Court terms, and whether automated download is allowed (question 7 for the free legal consultation; until answered both stay link_out); A2AJ dataset terms and Justice Laws XML reproduction terms; the encryption decision (sets `KEY_ENCRYPTION_ADAPTER`).

UNDO: before merge, drop this section's commit. After merge, a later add-only section can withdraw, reorder or hold any batch here.
