"""Security suite conftest — reuses the backend conftest fixtures.

The backend conftest already inserts backend/ into sys.path via the qa/
top-level conftest, so simple `from app.xxx import ...` works here. We
load the backend conftest module by file path so its fixtures are reused
without duplication, regardless of how pytest discovers conftest.py files.
"""
from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

_BACKEND_CONF_PATH = Path(__file__).resolve().parent.parent / "backend" / "conftest.py"
_spec = importlib.util.spec_from_file_location("qa_backend_conftest", _BACKEND_CONF_PATH)
_module = importlib.util.module_from_spec(_spec)  # type: ignore[arg-type]
sys.modules["qa_backend_conftest"] = _module
_spec.loader.exec_module(_module)  # type: ignore[union-attr]

# Re-export the fixtures so pytest sees them in this conftest's namespace.
db_session = _module.db_session  # type: ignore[attr-defined]
test_client = _module.test_client  # type: ignore[attr-defined]
test_user = _module.test_user  # type: ignore[attr-defined]
super_admin_client = _module.super_admin_client  # type: ignore[attr-defined]
create_tables = _module.create_tables  # type: ignore[attr-defined]
