# Batch LC-1 brief (copy for builders)

This is copied unchanged from apccs plan/QUEUE.md at commit 07af3aa, so that a builder working only in this repository can read it. It covers:
- lines 11229–11238: the Slice 5 introduction;
- lines 11307–11395: Batch LC-1;
- lines 11460–11523: the auditor's fixes to Slice 5.

If this copy and apccs plan/QUEUE.md ever differ, apccs wins.

Build only Batch LC-1. OP-1 is already built (uclrcde #57).
- New files only: code/uclrcde_law_math.py, code/test_uclrcde_law_math.py (class UclrcdeBatchLC1Tests), and code/uclrcde_sources_seed_corrections_2026-11-29c.json.
- The LC-1-05 content step is held: use made-up guides and evals only.

---

## Slice 5 — the Oracle packet with engine-forced case memory, and law content and math (Claude, architect wording, 2026-11-29; from plan/HARVEST_2026-11-29.md, approved by the Owner 2026-11-29 08:01; work order W21)

Why: the Owner's orders of 2026-11-29. On memory (07:06): "It should be done or forced automatically… We don't want to trust the user to know how to do this on their own." On drift (06:37): there is a "problem with more weight put on the last question rather than the entire context". Slice 4 gave the engine live official sources, so Slice 5 can now carry real law texts and the child support tables.

Builders: ChatGPT/Codex or DeepSeek (RULEBOOK 33), dispatched by W20's lanes. Target: `someonee12345678-hue/uclrcde`. New modules: `code/uclrcde_packet.py` (OP-1) and `code/uclrcde_law_math.py` (LC-1). Tests go in new files `code/test_uclrcde_packet.py` and `code/test_uclrcde_law_math.py`. Follow uclrcde AGENTS.md exactly: standard library only; no network except 127.0.0.1 in tests; files under `code/` append-only (the guard checks every file there, data files included, so new data goes in new files); made-up data only; tests of normal use and bad input for every instruction; and the `python3 tools/run_all_tests.py` table in the pull request. Every result a person sees carries `core.LEGAL_INFORMATION_NOTICE`. Builders never mark a pull request ready, merge it or close one; the Owner merges after Claude says "ready to merge" (Note after the SR-4 build, item 2).

Build order: OP-1, then LC-1. Neither needs the other. Both reuse existing code by import and never copy or change it: `uclrcde_oracle_engine` (fact intake, `build_unit_packet`, `law_units_for_date`, `check_oracle_reply`), `uclrcde_case_spine`, `uclrcde_court_days`, `uclrcde_sources` (`verify_quote_in_locked_document`, `fetch_and_lock_federal_act`), `uclrcde_privacy.find_personal_information`, `uclrcde_mcp` and the Slice 4 registry gate.

Legal content stays NOT CHECKED until a lawyer signs it. From bc-family-law-skill, copy only its MIT original content (the practice guides and evals), with credit, and never its reproduced legal texts.


### Batch LC-1: Law content and math from official sources. Canary: `Canary check: M = T -> abacus`

Facts read firsthand by Claude on 2026-11-29:
- The Federal Child Support Guidelines are `eng/regulations/SOR-97-175.xml` in justicecanada/laws-lois-xml (root `lims:pit-date="2025-10-01"`, `lims:current-date="2025-10-14"`).
- Schedule I holds one schedule per province, each in force from 2025-10-01. The British Columbia schedule is six table groups headed "Federal Child Support Tables / Province : British Columbia", for one, two, three, four, five, and six or more children.
- Each row gives income from, income to, a basic monthly amount, a percent, and the income over which that percent applies.
- The repo's LICENSE.md is the Open Government Licence – Canada.
- bc-family-law-skill (gabrielbauman, commit 20e8a97806c844008cf3a28bfa73cb13e5172ee1, 2026-11-06) licenses its original content under MIT (guides, evals, templates, scripts). The `references/generated/` files are reproduced legal texts under their own terms.

#### LC-1-01: FEDERAL_TEXT_IN_FORCE_ON_A_DATE (HV46)
Function: `federal_version_on(db_path, chapter, section_label, on_date) -> dict`.
Does: From sections locked by `fetch_and_lock_federal_act` and LC-1-02 (with their `official_law_provenance` rows and in-force dates), returns the text in force on `on_date`, with its in-force dates, consolidated-to date, source link and the OGL notice. A date the locked copies don't cover gives `NOT CHECKED`, with the Justice Laws page for that law and the reason. Older consolidations live in the git history, not on the phone.
Refuses: a date that isn't a real date; an unknown chapter; a section that isn't locked.
Tests: `test_lc1_01_picks_the_version_in_force` (made-up XML with two versions of one section and different in-force dates); `test_lc1_01_not_checked_outside_coverage_and_bad_input`.
Done means: a federal section is never shown for a date it didn't cover.
Not checked: validation against Justice Canada's DTDs, because the standard library can't validate a DTD.

#### LC-1-02: LOCK_THE_OFFICIAL_CHILD_SUPPORT_TABLES (HV56, part 1)
Function: `lock_child_support_tables(db_path, library_case_id, approved_by_person, base_url, clock, sleep) -> dict`.
Does: Makes one gated request through the Slice 4 registry (`justice-laws`, purpose `store_copy`) for `/eng/regulations/SOR-97-175.xml`, and locks the whole XML. It then reads Schedule I's British Columbia schedule into `child_support_table_rows`: children (1–5, or 6 for "six or more"), income_from, income_to, basic_amount, percent, over_income, doc_id, pit-date, schedule in-force date and current-to date. It also adds `code/uclrcde_sources_seed_corrections_2026-11-29c.json`, a new `justice-laws` version with:
- allowed uses `look_up` and `store_copy`;
- terms_url https://github.com/justicecanada/laws-lois-xml/blob/main/LICENSE.md;
- verified true (read by Claude, 2026-11-29);
- required notice "Contains information licensed under the Open Government Licence – Canada."
Refuses, with `FORMAT_ERROR`, and stores nothing, when:
- there is no British Columbia schedule;
- a table group is missing;
- income bands have gaps or overlaps;
- amounts go down as income goes up.

It also refuses an unapproved or ungated request.
Tests: `test_lc1_02_locks_a_made_up_table_in_the_official_shape` (a 127.0.0.1 server serving made-up XML in the same shape, with two bands per table group); `test_lc1_02_refuses_gaps_missing_province_and_unapproved`.
Done means: the engine's child support numbers come only from the official tables, with their dates.
Not checked: a parse of the real file on a device. The builder's environment can't fetch it, so the Owner's first real fetch is the check.

#### LC-1-03: CHILD_SUPPORT_ARITHMETIC_INFORMATION_ONLY (HV56, part 2)
Function: `child_support_estimate(db_path, request) -> dict`.
Does: `request` holds `on_date`, `pattern` (`one_home`, `split`, `shared`), the incomes, the children with each parent, and optional `special_expenses` (label, annual amount).
- `one_home`: the section 3 table amount, which is the basic amount plus the percent of income over `over_income`.
- `split`: the section 8 difference between the two table amounts, and who pays.
- `shared`: the section 9 set-off of both table amounts, labelled `STARTING POINT ONLY`. It says that section 9 also weighs increased costs and each household's condition, means and needs.
- Special expenses: section 7 sharing in proportion to incomes. It says that whether an expense qualifies is for the court.
- Incomes over $150,000: it says the court may decide otherwise under section 4.

Every result shows the sections, the table row and in-force date it used, and the doc_id. It also says that income for support is set under sections 15 to 20, and that this result uses the number entered.
Refuses: an `on_date` before the locked table's in-force date (`NOT CHECKED`: earlier tables applied); a negative or non-number income; zero children or a bad pattern; no locked table. Any spousal support amount is refused, and the result gives the Spousal Support Advisory Guidelines User's Guide link instead.
Tests: `test_lc1_03_one_home_split_shared_and_section_7` (made-up table rows; hand-worked expected numbers in the test); `test_lc1_03_refuses_bad_input_old_dates_and_spousal`.
Done means: a person can see the official-table arithmetic for their numbers, with every section and row named, and is never told it is the answer.
Not checked: the legal content of the statements. That needs a lawyer to sign it (HV49 rule).

#### LC-1-04: DEADLINE_CATALOGUE_WITH_SOURCES (HV57)
Function: `record_deadline_rule(db_path, entry, written_by) -> dict`, `sign_deadline_rule(db_path, deadline_id, version, signed_by, signed_on) -> dict` and `deadline_for(db_path, deadline_id, trigger_date, jurisdiction) -> dict`.
Does: Entries are append-only versions. Each holds:
- deadline_id;
- kind (`reply`, `appeal`, `limitation`, `service`);
- forum;
- rule citation;
- source doc_id and pinpoint quote (verified with `verify_quote_in_locked_document`);
- trigger;
- period value and unit (`days`, `court_days`, `months`, `years`);
- counting method.

The status is `NOT CHECKED` until a lawyer signs. `deadline_for` counts with `uclrcde_court_days` (`count_calendar_deadline`, or the court-day table) and returns the date, citation, quote and status. An unsigned rule's date is labelled "NOT CHECKED — read the rule" and shown beside the quote.
Refuses: a pinpoint quote not found in its locked document; an unknown kind or unit; a trigger date outside the court-day table's coverage; signing by anyone whose role isn't lawyer.
Tests: `test_lc1_04_calendar_and_court_day_rules` (made-up rule text locked; a 10-day calendar rule and a 5-court-day rule); `test_lc1_04_refuses_bad_quote_unit_and_coverage`.
Done means: no deadline is shown without its rule's own words beside it.
Not checked: real BC deadlines. They are added later as entries from locked BC Laws texts, and each stays NOT CHECKED until a lawyer signs.

#### LC-1-05: PRACTICE_GUIDES_AND_EVALS_WITH_CREDIT (HV49)
Function: `import_practice_guide(db_path, guide) -> dict`, `sign_practice_guide(db_path, guide_id, signed_by, signed_on) -> dict`, `practice_guides_for(db_path, topic) -> dict` and `import_skill_evals(db_path, evals_json, source) -> dict`.
Does:
- A guide holds title, topic, body, source repo, commit, path, licence and credit. It is stored locked with its sha256 and stays hidden (`NOT CHECKED`) until a lawyer signs it.
- `practice_guides_for` returns signed guides, and lists unsigned ones by title only.
- `import_skill_evals` adds evals to the gold set (`uclrcde_gold_set`) as `CANDIDATE` items, never scored until reviewed.
- Content step: copy the twelve guides `skills/bc-family-law/references/*.md` (top level only) and `evals/evals.json`, at the commit above, into `code/content/bc_family_law_skill/` with its LICENSE and a CREDIT.md. Do this only if the builder's environment can reach github.com; otherwise the content step waits, and the tests use made-up guides.
Refuses: a licence other than MIT; any path under `references/generated/` or outside the allowed list; an empty body; signing by anyone whose role isn't lawyer.
Tests: `test_lc1_05_imports_hidden_until_signed_with_credit`; `test_lc1_05_refuses_reproduced_texts_and_other_licences`.
Done means: the guides a self-represented litigant wrote from experience are in the engine with credit, and shown only after a lawyer checks them.
Not checked: whether the guides cite real cases or people in ways that need review. The lawyer's sign-off covers it.

Reviews: Claude's audit and "@codex review" before merge; Muse's post-merge audit after.

Not checked (owners):
- the legal content of every guide, deadline and statement (a lawyer);
- the real SOR-97-175 file parsed on the device (the Owner's first fetch);
- the encryption decision for case memory at rest (still open; no real case files go in until it is made).

UNDO: before merge, drop this section's commit. After merge, a later add-only section can withdraw, reorder or hold any batch here.


## Auditor's fixes to Slice 5 (Claude, independent wording audit, 2026-12-01)

This section adds to the "Slice 5" section above and wins where they differ. It changes no earlier text. A builder of Batch LC-1 reads the "Batch LC-1" part of the Slice 5 section and then this section.

### Batch OP-1: already built, so it is not sent to a builder again

OP-1 was built and merged in uclrcde pull request #57 (2026-11-30, `code/uclrcde_packet.py`, test class `UclrcdeBatchOP1Tests`). No builder builds OP-1 again. Muse's post-merge audit and Codex review cover it.

### Batch LC-1: fixes (target `someonee12345678-hue/uclrcde`; canary `Canary check: M = T -> abacus`)

Rules a builder of LC-1 must follow. They are quoted here because a builder working in uclrcde may not be able to open the apccs plan:
- Target files: all LC-1 code goes in the new file `code/uclrcde_law_math.py`. All LC-1 tests go in one test class named `UclrcdeBatchLC1Tests` in the new file `code/test_uclrcde_law_math.py`, which ends with an `if __name__ == "__main__":` block that runs the tests and exits non-zero on failure. Each test prints `Canary check: M = T -> abacus`. The only other new file is the seed corrections file in LC-1-02. No existing byte under `code/` changes.
- Readability rules: no function name starts with `export`, `write_`, `save`, `persist`, `serialize` or `to_`, and none contains `dump`. No file is written to a path chosen while the program runs. Results are stored in the SQLite database at `db_path` or returned. Every public function has a docstring with the three lines `Inputs:`, `Outputs:` and `Errors:`.
- Standard library only. No network except `127.0.0.1` inside tests. Made-up data only (for example `Jane Roe`, `MATTER-SYNTH-0001`). No real case data, no AI model, no paid key.
- Every result a person sees carries `uclrcde_core.LEGAL_INFORMATION_NOTICE`. Results give legal information, never advice and never a prediction of what a court will do.
- Builders never mark a pull request ready, merge it or close one. The Owner merges after Claude says "ready to merge".

#### LC-1-01 fix
- Scope: `federal_version_on` reads only what `uclrcde_sources.fetch_and_lock_federal_act` stores: the `official_law_provenance` rows (doc_id, chapter, section_label, consolidated_to, source_url, licence) and the `law_section_dates` rows (in_force_from, in_force_to). It does not read LC-1-02's tables.
- The version in force on `on_date` is the locked copy of that chapter and section with the latest `in_force_from` on or before `on_date`, provided `on_date` is on or before that copy's `consolidated_to` date, or before the next copy's `in_force_from`. A date before the earliest `in_force_from`, or after the newest `consolidated_to`, gives status `NOT CHECKED`, the reason, and the link `https://laws-lois.justice.gc.ca/eng/acts/<chapter>/`.
- A found version returns status `FOUND`, the locked text, doc_id, in-force dates, consolidated_to, source_url and `uclrcde_sources.OPEN_GOVERNMENT_LICENCE_CANADA`.
- "Unknown chapter" means no `official_law_provenance` row has that chapter. "Not locked" means the chapter is known but has no row for that section_label.
- The normal-use test serves two made-up consolidations of one made-up Act from a `127.0.0.1` server, locks both with `fetch_and_lock_federal_act` (settings `{"justice_laws_enabled": True}`, `approved_by_person=True`), and checks a date inside each version and a date outside both.

#### LC-1-02 fix
- The request: check `base_url` with the same rule as `fetch_and_lock_federal_act` (`uclrcde_sources._allowed_base_url`); the default is `uclrcde_sources.JUSTICE_LAWS_XML_BASE`. Call `uclrcde_source_registry.gate_source_request(db_path, "justice-laws", "store_copy", approved_by_person, today, clock, sleep)`, where `today` is `datetime.fromtimestamp(clock(), timezone.utc).date().isoformat()`. Only if the gate allows it, GET `<base_url>/eng/regulations/SOR-97-175.xml` once, reading at most 20,000,000 bytes.
- Safety: refuse any reply containing `<!ENTITY`, or a `<!DOCTYPE` with an internal subset (a `[`). A plain `<!DOCTYPE … SYSTEM "…">` line is allowed; the standard library parser never fetches it.
- Lock: lock the whole reply with `uclrcde_core.ingest_and_lock_legal_source_document(db_path, library_case_id, doc_id, "SOR-97-175 Federal Child Support Guidelines", text, "CONSOLIDATED_FEDERAL_REGULATION")`, with doc_id `FED-SOR-97-175-<lims:current-date>`.
- The shape the parser reads (made-up test XML uses exactly this shape):
  - a table group is an element named `TableGroup`;
  - its heading is the text of everything in it before its `tbody`, with whitespace collapsed;
  - it is British Columbia's when the heading contains `Province : British Columbia`;
  - its number of children comes from the heading (lower case): `one child` → 1, `two children` → 2, `three children` → 3, `four children` → 4, `five children` → 5, `six or more children` → 6;
  - each `row` in `tbody` has five `entry` cells: income from, income to, basic amount, percent, income over. Read each cell as a `decimal.Decimal` after removing `$`, `,`, `%` and spaces. An empty income-to cell in the last band means no upper limit.
- Store the rows in the new table `child_support_table_rows`, with the columns named in LC-1-02. The schedule's in-force date is the root `lims:pit-date`, and current-to is `lims:current-date`.
- `FORMAT_ERROR` rules: income bands are checked within each table group after sorting by income_from. A gap or overlap means a band's income_from is not exactly the previous band's income_to plus 1. "Amounts go down" means a band's basic_amount is lower than the previous band's. If any rule fails, store nothing: no lock and no rows.
- The seed corrections file `code/uclrcde_sources_seed_corrections_2026-11-29c.json` is a JSON list with one entry. It copies every field of the `justice-laws` entry in `code/uclrcde_sources_seed_corrections_2026-11-29.json` unchanged, except: `allowed_uses` `["look_up", "store_copy"]`; `terms_url`, `verified` and `required_notice` as LC-1-02 says; `terms_read_on` `"2026-11-29"`; and `checked_by` `"Claude"`. Tests load it with `uclrcde_source_registry.load_seed_sources` before calling the gate.

#### LC-1-03 fix
- `request` has exactly these keys: `on_date` (ISO date), `pattern`, `incomes` (`{"parent_a": number, "parent_b": number}`, yearly), `children` (`{"parent_a": whole number, "parent_b": whole number}`, the children living mostly with each parent), and optional `special_expenses` (a list of `{"label": text, "annual_amount": number}`). Any other key, including any key naming spousal support, is refused. The refusal gives the link `https://www.justice.gc.ca/eng/fl-df/spousal-epoux/ug_a1-gu_a1/index.html` and says it is NOT CHECKED.
- Table amount for one income and a number of children (6 or more uses the 6 table): find the band with income_from ≤ income ≤ income_to (or no upper limit). The monthly amount is basic_amount + percent ÷ 100 × (income − over_income), rounded to cents with `ROUND_HALF_UP`. An income below the lowest band gives `NOT CHECKED` and names the lowest band.
- `one_home`: every child lives with one parent; the other parent pays the table amount for their own income and all the children.
- `split`: each parent has at least one child. Each owes the table amount for the children living with the other parent. The result shows both amounts, the difference and who pays it.
- `shared`: each parent's table amount for all the children, the set-off difference and who pays it, labelled `STARTING POINT ONLY`.
- `special_expenses`: each parent's share is annual_amount × their income ÷ both incomes, rounded to cents.
- Result status is `INFORMATION ONLY`, never "owed" or "the answer".

#### LC-1-04 fix
- `entry` has exactly: `deadline_id`, `kind`, `forum`, `rule_citation`, `doc_id`, `quote`, `trigger`, `period_value` (a whole number 1–365), `period_unit` and `counting_method` (`calendar`, `holidays_left_out` or `clear_days`). `written_by` is text. A new version of a deadline_id gets the next version number; old versions stay.
- `signed_by` is a dict with exactly `role` and `name`, and only `role == "lawyer"` may sign (the same check as `uclrcde_procedure`). `signed_on` is an ISO date. Signing changes the status to `SIGNED` for that version only.
- `deadline_for` counts with `uclrcde_court_days.count_calendar_deadline(db_path, jurisdiction, request)`, with request `{"from_date": trigger_date, "days": period_value, "direction": "AFTER", "clear_days": counting_method == "clear_days", "skip_holidays": counting_method == "holidays_left_out", "office_act": True, "rule_ref": rule_citation}`. Unit `days` must use `calendar` or `clear_days`, and unit `court_days` must use `holidays_left_out`. Units `months` and `years` are recorded but never counted: `deadline_for` returns status `NOT COUNTED`, no date, and the quote. A `NOT_CHECKED` reply from `count_calendar_deadline` (the trigger date is outside the court-day table) is returned as a refusal with its reason and no date.
- Tests record court days first with `uclrcde_court_days.record_court_days` using made-up rows, the same way the existing court-day tests do.

#### LC-1-05 fix
- The content step (copying the real guides and evals from github.com) is HELD and not part of this build. It needs the network and brings in real third-party text. A later add-only section will say when and how. The tests use made-up guides and made-up evals only.
- `guide` has exactly: `title`, `topic`, `body`, `source_repo`, `commit`, `path`, `licence`, `credit`. Allowed paths are `skills/bc-family-law/references/<name>.md` (no further `/` in `<name>`) and `evals/evals.json`. The guide_id is the sha256 of the body.
- `import_skill_evals(db_path, evals_json, source)` reads JSON shaped `{"evals": [{"id": …, "prompt": text, "expected_output": text}, …]}` and stores each item in the new table `gold_set_candidates` with status `CANDIDATE`. `uclrcde_gold_set` is not changed, and its `load_gold_set` and `run_gold_set` never read this table. `source` has the same keys as a guide except `title`, `topic` and `body`, and must pass the same licence and path checks.
- Signing works as in LC-1-04: a dict with exactly `role` and `name`, and only `role == "lawyer"`.

#### Gap notes (NOT CHECKED)
- The real SOR-97-175.xml: its size, whether it has a DOCTYPE line, and the exact heading words of the British Columbia table groups. If the words differ, LC-1-02 returns `FORMAT_ERROR` and stores nothing. The Owner's first real fetch is the check.
- The Spousal Support Advisory Guidelines User's Guide link above was not opened during this audit.
- Treating `holidays_left_out` as the count for court days is a legal reading. It stays NOT CHECKED until a lawyer signs each deadline entry.

