"""B25 job 8 (apccs #604), idea 1 runner — command line wrapper.

The runner itself lives in code/uclrcde_b25_job8.py (so the suite test
can run it standalone from code/ alone). This wrapper keeps the
documented command working:

    python3 eval/b25_job8_run.py

It runs both arms on the 24 new made-up questions and writes the raw
answers to eval/b25_job8_raw.json. No AI runs; made-up data only.
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "code"))

from uclrcde_b25_job8 import main  # noqa: E402

if __name__ == "__main__":
    raise SystemExit(main())
