# UCLRCDE

Canadian legal research engine for people who represent themselves in court. A separate project from APCCS.

Private. Made-up data only: no real names, case numbers or client details.

## What it will do

Batches 29, 35 and 36 (instructions 141–145 and 171–180) build the first version, all with Python alone so it runs on an ordinary phone:

- a register of your matters, a dated timeline of filings, and a locker for source documents with exact quote lookup;
- a point-by-point response drafter with exhibit stamps, a one-page brief to hand a lawyer, and a word-for-word quote checker;
- a map of which court comes next, a deadline calculator, plain-English form and service checklists, proof-of-service records, a two-sided issue table, a numbered exhibit book and warnings when you urgently need duty counsel;
- an exportable case binder and a local workspace page you open in your browser.

Everything it produces is procedural legal information, not legal advice.

## How a batch of work goes through

1. The architect (Gemini) plans the batches. They are kept, word for word, in the APCCS queue (`plan/QUEUE.md` in `someonee12345678-hue/apccs`).
2. A scheduled Claude run builds the next batch and opens a pull request here, following the APCCS `BUILDER_RUNBOOK.md` and this repository's `AGENTS.md`.
3. GitHub runs two checks on its own servers, which uses no phone battery:
   - **UCLRCDE tests** runs every test file.
   - **UCLRCDE guard** confirms no protected file was touched, existing code only grew, and no test was removed.
4. Both green ✅ → the owner taps **Merge**. That merge is the acceptance. Anything red ❌ → don't merge; the next run looks at it.
5. To stop the builder everywhere, add a file named `STOP` to apccs `main`, or open an issue in apccs whose title starts with `STOP`.

## What is in this repository

| Path | What it is |
|---|---|
| `code/` | The engine and its tests. Code only grows. |
| `ui/` | The local workspace page (arrives in Batch 36). |
| `plan/` | Where this repository's batches are planned. Only grows. |
| `tools/run_all_tests.py` | Runs every check. GitHub uses it; anyone can run it by hand. |
| `.github/workflows/` | The two GitHub checks. |
| `AGENTS.md` | The rules every builder AI must follow here. |
| `.gitignore` | Keeps database files out of GitHub. |

## Start on your phone

1. Open Termux and run these commands. GitHub access to this repository is needed for the clone.

   ```sh
   pkg install python git
   pkg install sqlcipher && pip install sqlcipher3
   git clone https://github.com/someonee12345678-hue/uclrcde.git
   cd uclrcde
   python3 code/uclrcde_start.py
   ```

2. Open the address printed in Termux in Chrome. Leave Termux running while you use the page.
3. In Chrome, open the menu and tap **Add to Home screen**. Use made-up details in practice mode.
