# Batch OP-1 for the builder (copied from apccs plan/QUEUE.md, 2026-11-29)

Builder: Codex (ChatGPT), per apccs plan/WORK_ORDERS.md W20 and W21. This file holds the wording word for word; apccs plan/QUEUE.md on main is the source and wins if they ever differ. Build only OP-1 here, on a new branch `batch/op-1` from main, in a new module `code/uclrcde_packet.py` with tests in a new file `code/test_uclrcde_packet.py` (print the canary first), and open your own draft pull request with the `python3 tools/run_all_tests.py` table. Do not mark any pull request ready, merge it or close it (AGENTS.md: the owner merges). Change no existing byte of any file under `code/`; reuse existing functions by import.

## Slice 5 — the Oracle packet with engine-forced case memory, and law content and math (Claude, architect wording, 2026-11-29; from plan/HARVEST_2026-11-29.md, approved by the Owner 2026-11-29 08:01; work order W21)

Why: the Owner's orders of 2026-11-29. On memory (07:06): "It should be done or forced automatically… We don't want to trust the user to know how to do this on their own." On drift (06:37): there is a "problem with more weight put on the last question rather than the entire context". Slice 4 gave the engine live official sources, so Slice 5 can now carry real law texts and the child support tables.

Builders: ChatGPT/Codex or DeepSeek (RULEBOOK 33), dispatched by W20's lanes. Target: `someonee12345678-hue/uclrcde`. New modules: `code/uclrcde_packet.py` (OP-1) and `code/uclrcde_law_math.py` (LC-1). Tests go in new files `code/test_uclrcde_packet.py` and `code/test_uclrcde_law_math.py`. Follow uclrcde AGENTS.md exactly: standard library only; no network except 127.0.0.1 in tests; files under `code/` append-only (the guard checks every file there, data files included, so new data goes in new files); made-up data only; tests of normal use and bad input for every instruction; and the `python3 tools/run_all_tests.py` table in the pull request. Every result a person sees carries `core.LEGAL_INFORMATION_NOTICE`. Builders never mark a pull request ready, merge it or close one; the Owner merges after Claude says "ready to merge" (Note after the SR-4 build, item 2).

Build order: OP-1, then LC-1. Neither needs the other. Both reuse existing code by import and never copy or change it: `uclrcde_oracle_engine` (fact intake, `build_unit_packet`, `law_units_for_date`, `check_oracle_reply`), `uclrcde_case_spine`, `uclrcde_court_days`, `uclrcde_sources` (`verify_quote_in_locked_document`, `fetch_and_lock_federal_act`), `uclrcde_privacy.find_personal_information`, `uclrcde_mcp` and the Slice 4 registry gate.

Legal content stays NOT CHECKED until a lawyer signs it. From bc-family-law-skill, copy only its MIT original content (the practice guides and evals), with credit, and never its reproduced legal texts.

### Batch OP-1: The Oracle packet with engine-forced case memory. Canary: `Canary check: P = O -> lantern`

#### OP-1-01: SORT_EVERY_MESSAGE_BEFORE_ANY_ANSWER (HV22)
Function: `sort_incoming_message(db_path, case_id, message, person_choice=None) -> dict` and `ready_to_answer(db_path, case_id) -> dict`.
Does: Stores each message the person sends as a locked original (text, sha256, received_at) and sorts it as `NEW_FACT`, `CORRECTION`, `QUESTION` or `MORE_COMING` by plain rules:
- correction words ("actually", "correction", "I meant", "that's wrong", "not … but …") → `CORRECTION`;
- a question mark at the end, or an opening question word → `QUESTION`;
- "more coming", "wait", "I'll send", "part 1 of" → `MORE_COMING`;
- otherwise `NEW_FACT`.

When more than one rule matches, the result is `UNSURE` with the matching choices, and `person_choice` settles it; the code never guesses. `NEW_FACT` and `CORRECTION` go into the existing fact intake (`add_intake_fact`). A `CORRECTION` names the earlier fact it replaces, and the earlier fact stays in history. `ready_to_answer` is false while any message is `UNSURE`, or while a `MORE_COMING` has no later message.
Refuses: an empty message; an unknown case; a `person_choice` that is not one of the four classes.
Tests: `test_op1_01_sorts_four_messages_and_keeps_corrected_facts` (four made-up messages, one per class; the corrected fact is still in history; `ready_to_answer` turns true only after the message that follows `MORE_COMING`); `test_op1_01_refuses_bad_input_and_never_guesses` (empty message, unknown case, bad choice; a message that matches two rules returns `UNSURE`).
Done means: no answer step can run on a case that holds an unsorted message.
Not checked: how well the plain rules sort real messages. The gold set (HV43) measures that later.

#### OP-1-02: STRUCTURED_CASE_SUMMARY (HV29)
Function: `case_summary(db_path, case_id) -> dict`.
Does: Returns these sections in this fixed order: Court and file; Parties (by role only); Orders made; Next deadlines; Documents filed; Facts in time order; Open questions; Missing information.
- Exact items (dates, file numbers, section numbers, amounts) are fields. Each field is copied from a locked source and carries its doc_id and quote.
- A field with no source shows `NOT RECORDED`.
- Documents filed is an index: date, title, doc_id and sha256, sorted by date.
- The summary is built from `uclrcde_case_spine` (timeline rows, threads, `build_summary_packet`) and the OP-1-01 fact sheet.
Refuses: an unknown case. A field whose quote is not found in its locked source (`verify_quote_in_locked_document`) is shown as `NOT VERIFIED`, never dropped silently.
Tests: `test_op1_02_fixed_sections_and_sorted_index` (a made-up case with two locked documents); `test_op1_02_unverified_field_and_unknown_case` (a quote that doesn't match gives `NOT VERIFIED`; an unknown case is refused).
Done means: every exact item in a summary can be traced to a locked source, or says that it can't.
Not checked: whether the eight sections suit every BC family case type. Topic Flows (HV54, Slice 7) will tell.

#### OP-1-03: PACKET_LAYOUT_RULES_FIRST_QUESTION_LAST (HV21)
Function: `build_case_packet(db_path, case_id, question, rule_ids, need_date=None) -> dict`.
Does: Builds one packet in a fixed layout:
1. the rules (law units from `law_units_for_date` and `build_unit_packet`);
2. the case summary (OP-1-02);
3. the case memory (OP-1-04);
4. the facts in time order;
5. the sources;
6. the rules restated (each rule id with one line);
7. the question, last.

It returns `packet_text`, each section's start and end offsets, and the packet's sha256. The same inputs always give the same text and hash. The unit part still parses with `parse_unit_packet`, and replies are still checked with `check_oracle_reply`.
Refuses: `ready_to_answer` is false (OP-1-01); an empty question; personal information in the question that the privacy settings don't allow (`find_personal_information`); no rule found, which gives `CAN'T ANSWER` with the reason.
Tests: `test_op1_03_layout_order_and_stable_hash` (section headers in order; the same hash twice; `parse_unit_packet` reads the units); `test_op1_03_refuses_unsorted_or_empty` (an open `MORE_COMING`, an empty question, no rules).
Done means: every packet puts the whole case in front of the AI before the question, and restates the rules after the case, so the last question can't crowd out the context.
Not checked: how much the layout cuts drift with a real model. The test plan's turn-drift probes (HV20, HV32) measure it.

#### OP-1-04: CASE_MEMORY_FORCED_BY_THE_ENGINE (HV30)
Function: `case_memory_for_turn(db_path, case_id) -> dict` and `consolidate_case_memory(db_path, case_id) -> dict`.
Does: The case memory is a list of items, each holding a fact, its source doc_id and quote, added_at and a status.
- Items are made only from sorted facts (OP-1-01) and locked documents, never from an AI reply.
- `build_case_packet` always includes the memory. There is no setting, argument or screen to turn it off.
- `consolidate_case_memory` checks each item against its locked original. `SUPPORTED` items stay. An item whose quote isn't found becomes `UNSUPPORTED`, leaves the packet and stays in history. An item replaced by a later `CORRECTION` becomes `SUPERSEDED`.
- `case_memory_for_turn` runs `consolidate_case_memory` first, so the memory is checked every turn.
Refuses: an unknown case; an item whose source is an AI reply; any argument that would switch memory off (for example `enabled=False`).
Tests: `test_op1_04_memory_is_checked_and_always_injected` (three made-up items, one with a broken quote: two are in the packet, and the third is `UNSUPPORTED` and kept in history; a correction gives `SUPERSEDED`); `test_op1_04_refuses_ai_reply_memory_and_switch_off`.
Done means: the person never has to set up memory, and nothing reaches the AI as memory without a locked source.
Not checked: memory size limits on long cases. The test plan's compression probes (HV32) cover that.

#### OP-1-05: ONE_MEMORY_PER_CASE_AND_A_SMALL_PROFILE (HV34)
Function: `set_profile_value(db_path, key, value) -> dict`, `profile(db_path) -> dict`, and a read-only `case_memory` method added to the MCP request handler by append-only re-binding.
Does:
- Memory is kept per case: a packet for case A never holds case B's memory.
- The per-user profile accepts only `language`, `reading_level`, `text_size`, `device` and `answer_format`, and no case facts.
- The MCP method returns a case's OP-1-04 items with their status, behind the existing MCP checks. It never writes and is never the source of truth.
Refuses: a profile key outside the five; a profile value that holds personal information, a date, a file-number pattern or a money amount; any MCP call that would write memory.
Tests: `test_op1_05_profile_and_case_isolation` (two made-up cases); `test_op1_05_refuses_case_facts_in_profile_and_mcp_writes`.
Done means: case facts live only in their own case, and other tools can read the memory without changing it.
Not checked: whether five profile keys are enough. Add more only by a later add-only section.

Reviews: Claude's audit and "@codex review" before merge; Muse's post-merge audit after.

Not checked (owners):
- the legal content of every guide, deadline and statement (a lawyer);
- the real SOR-97-175 file parsed on the device (the Owner's first fetch);
- the encryption decision for case memory at rest (still open; no real case files go in until it is made).

UNDO: before merge, drop this section's commit. After merge, a later add-only section can withdraw, reorder or hold any batch here.
