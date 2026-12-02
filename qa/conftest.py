"""Top-level conftest for the qa/ test tree.

Adds the backend source root to sys.path so tests can `from app.xxx import ...`
exactly as they would when running from inside backend/. This is the single
piece of glue that lets qa/automation/backend/ live outside backend/ without
copying or rewriting every import.
"""
from __future__ import annotations

import sys
from pathlib import Path

_BACKEND_SRC = Path(__file__).resolve().parent.parent / "backend"
if str(_BACKEND_SRC) not in sys.path:
    sys.path.insert(0, str(_BACKEND_SRC))
