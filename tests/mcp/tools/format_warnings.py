"""G3/TC-906 (F03): the ``formats`` answer now leads with the known defects that concern formats. The tests of what
the answer says AFTER that block (README statements, README sections, explicit absences) read it through here, so
they keep guaranteeing exactly what they did; ``tests/deploy/test_review4_ledger.py`` pins the block itself."""

from __future__ import annotations

import dataclasses

from foss_mcp.mcp.tools.get_product_reference import NotAvailable, ReferenceContent

HEADING_START = "WARNING - known defects of this library"


def without_format_warnings(result: ReferenceContent | NotAvailable) -> ReferenceContent | NotAvailable:
    """*result* without the leading defect block of a ``formats`` answer. An answer made only of that block and
    the reason there is nothing else becomes the ``NotAvailable`` it extends."""
    if not isinstance(result, ReferenceContent) or not result.text.startswith(HEADING_START):
        return result
    assert result.section == "formats"
    block, separator, rest = result.text.partition("\n\n")
    assert separator and block.count("\n- Known hazard (verified by this project)") >= 1
    if not result.untrusted_upstream_content:
        return NotAvailable(result.section, rest.removesuffix("."))
    return dataclasses.replace(result, text=rest)
