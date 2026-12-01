# UCLRCDE product design, phone first (Claude, architect; 2026-12-01; draft 1 for the Owner to react to)
Why: before the finished product, decide how every feature fits on a small screen used with big fingers. We may start from what others did, but we don't copy it blindly. Each choice gets tested on the Owner's phone: quality, not claims (apccs RULEBOOK rule 34).

## Design rules (the "look contract", HV18)
1. One hand, big fingers. Every tap target is at least 48 × 48 px with 8 px between targets, and main actions sit in the bottom third of the screen.
2. One task per screen. At most two levels deep, a Back that always works, and no horizontal scrolling.
3. Words before icons. Every icon has a word label, and the reading level is about grade 6–8. Legal terms keep their exact words and get a "what this means" tap.
4. Large and clear. Text is 18 px by default and can grow to 24 px, with high contrast and no grey-on-grey. Cards are used instead of tables.
5. Every legal result carries its labels as word badges: NOT CHECKED, NOT FOUND, MISATTRIBUTED, STALE, "2 of 4 sources checked". Each badge has a tap for "why".
6. Always visible, short: "Information, not legal advice."
7. Works offline for everything stored on the phone, and says plainly when a step needs the internet.
8. Undo for every change; nothing is deleted without a second tap.
9. Practice mode: until the encryption decision is made, every screen that takes case details shows "Practice mode: use made-up details only."

## Screen map (5 bottom tabs)
1. **Today**
   - "What's next" card: the next deadline with its rule's own words, then the next step.
   - "Here's what I understood" card (HV41).
   - Case summary card (OP-1-02).
2. **Ask**
   - One big question box, with phone dictation (HV63).
   - Each message gets a chip: new fact / correction / question / more coming (OP-1-01). The person can change it with one tap.
   - The answer comes as cards: each point has its badges and a source chip. Tap a source to see the exact quote.
   - A "Check it yourself" link for each citation (HV75), and an "Other possible versions" card when facts are unclear (HV96).
3. **My case**
   - A timeline of facts, showing when each was recorded and when it happened (HV31).
   - Documents: locked originals, with evidence details (HV78).
   - Memory items, with status SUPPORTED / UNSUPPORTED / SUPERSEDED.
   - Deadlines, each with its rule's own words.
4. **Steps**
   - Topic Flows for each BC family case type (HV54).
   - Form interviews (HV58); draft checker and filing checklist (HV59).
   - Hearing preparation (HV60).
   - Court AI rules (HV76), and free court records at courthouse libraries (HV77).
5. **Tools**
   - Law lookup: BC Laws and federal law, by date.
   - Child support math, always labelled information only (HV56).
   - Court-day counter; citation checker (HV55, HV69, HV70).
   - Sources and free keys (SR-4); settings (text size, language, reading level).

## What to measure on the phone (pass lines are a first guess; adjust after the first test)
- Taps to reach the 6 main jobs from Today: ask a question, add a fact, see the next deadline, open a source quote, start a form, look up a law. Pass: 3 taps or fewer.
- Tap targets under 48 px: pass is zero.
- Words per screen at the default size: pass is 120 or fewer before scrolling.
- The Owner can do all 6 jobs with one thumb and no help: yes or no, with notes.
- Muse, as critic, lists what confused it.

## Task for the builder (Codex), plain wording
1. Make `ui/mockups/index.html`, `ui/mockups/mockups.css` and `ui/mockups/mockups.js` as new files. Together they form a clickable mockup of the 5 tabs above in a 360 × 740 phone frame, using made-up content only. Follow every design rule above, use no network, and put every screen of the map behind a working tab or tap. Show each badge type at least once.
2. Make `code/uclrcde_start.py` as a new file: one command (`python3 code/uclrcde_start.py`) that:
   - makes a private workspace folder outside the repository (default `~/uclrcde_data`);
   - starts the existing local server with `run_legal_server` on 127.0.0.1:8530, or the next free port;
   - prints the address to open in Chrome;
   - refuses any address other than 127.0.0.1;
   - shows the practice-mode line at start.
3. Add `code/test_uclrcde_start.py`. It must:
   - check the folder is outside the repository;
   - check that 127.0.0.1 is enforced and a non-loopback host is refused;
   - check the mockup files use no http/https links;
   - check every button and link in the mockup CSS has min-height ≥ 48px.
4. Add a short "Start on your phone" section to README.md: Termux steps (`pkg install python git`, clone, run the start command), opening the address in Chrome, and adding it to the home screen.
5. Run `python3 tools/run_all_tests.py`. Then open a draft pull request with screenshots of each tab at 360 px. Don't mark any pull request ready, merge it or close it (AGENTS.md: the Owner merges).

Not checked: whether Termux's Python version runs every module (the first real start is the check). This draft covers UCLRCDE. The APCCS phone screen (Mission Control) gets its own draft after the Owner reacts to this one.

## Owner's decisions, 2026-12-01 13:31 (this section wins where it differs from draft 1 above)
1. **Collecting is kept apart from preparing.** People dump questions, side thoughts, last-minute clarifications and corrections in one place: Collect, the old "Burner". Prepare is a separate area that turns what was collected into one clean, confirmed case. Only then does one clean packet go to the chatbot, so attention isn't diluted and the last question doesn't outweigh the rest. Nothing is sent to an AI from Collect.
2. **The engine is not a deadline manager.** People are responsible for their own dates; we can make dates easy to see, but that isn't what we're built for. So there is no "next deadline" home card. Deadline tools stay under Tools, with the line "You are responsible for your own dates", the rule's own words, and NOT CHECKED until a lawyer signs.
3. **The notice is one short line**, "Information, not legal advice", with a tap to read the full notice.
4. **Technical boxes** (Matter id, Procedure map id, chatbot instructions): the Owner will decide after seeing them. The mockup shows an "Advanced" switch with both states so he can compare.

## Screen map, draft 2 (replaces draft 1's tabs; 5 bottom tabs, in the order a person works)
1. **Collect** (opens first)
   - One big box: "Tell us anything: questions, facts, worries, corrections", with dictation.
   - Each message gets a chip: new fact / correction / question / more coming (OP-1-01). One tap changes it.
   - Side thoughts stay here and never reach the AI on their own.
   - A progress line, for example "12 items collected, 3 need sorting", with a button "Move to Prepare".
2. **Prepare** (the clean case)
   - Facts in time order, each with its source.
   - Documents (locked originals).
   - Case summary (OP-1-02); open questions and missing information.
   - An "Other possible versions" card where facts are unclear (HV96).
   - Memory items with their status.
   - The person confirms each part. The button "Ready to ask" stays off until nothing is unsorted.
3. **Ask**
   - Shows exactly what will be sent: rules first, the clean case, the question last (OP-1-03), plus the packet receipt of what was left out (HV90).
   - Answers come as cards with word badges and source chips (tap a chip for the exact quote).
   - A "Check it yourself" link for each citation (HV75).
   - A follow-up goes back to Collect, so the clean case stays clean.
4. **Steps**: Topic Flows by BC family case type, form interviews, draft checker and filing checklist, hearing preparation, court AI rules, free court records.
5. **Tools**
   - Law lookup (BC and federal, by date).
   - Child support math (information only).
   - Court-day counter and deadline rules, both carrying "You are responsible for your own dates".
   - Citation checker.
   - Sources and free keys.
   - Settings (text size, language, reading level).
   - The Advanced switch.

## Changes to the builder task
- Item 1 builds the draft-2 map, with Collect as the first screen. It shows the notice as one line with a tap, and shows the Advanced switch in both states.
- Measures: the 6 main jobs become dump a thought, sort an item, confirm the clean case, send a clean question, open a source quote, look up a law. Each should take 3 taps or fewer.
