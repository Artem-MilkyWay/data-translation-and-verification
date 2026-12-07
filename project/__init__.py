"""Funny compiler. Reuse the frontend and IR infrastructure from HW3/HW4."""

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
for homework in ("hw3", "hw4"):
    sys.path.insert(0, str(ROOT / homework))
