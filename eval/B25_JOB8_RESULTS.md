# B25 job 8 (apccs #604): six research ideas, tried with and without

Made-up questions only. The ten items in the existing gold set were
written to exercise the software, so they are not reported here as
accuracy.

## The pass lines (written before the first run; they do not move)

**Idea 1 — search by passage instead of by exact phrase.**
Measure: right passage found, on at least 20 new made-up questions
whose answers sit inside long papers.
Pass line: on the 24 new questions in `b25_job8_questions.py`, KEEP if
the passage arm's top result is the right document AND the right
section on at least 20 of 24, AND it beats the exact-phrase arm's
right-document rate by at least 25 percentage points, AND
`compare_arms` (accuracy, paired) returns IMPROVEMENT. DROP if the
passage arm's right-passage rate is below the exact-phrase arm's
right-document rate. Anything else is UNDECIDED. (The arms are scored
the way each is really used: today's search returns documents, so it
scores a point when the right document is anywhere in its hits; the
passage arm must name the right passage itself.)

**Idea 2 — sources sorted by legal rank before the AI reads them.**
Measure: how often the lower-ranked source wrongly wins.
Pass line: on at least 20 questions, each with a governing
higher-ranked source and a plausible lower-ranked decoy, KEEP if
sorting by legal rank before the AI reads cuts wrong-wins by at least
half versus the unsorted order AND `compare_arms` (accuracy, paired)
returns IMPROVEMENT. DROP if wrong-wins increase. Anything else is
UNDECIDED.

**Idea 3 — a handover that carries the decision, what was rejected and
why.** Measure: how often the next session reopens a settled question.
Pass line: over at least 20 settled-question handovers, KEEP if the
next session reopens at most 1 in 20 with the handover AND at least 10
percentage points fewer than without it. DROP if reopens increase.
Anything else is UNDECIDED.

**Idea 4 — standing rules kept outside the chat and checked before
each answer.** Measure: rules broken in 30 answers.
Pass line: KEEP if rules broken fall by at least half versus the
no-check arm over the same 30 answers, with no answer lost (all 30
still answered or honestly refused). DROP if rules broken increase or
answers are lost. Anything else is UNDECIDED.

**Idea 5 — a new key word in a reading sends it to a person or a
second reader.** Measure: wrong readings caught, and good ones stopped
for nothing.
Pass line: over at least 20 readings with planted errors and 20 clean
readings, KEEP if at least 80% of the wrong readings are caught AND at
most 10% of the good readings are stopped. DROP if fewer than half the
wrong readings are caught OR more than a quarter of the good readings
are stopped. Anything else is UNDECIDED.

**Idea 6 — a small decision model for sorting messages
(`uclrcde_decisions` has the door).** Measure: right labels, against
today's plain rules.
Pass line: on at least 30 made-up messages with known right labels,
KEEP if the model labels at least 5 percentage points more messages
right than today's plain rules AND `compare_arms` (accuracy, paired)
returns IMPROVEMENT. DROP if it labels fewer right. Anything else is
UNDECIDED.

## Results

Run on the branch of this pull request after the pass lines above
were already in it. Raw answers: `b25_job8_raw.json`.

**Idea 1 ran.** On the 24 new questions, today's exact-phrase search
found the right document on **0 of 24**: none of the phrases a person
would type from their own question appears word-for-word in the
papers (the arm itself works — word-for-word phrases from the papers
do hit; checked by hand). Passage search named the right passage —
right document AND right section, top result — on **22 of 24**. Its
two misses named the right document with the wrong section: J8-Q08
(kept-book question; it picked section 7, picture books, over section
3, due back) and J8-Q13 (snow route signs; it picked section 11 over
section 1). `compare_arms` (accuracy, paired, 24 pairs): failure
rates 1.0 vs 0.0833, difference 91.67 pp, McNemar 22 discordant pairs
all one way, p ≈ 4.8e-07, verdict IMPROVEMENT. Against the pass line
written before the run — at least 20 of 24, at least 25 pp ahead,
IMPROVEMENT — idea 1 passes on every part: **KEEP**. Follow-up: per
the issue, an idea that wins without making anything else worse gets
its own follow-up job — connecting passage search to the live search
path is that follow-up, not part of this job.

**Ideas 2–6 did not run: no free AI lane is available.** They need an
AI; the only AI connector on this machine is DeepSeek, which this
batch must never use, and no free-lane keys (Z.ai, Groq, Qwen) are
present in the environment — the Owner has said the free keys are a
later step. Their pass lines above are recorded and do not move; each
is UNDECIDED and waiting, exactly as the issue orders ("do idea 1 and
say which ideas are waiting"). Waiting: ideas 2, 3, 4, 5 and 6.

| No. | Idea | Questions | Without | With | Cost (tokens / time) | Verdict |
|---|---|---|---|---|---|---|
| 1 | Passage search vs exact phrase | 24 | 0/24 right document | 22/24 right passage | 0 tokens / 0.036 s vs 0.058 s | KEEP |
| 2 | Sources sorted by legal rank | not run | — | — | — | UNDECIDED (waiting for a free AI lane) |
| 3 | Handover carries decision + rejected + why | not run | — | — | — | UNDECIDED (waiting for a free AI lane) |
| 4 | Standing rules checked before each answer | not run | — | — | — | UNDECIDED (waiting for a free AI lane) |
| 5 | New key word sends a reading to a second reader | not run | — | — | — | UNDECIDED (waiting for a free AI lane) |
| 6 | Small decision model for sorting messages | not run | — | — | — | UNDECIDED (waiting for a free AI lane) |
