"""Offline tests against the committed pdf/go fixture - no network, no live clone.

``gatectl`` verifies this card with the network proxied to a dead port (TC-038 sets
``network: false``), so nothing here may reach out; everything is read from the fixture
``run_extraction.py`` already produced and committed at
``tests/fixtures/pdf_go/api_surface.json``.

Like rust (and unlike python), "go" is not special-cased in
``run_extraction._LANGUAGE_BY_PLATFORM`` and goes through the ordinary tree-sitter path
(grammar name literally ``"go"``) via ``tree_sitter_engine.api_surface``. Its ``language``
field reads literally ``"go"``, and the observed ``kind`` vocabulary among the reduced fixture
is the tree-sitter Go grammar's own node-type names: ``{"type_spec", "function"}`` - Go has no
class/struct/enum/trait keywords of its own, so every named type declaration (struct, interface,
or defined type) surfaces as ``type_spec`` and every func declaration (free function or method
with a receiver) surfaces as ``function``.

The committed fixture is the COMPLETE exported surface (re-extracted by TC-550 with the cap raised
to the total, 357 entries): ``truncated`` is ``False``.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

import yaml

FIXTURE = Path(__file__).parents[1] / "fixtures" / "pdf_go" / "api_surface.json"
MANIFEST = Path(__file__).parents[2] / "config" / "products" / "pdf" / "go.yaml"

_COMMIT_SHA = re.compile(r"^[0-9a-f]{40}$")


def _load_fixture() -> dict:
    return json.loads(FIXTURE.read_text(encoding="utf-8"))


def test_the_fixture_parses_and_has_the_expected_shape() -> None:
    data = _load_fixture()
    assert isinstance(data, dict)
    assert isinstance(data["types"], list)
    assert data["language"] == "go"


def test_the_fixture_records_the_exact_source_commit_and_repository() -> None:
    data = _load_fixture()
    assert _COMMIT_SHA.match(data["source_commit"]), data["source_commit"]
    # Recorded from the real live clone that produced this fixture (regenerated under
    # TC-262 with TC-252's centrality-ranked reduce_fixture() - the repository had advanced
    # past the old, pre-TC-252 pin, so this is a fresh commit, not the stale one) -
    # re-verify by hand with
    # `git ls-remote https://github.com/aspose-pdf-foss/Aspose-PDF-FOSS-for-Go` if this ever
    # needs re-pinning; do not change it to make a test pass.
    # G3/TC-910: re-indexed from cdf43df1 (v0.18.0) to baac2dc0 (tag v0.20.3), re-checked live
    # against the real repository's tags at dispatch time, 2026-12-22.
    assert data["source_commit"] == "91dec40a431f7b87d7edc13113618c810c692d88"
    manifest = yaml.safe_load(MANIFEST.read_text(encoding="utf-8"))
    assert data["source_repository"] == manifest["repository"]


def test_the_fixture_is_non_empty_and_complete() -> None:
    data = _load_fixture()
    assert len(data["types"]) > 0
    assert data["reduced_type_count"] == len(data["types"])
    # re-extracted by TC-550: the Go extractor (TC-525) drops the methods of unexported receivers and the
    # _test.go files, so the exported surface at the pin is 357 entries (259 types and 98 package
    # functions), all kept: the fixture is complete (was 300 of 2313).
    # TC-535: 357 -> 383: the 26 package-level constants and variables no type owns (PageFormatA4, FontHelvetica,
    # ErrEncrypted, ...) are served as entries of their own (RD3-026): 285 types (259 + 26) and 98 functions.
    # G3/TC-910: 383 -> 461 after the tag v0.20.3 security/correctness release adds real public surface
    # (new internal-limit constants and helpers alongside the fixes); still the whole, untruncated
    # exported surface (RECOMMENDED_MAX_TYPES["pdf/go"] raised to 461 to match).
    assert data["type_count"] == 461
    assert data["reduced_type_count"] == data["type_count"]
    assert data["truncated"] is False


def test_the_fixture_contains_real_go_type_names() -> None:
    data = _load_fixture()
    names = {entry["name"] for entry in data["types"]}
    # Real Aspose-PDF-FOSS-for-Go exported types, not placeholders - would not survive an
    # empty or synthetic fixture.
    assert {"Document", "Annotation", "AnnotationCollection", "AFRelationship"} <= names
    assert all(entry["file"].endswith(".go") for entry in data["types"])


def test_the_centrality_ranked_selection_keeps_page() -> None:
    # Headline regression for TC-262: under the OLD, pre-TC-252 alphabetical selection, the
    # 300-type cut dropped "Page" - one of the most central types in a PDF library ("P" falls
    # well past an alphabetical cut of 300 out of 2313 names) - and a third independent audit
    # (2026-10-08, C4) named it explicitly as still missing from this exact fixture. TC-252's
    # centrality-ranked reduce_fixture() (ranking by how many other types reference a type's
    # bare name, not alphabetical order) now keeps it. Confirmed directly in this card's own
    # live re-extraction: "Page" is present among the 300 kept types.
    data = _load_fixture()
    names = {entry["name"] for entry in data["types"]}
    assert "Page" in names
    page = next(entry for entry in data["types"] if entry["name"] == "Page")
    assert page["kind"] == "type_spec"
    assert page["file"] == "page.go"
    method_names = {m["name"] for m in page["methods"]}
    # Observed directly in the live run: Page has real methods with real doc comments.
    assert "RenderBMP" in method_names


def test_every_entry_is_a_real_go_surface_kind() -> None:
    data = _load_fixture()
    kinds = {entry["kind"] for entry in data["types"]}
    # Observed directly from the live tree-sitter Go grammar's own node-type vocabulary for
    # this repository, not guessed or invented. Go has no class/struct/enum/trait keywords of
    # its own: every named type declaration surfaces as "type_spec" and every func declaration
    # (free function or method) surfaces as "function".
    # TC-535: {"type_spec", "function"} -> plus "constant" and "variable" (the 6 untyped constants and the 20
    # variables of the package, RD3-026).
    assert kinds == {"type_spec", "function", "constant", "variable"}


def test_common_fields_are_present_on_every_entry() -> None:
    data = _load_fixture()
    for entry in data["types"]:
        for key in ("name", "kind", "file", "line", "doc", "methods", "properties", "bases", "reachable"):
            assert key in entry, (entry.get("name"), key)


def test_a_real_method_and_a_real_free_function_are_present() -> None:
    data = _load_fixture()
    # Observed directly in the live run: AFRelationship is a defined int type with a real
    # String() method (Go's idiomatic Stringer implementation), and AddFontFile is a real
    # standalone function with a real doc comment and a real string parameter.
    af_relationship = next(e for e in data["types"] if e["name"] == "AFRelationship")
    assert af_relationship["kind"] == "type_spec"
    assert af_relationship["bases"] == ["int"]
    method_names = {m["name"] for m in af_relationship["methods"]}
    assert "String" in method_names

    add_font_file = next(e for e in data["types"] if e["name"] == "AddFontFile")
    assert add_font_file["kind"] == "function"
    assert add_font_file["file"] == "render_fontrepo.go"


def test_a_real_inherited_member_carries_correct_provenance() -> None:
    # TC-283: this fixture was regenerated by TC-262 BEFORE TC-261 (the C3 fix that tags every
    # copied inherited/embedded member with "inherited_from") landed on main, so it carried
    # real inheritance (Go's struct embedding, surfaced in "bases") but zero "inherited_from"
    # tags anywhere - the exact defect TC-261 was supposed to close. Re-running the same
    # extraction now that TC-261 is live tags every copied member; this re-extraction is a pure
    # re-pin (same source_commit, same centrality-ranked 300 types TC-252 already selected -
    # the diff against the prior committed fixture is purely additive "inherited_from" keys).
    #
    # Observed directly in this live run: BarcodeField embeds TextBoxField
    # ("bases": ["TextBoxField"]), which itself embeds "fieldBase" - but fieldBase did not
    # survive the centrality-ranked 300-type cut, so it never resolves as a parent in this
    # fixture and contributes no further layer. The real, resolvable declaring ancestor for
    # BarcodeField's embedded members is therefore TextBoxField itself, and every copied member
    # is correctly rooted there, not to BarcodeField.
    data = _load_fixture()
    types_by_name = {entry["name"]: entry for entry in data["types"]}
    barcode_field = types_by_name["BarcodeField"]
    assert barcode_field["bases"] == ["TextBoxField"]

    inherited = {m["name"]: m for m in barcode_field["methods"] if "inherited_from" in m}
    # Real methods declared on TextBoxField (form_fields.go) and inherited by BarcodeField
    # through Go's embedding - observed directly in the live run.
    # TC-535: the 9 methods of TextBoxField -> plus the 9 methods of the UNEXPORTED fieldBase that TextBoxField
    # embeds: Go promotes them to BarcodeField through two levels (RD3-027), 370 of pdf/go's 1,202 exported
    # methods were missing before. The 9 of TextBoxField are unchanged.
    from_text_box = {
        "Value",
        "MaxLen",
        "IsMultiline",
        "IsPassword",
        "SetReadOnly",
        "SetRequired",
        "SetMultiline",
        "SetPassword",
        "SetMaxLen",
    }
    from_field_base = {
        "Flatten",
        "PartialName",
        "FullName",
        "IsReadOnly",
        "IsRequired",
        "PageIndex",
        "Rect",
        "SetStyle",
        "Style",
    }
    assert inherited.keys() == from_text_box | from_field_base
    for name in from_text_box:
        assert inherited[name]["inherited_from"] == "TextBoxField"
        assert inherited[name]["file"] == "form_fields.go"
    for name in from_field_base:
        assert inherited[name]["inherited_from"] == "fieldBase"
        assert inherited[name]["promoted_from"] == "fieldBase"

    # BarcodeField's own genuinely-declared methods must never carry the key at all.
    own = {m["name"] for m in barcode_field["methods"] if "inherited_from" not in m}
    assert own == {"Symbology", "SetSymbology", "SetValue"}
