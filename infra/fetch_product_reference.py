"""fetch_product_reference: a plain CLI, no message broker.

``get_product_reference.py``'s own docstring says it does no network I/O itself and expects
``foss_mcp.extraction``'s readers to do the live reads "elsewhere" - but before this module,
nothing anywhere in this repo was that "elsewhere": ``fetch_manifest_file``
(``foss_mcp.extraction.manifest_reader``) and ``read_repo_document``
(``foss_mcp.extraction.repo_native_reader``) were both real, already-implemented Contents-API
readers with zero production callers.

This module is that first real caller. It live-fetches a repository's packaging manifest text
(when a manifest path is given) plus its CONTRIBUTING.md and AGENTS.md via the GitHub Contents
API, and writes the results to a JSON sidecar file shaped to match
``get_product_reference.ProductReferenceInputs``'s own fields - ``manifest_text``, ``platform``,
``contributing``, ``agent_guidance``. Each ``DocumentResult`` serializes to an explicit
present/not_present shape; absence is never smoothed into a fabricated value.

``load_manifest_sidecar`` is the inverse: ``infra/serve_http.py`` reads the sidecar back at
server start and passes the rebuilt ``ProductReferenceInputs`` to ``create_server``. This module
keeps ``infra/ingest.py``'s own plain-print, argparse-based CLI convention.

``--ref`` is always a pinned, immutable commit SHA in production (never a branch), so a re-run
whose ``--repository``/``--ref`` exactly match what the existing ``--output`` sidecar already
records has nothing to re-verify: the sidecar also carries ``source_repository``/``source_ref``
(recorded verbatim from the arguments that produced it), and ``main`` skips the live fetch
entirely - zero network calls - when a re-run's pin is unchanged. ``main``'s own skip-check reads
them directly off the raw JSON.

G3/TC-353: ``load_manifest_sidecar`` ALSO reads ``source_repository``/``source_ref`` back into
``ProductReferenceInputs`` (the fields of the same names), so ``get_product_reference`` can name the
repository and exact commit when a package coordinate does not resolve on its registry. A sidecar
written before that card has no such keys and loads with both set to None; that is never an error.

G3/TC-427: ``build_sidecar`` lists the repository root once, resolves the contributing and
agent-guidance names case-insensitively (``Agents.md``, ``agents.md``), records the repository's
license file as ``license_document`` and, for .NET, its root ``Directory.Build.props`` text as
``build_props_text``; ``load_manifest_sidecar`` reads both back (None for a sidecar without them).
``--force`` refetches even when the existing sidecar already records the same pin.

G3/TC-511: every write is atomic (``atomic_write_json``: a temp file in the same directory, fsync,
``os.replace``), so a kill mid-write never leaves a truncated sidecar. A sidecar also records
``fetched_at`` (UTC), ``family`` and ``platform``. A FAILED fetch is never silent and never an
absence: ``main`` writes ``<output>.failed``, logs an ``ERROR`` line, exits 1 and - only when no
good sidecar exists - writes a typed ``fetch_failed`` placeholder (``state`` and ``status`` both
``fetch_failed``) that serving reports as "could not be fetched". A good sidecar is never
overwritten by a failure.

G3/TC-560: a sidecar may also carry an optional ``drift`` object (the ancestry of ``source_ref`` against the
latest release/tag commit), added to it by ``infra/fetch_recent_releases.py`` after this module wrote the pin.
``load_manifest_sidecar`` reads it into ``ProductReferenceInputs.drift``; a sidecar without it loads with None.

G3/TC-561: ``build_sidecar`` also records the repository's README whole (``readme_document``, found in the root
listing whatever its case), the repository path of the manifest (``manifest_path``: its directory is the CMake
SOURCE_SUBDIR of a library that lives in a subdirectory) and, when the repository has no AGENTS.md, its CLAUDE.md
as the agent guidance. ``infra/verify_product_reference_install.py`` later adds ``install_served_version``. A
sidecar written before the card has none of these and loads with None for each.

G3/TC-783: ``main()`` has written ``sidecar["family"] = family`` since TC-511, but ``load_manifest_sidecar``
never read it back into ``ProductReferenceInputs.family`` - every sidecar-loaded pilot got ``family=None``,
silently and unconditionally disabling ``get_product_reference.py``'s TC-641 known-defects merge for every
real pilot. Fixed here, additively: a sidecar without the key (every one of the 32 real, already-committed
sidecars today, all written before this line existed) still loads with ``family=None``, exactly as before.
"""

from __future__ import annotations

import argparse
import contextlib
import json
import os
import re
import sys
import tempfile
from datetime import UTC, datetime
from pathlib import Path

# G3/TC-913 (RD4-007/RD4-008): verify_package_registry.py's own live registry readers, reused
# directly rather than re-implemented - the same "reused, never re-implemented" convention
# infra/verify_product_reference_install.py already follows for this module's sibling sidecar.
from verify_package_registry import served_version_or_none

from foss_mcp.extraction.github_http import failure_reason, reset_default_budget
from foss_mcp.extraction.github_release_reader import DriftRecord
from foss_mcp.extraction.manifest_reader import fetch_manifest_file
from foss_mcp.extraction.repo_native_reader import (
    DocumentNotPresent,
    DocumentPresent,
    DocumentResult,
    list_directory_entries,
    list_root_entries,
    read_repo_document,
)
from foss_mcp.mcp.tools.get_product_reference import ProductReferenceInputs

_IDENTITY_PART = re.compile(r"[a-z0-9]+")
_SIDECAR_FILE_NAME = re.compile(r"product_reference_([a-z0-9]+)_([a-z0-9]+)\.json")

FETCH_FAILED_STATUS = "fetch_failed"

# G3/TC-427: root file names a license is kept under, in priority order. Each is matched
# case-insensitively against the repository's root listing, an exact-case match winning.
_LICENSE_NAMES = ("LICENSE", "LICENSE.md", "LICENSE.txt", "LICENCE", "COPYING")
_LICENSE_DOCUMENT_PATH = "LICENSE"
_BUILD_PROPS_NAME = "Directory.Build.props"
# G3/TC-561: root file names the repository README is kept under (matched case-insensitively), and the
# guidance file read when the repository has no AGENTS.md.
_README_NAMES = ("README.md", "README.markdown", "README.rst", "README.txt", "README")
_AGENT_GUIDANCE_FALLBACK = "CLAUDE.md"
_DOTNET_PLATFORMS = ("net", "dotnet")
# G3/TC-913 (RD4-011): root file names a SEPARATE third-party-notices-style file is kept under -
# distinct from (and in addition to) the project's own ``_LICENSE_NAMES`` file. Several repositories
# embed material (bundled fonts, most often) under a license their own LICENSE file never mentions,
# disclosed only here (confirmed live: pdf/typescript's THIRD-PARTY-NOTICES.md discloses an embedded
# AGPLv3-with-font-exception font; tex/python's LICENSE-FONTS is the same idea for its own bundled
# Computer Modern fonts). Matched case-insensitively against the repository's root listing, the same
# way ``_find_license_path`` resolves the primary license file.
_THIRD_PARTY_NOTICE_NAMES = (
    "THIRD-PARTY-NOTICES.md",
    "THIRD-PARTY-NOTICES.txt",
    "THIRD-PARTY-NOTICES",
    "THIRD_PARTY_NOTICES.md",
    "NOTICE.md",
    "NOTICE",
    "LICENSE-FONTS",
    "LICENSE-FONTS.txt",
    "LICENSE-THIRD-PARTY.md",
)
_THIRD_PARTY_NOTICE_DEFAULT_PATH = _THIRD_PARTY_NOTICE_NAMES[0]
# G3/TC-913 (RD4-007/RD4-008): the ecosystems a live registry recheck can be requested for - the same
# set verify_package_registry.served_version_or_none's own _LATEST_VERSION table answers for.
_REGISTRY_RECHECK_ECOSYSTEMS = ("pypi", "npm", "maven", "nuget", "go")
# Generous but bounded - the same request timeout verify_package_registry.py's own live reads use.
_REGISTRY_REQUEST_TIMEOUT_SECONDS = 10


def sidecar_name(family: str, platform: str) -> str:
    """The file name one identity's sidecar lives under in the manifests directory.

    The ingestion Job for a pilot writes this name, and serving for the same identity reads it.
    Every pilot has its own name, so the pilots never overwrite one another on the shared claim.
    The parts are restricted to lowercase letters and digits, so the name cannot leave the
    directory.
    """
    for part in (family, platform):
        if not _IDENTITY_PART.fullmatch(part):
            raise ValueError(f"sidecar identity part {part!r} must be lowercase letters and digits")
    return f"product_reference_{family}_{platform}.json"


def atomic_write_json(path: Path, doc: object) -> None:
    """Write *doc* as JSON to *path* atomically.

    Serialises first (a serialisation error leaves the old file untouched), writes a temp file in
    the same directory, flushes and fsyncs it, then ``os.replace``s it over *path*. The temp file
    is removed when anything fails, and no other file is created. A sidecar is read by another
    container, so the file keeps the existing file's permissions (else 0644), not mkstemp's 0600.
    """
    payload = json.dumps(doc)
    path = Path(path)
    descriptor, temp_name = tempfile.mkstemp(dir=path.parent, prefix=".tmp-", suffix=".json")
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
            handle.write(payload)
            handle.flush()
            os.fsync(handle.fileno())
        try:
            mode = path.stat().st_mode & 0o777
        except OSError:
            mode = 0o644
        os.chmod(temp_name, mode)
        os.replace(temp_name, path)
    finally:
        with contextlib.suppress(OSError):
            os.unlink(temp_name)


def is_fetch_failed_placeholder(data: object) -> bool:
    """True for the typed placeholder a failed fetch leaves: a dict whose ``state`` or ``status``
    is ``fetch_failed``. A good sidecar, a list, None or any other value is not one."""
    return isinstance(data, dict) and FETCH_FAILED_STATUS in (data.get("state"), data.get("status"))


def _utc_stamp() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _family_from_output(output: Path) -> str | None:
    """The family in an ``--output`` file name of the exact form ``product_reference_<family>_<platform>.json``."""
    match = _SIDECAR_FILE_NAME.fullmatch(output.name)
    return match.group(1) if match else None


def _failed_marker(output: Path) -> Path:
    """The marker file ``<output>.failed`` that records the last fetch for *output* failed."""
    return output.with_name(output.name + ".failed")


def _serialize_document(document: DocumentResult) -> dict:
    """A ``DocumentResult`` as a JSON-serializable dict - the explicit present/not_present
    shape the sidecar file stores, never collapsing absence into a fabricated value."""
    if isinstance(document, DocumentPresent):
        return {
            "status": "present",
            "path": document.path,
            "sha": document.sha,
            "size": document.size,
            "content": document.content,
        }
    return {"status": "not_present", "path": document.path}


def _deserialize_document(data: dict) -> DocumentResult:
    """The inverse of ``_serialize_document``: rebuild the exact ``DocumentResult`` it wrote."""
    status = data.get("status")
    if status == "present":
        return DocumentPresent(path=data["path"], sha=data["sha"], size=data["size"], content=data["content"])
    if status == "not_present":
        return DocumentNotPresent(path=data["path"])
    raise ValueError(f"unknown document status {status!r} in product reference sidecar")


def _resolve_entry(entries: list[tuple[str, str]], wanted: str, kind: str) -> str | None:
    """The real spelling of the *kind* entry (``"file"`` or ``"dir"``) in *entries* whose name equals
    *wanted* case-insensitively - an exact-case match wins - or None when there is none."""
    names = [name for name, entry_type in entries if entry_type == kind]
    if wanted in names:
        return wanted
    lowered = wanted.lower()
    for name in names:
        if name.lower() == lowered:
            return name
    return None


def _find_license_path(repository: str, entries: list[tuple[str, str]], ref: str | None) -> str | None:
    """The path of the repository's license file: the first root FILE named like ``_LICENSE_NAMES``,
    else - when a root DIRECTORY named LICENSE exists - the first of those names inside it (one more
    listing). None when there is no license file."""
    for name in _LICENSE_NAMES:
        found = _resolve_entry(entries, name, "file")
        if found is not None:
            return found
    directory = _resolve_entry(entries, _LICENSE_DOCUMENT_PATH, "dir")
    if directory is not None:
        inner = list_directory_entries(repository, directory, ref=ref)
        for name in _LICENSE_NAMES:
            found = _resolve_entry(inner, name, "file")
            if found is not None:
                return f"{directory}/{found}"
    return None


def _find_third_party_notice_path(entries: list[tuple[str, str]]) -> str | None:
    """G3/TC-913 (RD4-011): the repository root FILE that discloses a license for material embedded
    in the published package under a license the project's OWN license file never states (most
    often a bundled font) - the first of ``_THIRD_PARTY_NOTICE_NAMES`` present, matched the same
    case-insensitive way ``_find_license_path`` resolves the primary license file. None when the
    repository has none of them; never the ``LICENSE/`` subdirectory fallback that function also
    tries, since every real name observed for this file is a root file."""
    for name in _THIRD_PARTY_NOTICE_NAMES:
        found = _resolve_entry(entries, name, "file")
        if found is not None:
            return found
    return None


def _optional_text(value: object) -> str | None:
    """*value* when the sidecar stored a string, else None - a key absent from a sidecar written
    before TC-353, or recorded as null (``--ref`` omitted), both read as "not known"."""
    return value if isinstance(value, str) else None


def _optional_document(value: object) -> DocumentResult | None:
    """The document a sidecar stored under a key written by TC-427, or None for a sidecar written
    before it (the key is absent or null)."""
    return _deserialize_document(value) if isinstance(value, dict) else None


def load_manifest_sidecar(path: Path) -> ProductReferenceInputs | None:
    """Read the JSON sidecar *path* back into the ``ProductReferenceInputs`` it was built from.

    Returns None when the file is absent (no ingestion has written it yet) - an absence, not an
    error. A present but malformed sidecar raises, so serving fails at start rather than
    answering from a half-read file.
    """
    try:
        text = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return None
    data = json.loads(text)
    return ProductReferenceInputs(
        manifest_text=data["manifest_text"],
        platform=data["platform"],
        contributing=_deserialize_document(data["contributing"]),
        agent_guidance=_deserialize_document(data["agent_guidance"]),
        source_repository=_optional_text(data.get("source_repository")),
        source_ref=_optional_text(data.get("source_ref")),
        license_document=_optional_document(data.get("license_document")),
        build_props_text=_optional_text(data.get("build_props_text")),
        # G3/TC-560: written beside the pin by infra/fetch_recent_releases.py; absent (None) in every sidecar
        # baked before the card, and a malformed value reads as absent rather than failing the load.
        drift=DriftRecord.from_json(data.get("drift")),
        # G3/TC-561: the repository's README, the manifest's repository path, and the version the registry
        # serves (written by infra/verify_product_reference_install.py); each None in a sidecar baked before.
        readme_document=_optional_document(data.get("readme_document")),
        manifest_path=_optional_text(data.get("manifest_path")),
        install_served_version=_optional_text(data.get("install_served_version")),
        # G3/TC-783: main()'s own ``sidecar["family"] = family`` write (G3/TC-511) was never read
        # back here, so every sidecar-loaded pilot's ``inputs.family`` was unconditionally None,
        # silently disabling the TC-641 known-defects merge regardless of what the sidecar on
        # disk actually recorded. Absent in every sidecar written before this card - reads as None,
        # not an error, exactly like every other optional field above.
        family=_optional_text(data.get("family")),
        # G3/TC-913 (RD4-011): a separate third-party-notices-style file (never the primary license
        # file ``license_document`` already carries), read into the licence answer instead of being
        # silently dropped. Absent in every sidecar written before this card - reads as None.
        third_party_notices_document=_optional_document(data.get("third_party_notices_document")),
        # G3/TC-913 (RD4-007): the version a LIVE registry recheck found just now (never a cached
        # registry-verification sidecar, which can go un-refreshed for days inside its own freshness
        # window) and when that recheck ran. None (absent in every sidecar written before this card,
        # and whenever --registry-ecosystem/--registry-coordinate were not given) means "no live
        # recheck has run": every answer reads exactly as it did before this card.
        registry_recheck_served_version=_optional_text(data.get("registry_recheck_served_version")),
        registry_recheck_checked_at=_optional_text(data.get("registry_recheck_checked_at")),
        # G3/TC-913 (RD4-008): the published package's OWN compatibility metadata (a NuGet .nuspec's
        # target frameworks, or PyPI's info.requires_python), re-fetched live by the same recheck,
        # and the exact published version it was read from. None (the default) means "not fetched":
        # the compatibility answer reads the packaging manifest exactly as it did before this card.
        published_compatibility=_optional_text(data.get("published_compatibility")),
        published_compatibility_version=_optional_text(data.get("published_compatibility_version")),
    )


def build_sidecar(
    *,
    repository: str,
    platform: str,
    manifest_path: str | None,
    contributing_path: str,
    agent_guidance_path: str,
    ref: str | None,
) -> dict:
    """Live-fetch *repository*'s manifest text (only if *manifest_path* is given) and its
    contributing/agent-guidance documents, and return a JSON-serializable dict shaped to match
    ``get_product_reference.ProductReferenceInputs``'s own fields.
    """
    manifest_text: str | None = None
    if manifest_path is not None:
        manifest_text = fetch_manifest_file(repository, manifest_path, ref=ref)

    # G3/TC-427: one root listing resolves every document name whatever its case (Agents.md,
    # agents.md, Contributing.md); a name with no match is requested as given, so absence is
    # reported exactly as before.
    entries = list_root_entries(repository, ref=ref)
    contributing = read_repo_document(
        repository, _resolve_entry(entries, contributing_path, "file") or contributing_path, ref=ref
    )
    agent_guidance = read_repo_document(
        repository, _resolve_entry(entries, agent_guidance_path, "file") or agent_guidance_path, ref=ref
    )
    # G3/TC-561: a repository whose guidance file for coding agents is CLAUDE.md (pdf/go) is not one without
    # guidance. AGENTS.md wins when both exist; the document keeps its real path so the answer can label it.
    if isinstance(agent_guidance, DocumentNotPresent):
        fallback_path = _resolve_entry(entries, _AGENT_GUIDANCE_FALLBACK, "file")
        if fallback_path is not None:
            fallback = read_repo_document(repository, fallback_path, ref=ref)
            if isinstance(fallback, DocumentPresent):
                agent_guidance = fallback

    # G3/TC-561: the README is the authority for the install, formats and limitations prose the index (built
    # from the furnished page) can lack; it is stored whole and read by get_product_reference.
    readme_path = next(
        (found for name in _README_NAMES if (found := _resolve_entry(entries, name, "file")) is not None),
        None,
    )
    readme_document: DocumentResult | None = (
        read_repo_document(repository, readme_path, ref=ref) if readme_path is not None else None
    )

    license_path = _find_license_path(repository, entries, ref)
    license_document: DocumentResult = (
        read_repo_document(repository, license_path, ref=ref)
        if license_path is not None
        else DocumentNotPresent(path=_LICENSE_DOCUMENT_PATH)
    )

    # G3/TC-913 (RD4-011): a SEPARATE third-party-notices-style file - never read before this card,
    # so a package that embeds material under a license its own LICENSE file never states (a bundled
    # font, most often) had that notice silently dropped from the licence answer.
    third_party_notices_path = _find_third_party_notice_path(entries)
    third_party_notices_document: DocumentResult = (
        read_repo_document(repository, third_party_notices_path, ref=ref)
        if third_party_notices_path is not None
        else DocumentNotPresent(path=_THIRD_PARTY_NOTICE_DEFAULT_PATH)
    )

    build_props_text: str | None = None
    if platform in _DOTNET_PLATFORMS:
        props_path = _resolve_entry(entries, _BUILD_PROPS_NAME, "file")
        if props_path is not None:
            props = read_repo_document(repository, props_path, ref=ref)
            if isinstance(props, DocumentPresent):
                build_props_text = props.content

    return {
        "manifest_text": manifest_text,
        "platform": platform,
        "contributing": _serialize_document(contributing),
        "agent_guidance": _serialize_document(agent_guidance),
        "source_repository": repository,
        "source_ref": ref,
        "license_document": _serialize_document(license_document),
        "build_props_text": build_props_text,
        "readme_document": _serialize_document(readme_document) if readme_document is not None else None,
        "manifest_path": manifest_path,
        "third_party_notices_document": _serialize_document(third_party_notices_document),
    }


def _existing_sidecar_source(output: Path) -> tuple[str, str] | None:
    """The ``(source_repository, source_ref)`` pair recorded in *output*'s existing sidecar
    JSON, or ``None`` when the file is absent, unparseable, not a JSON object, or missing either
    field as a non-None value - every one of those is treated as absent, never as an error that
    blocks ingestion, so the caller always falls back to fetching live.
    """
    try:
        data = json.loads(output.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict) or is_fetch_failed_placeholder(data):
        return None
    source_repository = data.get("source_repository")
    source_ref = data.get("source_ref")
    if source_repository is None or source_ref is None:
        return None
    return (source_repository, source_ref)


def _existing_drift_for(output: Path, ref: str | None) -> dict | None:
    """G3/TC-560: the ``drift`` object of the existing sidecar *output* when it was recorded for the commit
    *ref* (a forced refetch of an unchanged pin keeps it), else None. Never raises."""
    if not ref:
        return None
    try:
        data = json.loads(output.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict) or is_fetch_failed_placeholder(data):
        return None
    record = DriftRecord.from_json(data.get("drift"))
    return record.to_json() if record is not None and record.indexed_commit == ref else None


def _registry_get(url: str) -> bytes | None:
    """GET *url*; the body, or None on a 404. Any other failure propagates - the same discipline
    ``verify_package_registry``'s own (private) ``_read_body`` applies, duplicated here rather than
    imported so this module stays inside its own write scope (the same reasoning
    ``verify_package_registry_sidecar_name``'s own docstring already gives for duplicating that
    module's sidecar-naming rule instead of importing it)."""
    import urllib.error
    import urllib.request

    request = urllib.request.Request(url, method="GET")
    try:
        with urllib.request.urlopen(request, timeout=_REGISTRY_REQUEST_TIMEOUT_SECONDS) as response:
            return response.read()
    except urllib.error.HTTPError as exc:
        if exc.code == 404:
            return None
        raise


def _registry_version_newer(live: tuple[int, ...] | None, claimed: tuple[int, ...] | None) -> bool:
    """True when *live* is a real version strictly newer than *claimed* - same major version only
    (TC-657's guard: a differing major means *claimed* is not a trustworthy comparand, e.g. a
    generic placeholder manifest version next to a real registry version)."""
    if live is None or claimed is None or live[0] != claimed[0]:
        return False
    width = max(len(live), len(claimed))
    return live + (0,) * (width - len(live)) > claimed + (0,) * (width - len(claimed))


def _live_published_compatibility(
    ecosystem: str, coordinate: str, served_version: str | None
) -> tuple[str | None, str | None]:
    """G3/TC-913 (RD4-008): the published package's OWN compatibility metadata as its registry
    states it RIGHT NOW - NuGet's ``.nuspec`` ``<group targetFramework="...">`` list, or PyPI's
    ``info.requires_python`` - never the repository's packaging manifest at the indexed commit,
    which can state target frameworks or a Python floor the actually-published package does not
    have. Returns ``(value, version)``: the compatibility value and the exact published version it
    was read from, or ``(None, None)`` when the ecosystem has no such metadata, the coordinate was
    never published, or the live read failed - this is additive, best-effort metadata, and its own
    failure must never fail the whole regeneration build the way a genuinely stale registry version
    does (``recheck_registry`` below)."""
    try:
        if ecosystem == "pypi":
            body = _registry_get(f"https://pypi.org/pypi/{coordinate}/json")
            if body is None:
                return None, None
            info = json.loads(body).get("info") or {}
            requires_python = info.get("requires_python")
            version = info.get("version")
            return (requires_python or None), (version or None)
        if ecosystem == "nuget" and served_version:
            lowered = coordinate.lower()
            body = _registry_get(
                f"https://api.nuget.org/v3-flatcontainer/{lowered}/{served_version}/{lowered}.nuspec"
            )
            if body is None:
                return None, None
            text = body.decode("utf-8", errors="replace")
            frameworks: list[str] = []
            for match in re.findall(r'targetFramework="([^"]+)"', text):
                if match and match not in frameworks:
                    frameworks.append(match)
            return (", ".join(frameworks) if frameworks else None), served_version
    except Exception:  # noqa: BLE001 - additive metadata only; never fails the build by itself
        return None, None
    return None, None


def recheck_registry(*, ecosystem: str, coordinate: str, output: Path) -> bool:
    """G3/TC-913 (RD4-007, PDF-JAVA-009 / RD4-008): live-fetch the version *ecosystem*'s registry
    serves for *coordinate* RIGHT NOW (``verify_package_registry.served_version_or_none`` - never a
    cached registry-verification sidecar, which can go un-refreshed for days even while still
    inside its own 24-hour freshness window) plus, where the ecosystem supports it, the published
    package's OWN compatibility metadata (RD4-008), and records both - with when this ran - directly
    into the product-reference sidecar *output* already holds
    (``registry_recheck_served_version``/``registry_recheck_checked_at``/
    ``published_compatibility``/``published_compatibility_version`` - ``get_product_reference`` and
    ``report_index_freshness`` read all four back via ``load_manifest_sidecar``).

    Returns True exactly when the live version is real and strictly newer (same major; TC-657's
    guard) than ``install_served_version`` - whatever this index's served notice already claims is
    served - so the caller can fail the regeneration build instead of silently continuing to serve
    a claim the real registry has already outgrown. False (including a sidecar that cannot be read,
    or a fetch_failed placeholder) means nothing is written and the build must not fail; never
    raises, the live reads above are already individually tolerant of their own failure.
    """
    data: object
    try:
        data = json.loads(output.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False
    if not isinstance(data, dict) or is_fetch_failed_placeholder(data):
        return False

    from foss_mcp.mcp.tools.release_alignment import parse_release_version

    live_version = served_version_or_none(ecosystem, coordinate)
    checked_at = _utc_stamp()
    claimed_raw = data.get("install_served_version")
    is_stale = _registry_version_newer(
        parse_release_version(live_version) if live_version else None,
        parse_release_version(claimed_raw) if isinstance(claimed_raw, str) else None,
    )

    compatibility_value, compatibility_version = _live_published_compatibility(
        ecosystem, coordinate, live_version
    )

    data["registry_recheck_served_version"] = live_version
    data["registry_recheck_checked_at"] = checked_at
    if compatibility_value is not None:
        data["published_compatibility"] = compatibility_value
        data["published_compatibility_version"] = compatibility_version
    atomic_write_json(output, data)

    if is_stale:
        print(
            f"ERROR registry recheck: {ecosystem} now serves {live_version!r} for {coordinate}, newer "
            f"than the {claimed_raw!r} this index's served notice claims (checked {checked_at})",
            file=sys.stderr,
        )
    else:
        print(
            f"registry recheck for {coordinate} ({ecosystem}): live version {live_version!r}, "
            f"checked {checked_at}"
        )
    return is_stale


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repository", required=True, help="'owner/name'")
    parser.add_argument("--platform", required=True)
    parser.add_argument(
        "--manifest-path",
        default=None,
        help="path to the packaging manifest in the repository; omit to skip the manifest fetch entirely",
    )
    parser.add_argument("--contributing-path", default="CONTRIBUTING.md")
    parser.add_argument("--agent-guidance-path", default="AGENTS.md")
    parser.add_argument("--ref", default=None)
    parser.add_argument("--output", type=Path, required=True, help="path to write the JSON sidecar")
    parser.add_argument(
        "--force",
        action="store_true",
        help="fetch even when the existing sidecar already records this exact repository and ref",
    )
    parser.add_argument(
        "--family",
        default=None,
        help="the family this sidecar is for; default: parsed from an --output file name of the form "
        "product_reference_<family>_<platform>.json",
    )
    parser.add_argument(
        "--registry-ecosystem",
        default=None,
        choices=_REGISTRY_RECHECK_ECOSYSTEMS,
        help="G3/TC-913 (RD4-007/RD4-008): when given together with --registry-coordinate, live-"
        "recheck the registry (never a cached sidecar) and fail the build if it now serves a "
        "version newer than this index's served notice already claims",
    )
    parser.add_argument("--registry-coordinate", default=None)
    args = parser.parse_args()
    # A run starts with a clean request budget, whatever an earlier in-process run left behind.
    reset_default_budget()
    family = args.family or _family_from_output(args.output)
    marker = _failed_marker(args.output)

    # A leftover failure marker means the last fetch failed: never preserve that with the skip.
    skip_fetch = (
        not args.force
        and not marker.exists()
        and _existing_sidecar_source(args.output) == (args.repository, args.ref)
    )
    if skip_fetch:
        print(
            f"skipped fetch for {args.repository} ({args.platform}) -> {args.output}: "
            f"pin unchanged (repository={args.repository}, ref={args.ref})"
        )
    else:
        try:
            sidecar = build_sidecar(
                repository=args.repository,
                platform=args.platform,
                manifest_path=args.manifest_path,
                contributing_path=args.contributing_path,
                agent_guidance_path=args.agent_guidance_path,
                ref=args.ref,
            )
        except Exception as exc:  # noqa: BLE001 - deliberately broad: any failure is recorded as one.
            _record_failure(args, family, exc)
            raise SystemExit(1) from None

        sidecar["fetched_at"] = _utc_stamp()
        sidecar["family"] = family
        kept_drift = _existing_drift_for(args.output, args.ref)
        if kept_drift is not None:
            sidecar["drift"] = kept_drift
        atomic_write_json(args.output, sidecar)
        marker.unlink(missing_ok=True)
        print(f"wrote product reference inputs for {args.repository} ({args.platform}) -> {args.output}")

    # G3/TC-913 (RD4-007/RD4-008): a pin that did not change (the branch above just skipped the
    # whole manifest fetch) can still have a registry that moved - that is exactly PDF-JAVA-009's
    # own failure mode, so this always runs live, whether or not the manifest fetch above ran.
    registry_stale = False
    if args.registry_ecosystem and args.registry_coordinate:
        registry_stale = recheck_registry(
            ecosystem=args.registry_ecosystem, coordinate=args.registry_coordinate, output=args.output
        )
    if registry_stale:
        raise SystemExit(1)


def _output_holds_good_sidecar(output: Path) -> bool:
    """True when *output* is a JSON object that is not a ``fetch_failed`` placeholder."""
    try:
        data = json.loads(output.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False
    return isinstance(data, dict) and not is_fetch_failed_placeholder(data)


def _record_failure(args: argparse.Namespace, family: str | None, exc: BaseException) -> None:
    """Leave the evidence of a failed fetch: the ``.failed`` marker (class name and UTC time only),
    a typed placeholder when - and only when - no good sidecar exists, and one ``ERROR`` line on
    stderr naming the class, the reason, the repository and the outcome. Never a URL, token or message."""
    output: Path = args.output
    reason = failure_reason(exc)
    stamp = _utc_stamp()
    if _output_holds_good_sidecar(output):
        outcome = f"kept the existing sidecar {output}"
    else:
        placeholder = {
            "state": FETCH_FAILED_STATUS,
            "status": FETCH_FAILED_STATUS,
            "reason": reason,
            "error_class": type(exc).__name__,
            "fetched_at": stamp,
            "family": family,
            "platform": args.platform,
            "source_repository": args.repository,
            "source_ref": args.ref,
        }
        try:
            atomic_write_json(output, placeholder)
            outcome = f"wrote a {FETCH_FAILED_STATUS} placeholder to {output}"
        except OSError:
            outcome = f"could not write a placeholder to {output}"
    with contextlib.suppress(OSError):
        _failed_marker(output).write_text(f"{type(exc).__name__} {stamp}\n", encoding="utf-8")
    print(
        f"ERROR product reference fetch failed: class={type(exc).__name__} reason={reason} "
        f"repository={args.repository}; {outcome}",
        file=sys.stderr,
    )


if __name__ == "__main__":
    main()
