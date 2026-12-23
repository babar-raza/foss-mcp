"""Opt-in real-repository regression for Java records (TC-168, marker ``live`` per TC-216).

Marked ``live``: it needs network access and an explicit opt-in (``FOSS_MCP_NETWORK_TESTS=1``).
Without the opt-in it is deselected at collection (absent from the run, not skipped, and counted
in the terminal summary). It is not part of the offline gate; the offline synthetic tests live
in test_api_surface_java.py.
"""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest
from tree_sitter_language_pack import get_parser

from foss_mcp.extraction.tree_sitter_engine import api_surface

LIVE_REPO = "https://github.com/aspose-slides-foss/Aspose.Slides-FOSS-for-Java.git"
LIVE_COMMIT = "620a2614418854b4a18966a361e6907ddc88c7cb"


@pytest.mark.live
def test_java_record_live_regression(tmp_path: Path) -> None:
    assert shutil.which("git") is not None, "the live regression needs git on PATH"
    clone = tmp_path / "slides-java"
    subprocess.run(
        ["git", "clone", "--filter=blob:none", "--no-checkout", LIVE_REPO, str(clone)],
        check=True,
    )
    subprocess.run(["git", "-C", str(clone), "checkout", LIVE_COMMIT], check=True)
    package = clone / "src" / "main" / "java"
    # Relationship lives in org.aspose.slides.foss.internal.opc, which the production default
    # excludes ("internal" segment). Disable that filter here so the record-scoping defect is
    # observable on Relationship as well as FontData.
    types, *_ = api_surface.extract_api_surface(
        get_parser("java"), "java", package, clone, "slides", excluded_package_segments=frozenset()
    )
    names = {t["name"]: t for t in types}
    assert names["Relationship"]["kind"] == "record_declaration"
    assert names["FontData"]["kind"] == "record_declaration"
    # TC-916: ["getFontName", "getFontName"] -> ["FontData", "getFontName", "getFontName", "fontName"].
    # FontData is a record with one component (fontName), a compact canonical constructor, and two
    # explicitly-declared getFontName overloads. Since TC-557 (7f5da701), the extractor also serves the
    # canonical constructor (named after the record, is_constructor=True) and one synthesized component
    # accessor per component (modifiers=["implicit"], JLS 8.10.3/8.10.4) as members; the two explicit
    # getFontName overloads are unchanged and still appear in source order.
    assert [m["name"] for m in names["FontData"]["methods"]] == [
        "FontData",
        "getFontName",
        "getFontName",
        "fontName",
    ]
    stray = {t["name"] for t in types if t.get("kind") == "function"}
    assert "getFontName" not in stray
    assert "Relationship" not in stray
