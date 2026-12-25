"""B25 job 8 (apccs #604), idea 1: the new made-up questions.

The canonical questions, papers and runner live in
code/uclrcde_b25_job8.py — they moved there so the suite test can run
standalone from code/ alone (the source registry's clean-copy proof
runs every test in a copy holding only code/ and ui/). This file
re-exports them unchanged: the same 24 questions the pass lines in
B25_JOB8_RESULTS.md were written against, word for word.

Made-up data only. Four new long made-up papers, each with twelve
sections; the answer to each question sits inside one section. These
questions are new for this job: they are not the B22 passage questions
and not the gold set. Each question carries the short phrase a person
might type into today's exact-phrase search.
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "code"))

from uclrcde_b25_job8 import FILLER, LONG_DOCS, QUESTIONS, long_text  # noqa: E402,F401
