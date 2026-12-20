"""Vercel's entry point: every path is rewritten here (vercel.json) and served
by the one FastAPI app."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from chatwatch.web import app  # noqa: E402,F401
