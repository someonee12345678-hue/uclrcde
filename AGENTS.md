# Rules for any AI building in this repository

Claude and any other coding agent must follow this file exactly.

**Merging (Owner, 25 Dec 2026: "I don't want that rule").** A builder bot may mark its own pull request ready for review when its work is done. It never merges by hand, pushes to `main`, force-pushes, deletes `main` or approves its own work. The auto-merge gate (`.github/workflows/auto-merge-gate.yml`) merges it, and only when all of these hold:
- the branch name starts with an approved bot prefix listed in `.github/approved-bots.txt`, and it comes from this repository, not a fork;
- every check on the newest commit is green, including both required checks, and the tests really ran (a test file that ran 0 tests fails, see `tools/run_all_tests.py`);
- the branch is up to date with `main`;
- `main` keeps its protection: no force-push, no deletion, changes only through pull requests.

Pull requests that change protected files (`.github/`, `tools/`, `AGENTS.md`, `CLAUDE.md`, `.gitignore`) still wait for the Owner's merge, so the gate can never change its own rules.

## The project

UCLRCDE is the owner's Canadian legal research engine for people who represent themselves in court. It is a separate project from APCCS (Constitution Amendment 1, approved by the owner on 2026-10-29). It must stay low-entry: it runs on an ordinary, cheap phone or computer with Python and nothing else, with no AI and no internet needed.

It is a Python library plus a small local web page: Python 3.11 or newer, standard library only. The code lives in `code/`, every `code/test_*.py` file is a test file, and the web page lives in `ui/`.

Work arrives in batches of five numbered instructions. They are planned in one place, the APCCS queue (`plan/QUEUE.md` in `someonee12345678-hue/apccs`). A batch is built here only when that queue names this repository as the batch's target and `PROJECTS.md` on apccs `main` says this repository is ready for the builder. A scheduled builder run follows `BUILDER_RUNBOOK.md` in apccs, with this file's rules for anything done here.

## Hard rules

1. **Never edit, rename or delete** anything in `.github/` or `tools/`, or `AGENTS.md`, `CLAUDE.md` and `.gitignore`. A guard check blocks any pull request that does. Changes to these come only from the owner.
2. **`plan/` only grows.** Existing text is never changed.
3. **Code files are append-only.** New code for a batch is added to the end of the module the queue names for that batch (for Batches 29, 35 and 36: `code/uclrcde_core.py`). Every existing byte stays exactly as it is. New files are fine, and a file declared frozen is never changed again.
4. **Tests only grow.** A batch's tests go in one new test class named `UclrcdeBatch<NN>Tests` (for example `UclrcdeBatch29Tests`) in the matching test file (for example `code/test_uclrcde_core.py`), inserted just before its final `if __name__ == "__main__":` block, which must stay last. Never remove or rename an existing test.
5. **Standard library only.** No `pip install`, no new dependencies, and no network calls except to `127.0.0.1` inside tests. Tests write only inside temporary folders. **One exception, for encryption only (Owner's decision, 25 Dec 2026):** the vault module `code/uclrcde_vault.py` may use SQLCipher — the Termux package `sqlcipher` and one Python binding (`sqlcipher3`) — and nothing else outside the standard library, and only to open, migrate, snapshot and restore the encrypted case database. Any other use, or any other dependency, still breaks this rule.
6. **A separate project.** Never import APCCS code (`apccs_core`, `apccs_q1_part2`, `apccs_q1_part3` or any other `apccs` module). Copy code in from another project only after the Constitution's section 11 checks (relevance, ownership, compatibility, security). A setup test checks the imports on every run.
7. **Every test file must run on its own** as `python3 test_<name>.py` from the `code/` folder and exit with a non-zero code if any test fails.
8. **Tests must check real behaviour.** Each instruction gets at least one test of normal use and one of bad input. Name tests after their instruction number, for example `test_141_...`. Never write a test that always passes.
9. **No fake work and nothing destructive:** no placeholder or stub functions, no padding comments, no `eval` or `exec`, no destructive SQL statement anywhere (no `DROP TABLE`), and no deleting files outside temporary folders. To test that destructive SQL is blocked, call the SQLite authorizer with `sqlite3`'s action codes (for example `sqlite3.SQLITE_DROP_TABLE`) and check that it returns `sqlite3.SQLITE_DENY`; never write the statement itself.
10. **Canary:** each batch's test class prints that batch's canary line (for example `Canary check: T = W -> compass`) when it runs.
11. **Made-up data only. This is a legal tool, so this rule is strict.** No real people's names, real case or court file numbers, real addresses, phone numbers or email addresses, and no client details, in code, tests, examples, the web page or pull requests. Use obviously invented data such as `Jane Roe`, `John Doe`, `MATTER-SYNTH-0001` and `person@example.com`. Never commit a database file; `.gitignore` keeps them out. No secrets: no API keys, passwords, tokens or keystore files.
12. **Information, not advice.** Briefs, checklists and the web page carry the plan's notice that the output is procedural legal information, not legal advice. Never invent a law, rule, case or citation: cite only what is stored and verified in the engine's own database.
13. **Do only what was asked.** Build the instructions as worded in the queue. If the wording is missing, unclear or can't be done within these rules, say so in the pull request instead of guessing.

## Before you finish

Run this from the repository root and put its summary table in the pull request description:

```
python3 tools/run_all_tests.py
```

Each test file should finish in about 5 seconds on GitHub; if one grows past that, report the real time honestly. Never report a result you did not see.

## Read first (added 2026-11-05 with the Owner's tap)

Before any work, read `plan/RULEBOOK.md` and `plan/QUESTION_LEDGER.csv` in the apccs repository (someonee12345678-hue/apccs). If a ledger row answers your question, use it instead of asking the Owner.
