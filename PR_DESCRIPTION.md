# Add the five-tab legal workspace at /app2.html

The original page remains at / and the installed manifest still opens it. The second page opens Collect and uses the existing local server, matter list, Burner notes and handoff, OP-1 sorter, memory, case summary and spine, Oracle prompt and answer checks, and registered route, creator, forms, review and guide screens. The route already provides the filing checklist. Tools calls existing local law, support, deadline and citation functions and links to the existing source setup.

New work includes the page, local request adapters, links between Burner notes and locked messages, a local Oracle guide included in clean exports, and checks for changed packets. No AI connection is made. A person must copy the preview and paste it in a separate chat. The user must already have a registered matter.

## Tap audit

These are control counts traced in the page, starting at Collect with a selected matter. They exclude typing, field focus, scrolling and actions outside this app. They are not physical phone measurements.

| Job | Controls in order | Taps |
|---|---|---|
| Dump a thought | Save thought | 1 |
| Sort an item | Choose a type, with an earlier fact selection for corrections | 1 or 3 |
| Confirm a sorted case | Prepare, Ready to ask | 2 |
| Hand off a clean question after confirmation | Ask, Preview packet, Copy for manual sending | 3 to copy |
| Open a source quote after confirmation | Ask, Preview packet, Check it yourself | 3 |
| Look up a law | Tools, Look up a law with default BC library | 2 |

Full sending is outside the app. The three-tap goal is unverified for end-to-end jobs. Changing the library, filling fields and preparing the case add interactions.

## Limits for review

- Sorting locks the classification under OP-1. Reclassifying a locked item in place is unavailable. Prepare confirms the whole summary together. The summary and some tool outputs still show structured data. No separate alternative versions card was added.
- The local packet uses the Oracle evidence and answer form, with the confirmed case before the final question. Open questions and the Burner log are excluded. The receipt is explanatory text. Source chips show the package snippets.
- Advanced toggles matter IDs and explanatory text. Procedure map inputs remain visible where needed. Settings offers large text. Language and reading level controls remain outstanding. Dictation uses the device keyboard.
- The BC lookup checks stored section dates. The federal lookup uses stored versions. No external sources are fetched.
- No batch number or canary was supplied for this directed change. The test class uses UI2Draft and prints the tab order.

## Verification

The four new tests passed directly and from an extracted clean ZIP. JavaScript syntax and git diff whitespace checks passed. The sandbox denied socket creation for loopback tests. The unrestricted rerun could not obtain approval. Browser interaction and live HTTP serving remain unverified.

## UCLRCDE checks

**Result: BLOCKED. Do not merge.**

| Check | Result | Detail |
|---|---|---|
| Tests in test_gold_report.py | ✅ pass | passed in 0.5s |
| Tests in test_uclrcde_answer_gate.py | ✅ pass | passed in 0.7s |
| Tests in test_uclrcde_backup.py | ✅ pass | passed in 0.3s |
| Tests in test_uclrcde_bclaw.py | ✅ pass | passed in 0.3s |
| Tests in test_uclrcde_blocks.py | ✅ pass | passed in 0.2s |
| Tests in test_uclrcde_cards.py | ✅ pass | passed in 0.3s |
| Tests in test_uclrcde_case_spine.py | ✅ pass | passed in 0.3s |
| Tests in test_uclrcde_clerk.py | ✅ pass | passed in 0.2s |
| Tests in test_uclrcde_core.py | ✅ pass | passed in 0.2s |
| Tests in test_uclrcde_court_days.py | ✅ pass | passed in 0.3s |
| Tests in test_uclrcde_courts.py | ✅ pass | passed in 0.1s |
| Tests in test_uclrcde_database.py | ✅ pass | passed in 0.4s |
| Tests in test_uclrcde_decisions.py | ❌ fail | FAILED in 0.1s |
| Tests in test_uclrcde_evidence.py | ✅ pass | passed in 0.2s |
| Tests in test_uclrcde_filing.py | ❌ fail | FAILED in 0.1s |
| Tests in test_uclrcde_gold_set.py | ✅ pass | passed in 0.4s |
| Tests in test_uclrcde_law_math.py | ❌ fail | FAILED in 0.1s |
| Tests in test_uclrcde_library.py | ✅ pass | passed in 0.4s |
| Tests in test_uclrcde_links.py | ✅ pass | passed in 0.2s |
| Tests in test_uclrcde_mcp.py | ✅ pass | passed in 1.1s |
| Tests in test_uclrcde_oracle.py | ✅ pass | passed in 0.2s |
| Tests in test_uclrcde_oracle_engine.py | ✅ pass | passed in 1.0s |
| Tests in test_uclrcde_p0_audit_fix.py | ✅ pass | passed in 0.1s |
| Tests in test_uclrcde_p0_search.py | ✅ pass | passed in 0.1s |
| Tests in test_uclrcde_packet.py | ✅ pass | passed in 0.4s |
| Tests in test_uclrcde_phone.py | ✅ pass | passed in 0.1s |
| Tests in test_uclrcde_position_bias.py | ✅ pass | passed in 0.0s |
| Tests in test_uclrcde_privacy.py | ✅ pass | passed in 0.1s |
| Tests in test_uclrcde_procedure.py | ✅ pass | passed in 0.2s |
| Tests in test_uclrcde_routes.py | ✅ pass | passed in 0.1s |
| Tests in test_uclrcde_setup.py | ✅ pass | passed in 0.4s |
| Tests in test_uclrcde_source_registry.py | ❌ fail | FAILED in 27.6s |
| Tests in test_uclrcde_sources.py | ❌ fail | FAILED in 0.1s |
| Tests in test_uclrcde_start.py | ❌ fail | FAILED in 0.1s |
| Tests in test_uclrcde_ui.py | ❌ fail | FAILED in 10.3s |
| Tests in test_uclrcde_ui_corrections.py | ❌ fail | FAILED in 10.5s |
| Tests in test_uclrcde_ui_creator.py | ✅ pass | passed in 0.2s |
| Tests in test_uclrcde_ui_folder_check.py | ✅ pass | passed in 0.1s |
| Tests in test_uclrcde_ui_forms.py | ✅ pass | passed in 0.2s |
| Tests in test_uclrcde_ui_guide.py | ✅ pass | passed in 0.3s |
| Tests in test_uclrcde_ui_review.py | ✅ pass | passed in 0.3s |
| Tests in test_uclrcde_ui_route.py | ✅ pass | passed in 0.4s |

