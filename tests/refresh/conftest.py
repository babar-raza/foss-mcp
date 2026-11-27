"""``scripts/refresh`` is not a package of ``src``: put it on the import path before any refresh test imports it."""

from __future__ import annotations

import sys
from pathlib import Path

REFRESH_DIR = Path(__file__).resolve().parents[2] / "scripts" / "refresh"
if str(REFRESH_DIR) not in sys.path:
    sys.path.insert(0, str(REFRESH_DIR))
