# First offline gold evaluation

On 2026-12-16 the engine matched both the label and the first source on **10 of 10** original synthetic questions. No items missed. It returned four VERIFIED, three NEEDS VALIDATION and three CAN'T ANSWER labels. The software-share meter read **96.61%** (57 of 59 counted decisions). The fixture supplies two AI-labelled answers. No AI ran. The meter excludes the person-supplied answer.

The independent baseline takes the first document containing any supplied phrase, ignoring case. It accepts a hit as VERIFIED and otherwise returns CAN'T ANSWER. It uses neither the search manager nor the answer gate. It matched **4 of 10**, missing GS-03, GS-04, GS-05, GS-07, GS-09 and GS-10. Its meter read 83.33%. It counts one lookup per question plus supplied answer authorship. The engine counts more steps per question, so the percentages describe decision counts, not accuracy.

After adding twenty questions and three synthetic documents, the engine matched **30 of 30** and literal lookup matched **19 of 30**. These synthetic checks do not establish accuracy on real matters.

Run `python3 code/gold_report.py` for the original ten or add `--extended` for all thirty. Each invocation adds a paired record to `eval/gold_runs.json`. The first historical record predates the baseline.

The sandbox blocked local server sockets and writing the GitHub step summary. Git commits and GitHub publication were unavailable in this session. The table below comes from `python3 tools/run_all_tests.py`.

## UCLRCDE checks

**Result: BLOCKED. Do not merge.**

| Check | Result | Detail |
|---|---|---|
| Tests in test_gold_report.py | ✅ pass | passed in 0.4s |
| Tests in test_uclrcde_answer_gate.py | ✅ pass | passed in 0.3s |
| Tests in test_uclrcde_backup.py | ✅ pass | passed in 0.2s |
| Tests in test_uclrcde_bclaw.py | ✅ pass | passed in 0.4s |
| Tests in test_uclrcde_blocks.py | ✅ pass | passed in 0.2s |
| Tests in test_uclrcde_cards.py | ✅ pass | passed in 0.4s |
| Tests in test_uclrcde_case_spine.py | ✅ pass | passed in 0.4s |
| Tests in test_uclrcde_clerk.py | ✅ pass | passed in 0.2s |
| Tests in test_uclrcde_core.py | ✅ pass | passed in 0.2s |
| Tests in test_uclrcde_court_days.py | ✅ pass | passed in 0.2s |
| Tests in test_uclrcde_courts.py | ✅ pass | passed in 0.2s |
| Tests in test_uclrcde_database.py | ✅ pass | passed in 0.3s |
| Tests in test_uclrcde_decisions.py | ❌ fail | FAILED in 0.1s |
| Tests in test_uclrcde_evidence.py | ✅ pass | passed in 0.4s |
| Tests in test_uclrcde_filing.py | ❌ fail | FAILED in 0.1s |
| Tests in test_uclrcde_gold_set.py | ✅ pass | passed in 0.7s |
| Tests in test_uclrcde_law_math.py | ❌ fail | FAILED in 0.2s |
| Tests in test_uclrcde_library.py | ✅ pass | passed in 0.2s |
| Tests in test_uclrcde_links.py | ✅ pass | passed in 0.3s |
| Tests in test_uclrcde_mcp.py | ✅ pass | passed in 0.8s |
| Tests in test_uclrcde_oracle.py | ✅ pass | passed in 0.2s |
| Tests in test_uclrcde_oracle_engine.py | ✅ pass | passed in 1.2s |
| Tests in test_uclrcde_p0_audit_fix.py | ✅ pass | passed in 0.2s |
| Tests in test_uclrcde_p0_search.py | ✅ pass | passed in 0.2s |
| Tests in test_uclrcde_packet.py | ✅ pass | passed in 0.7s |
| Tests in test_uclrcde_phone.py | ✅ pass | passed in 0.1s |
| Tests in test_uclrcde_privacy.py | ✅ pass | passed in 0.3s |
| Tests in test_uclrcde_procedure.py | ✅ pass | passed in 0.3s |
| Tests in test_uclrcde_routes.py | ✅ pass | passed in 0.1s |
| Tests in test_uclrcde_setup.py | ✅ pass | passed in 1.1s |
| Tests in test_uclrcde_source_registry.py | ❌ fail | FAILED in 37.7s |
| Tests in test_uclrcde_sources.py | ❌ fail | FAILED in 0.1s |
| Tests in test_uclrcde_start.py | ❌ fail | FAILED in 0.2s |
| Tests in test_uclrcde_ui.py | ❌ fail | FAILED in 10.4s |
| Tests in test_uclrcde_ui_corrections.py | ❌ fail | FAILED in 10.8s |
| Tests in test_uclrcde_ui_creator.py | ✅ pass | passed in 0.3s |
| Tests in test_uclrcde_ui_folder_check.py | ✅ pass | passed in 0.2s |
| Tests in test_uclrcde_ui_forms.py | ✅ pass | passed in 0.3s |
| Tests in test_uclrcde_ui_guide.py | ✅ pass | passed in 0.5s |
| Tests in test_uclrcde_ui_review.py | ✅ pass | passed in 0.5s |
| Tests in test_uclrcde_ui_route.py | ✅ pass | passed in 0.6s |

