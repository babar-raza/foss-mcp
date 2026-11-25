"""The README sections a deployment's index already holds, recovered for ``get_product_reference``.

``get_product_reference`` used to answer ``formats`` and ``limitations`` "has no data source in this
project yet" although the same deployment's index holds the README section "Scope and Limitations": the
ingestion job indexes the committed furnished page as ``FQN: Doc: <title>`` chunks. This module reads
those chunks back out of the deployment's active generation instead of fetching the README again, so the
tool and ``search_docs`` can never disagree about what the README says.

Three facts about those chunks drive the code below.

* A chunk's first line is ``FQN: Doc: <title>``; its last line is ``Source-Commit: <sha>``, appended by
  ``infra/build_chunks.py``. A multi-part chunk (card TC-517) carries ``Part: <i> of <n>`` as the last
  body line, before the ``Source-Commit:`` line.
* Chunk order inside a generation is by hash, not by README order. The ``Part:`` marker is the only way
  to restore the original order; a generation indexed before TC-517 has no markers, its chunks are
  assembled in generation order, and the section says so (``ordered`` is False).
* A FAQ answer is chunked under the question as its title ("How do I install ...?"), its first body line
  starts with ``FAQ:``, and it is never the installation section.

G3/TC-561: the same sections are also read from the repository's own README markdown
(``sections_from_markdown``), which the product-reference sidecar carries. The furnished page the index is
built from can lack a section the README has (cells/cpp has no installation section, seven pilots lose
``formats`` or ``limitations``); the README is the source truth, and ``merge_sections`` lets the index win
wherever it has a section and the README fill the rest. ``import_warning`` is the "cannot be imported at
this commit" statement of an Extraction notice chunk.

G3/TC-659: that "the index wins wherever it has a section" rule has one exception, for ``install``
only. CELLS-CPP-010 (a real, confirmed fabrication) showed that an index-side install section built
ENTIRELY from FAQ-promoted chunks (the G3/TC-574 rule above, ``_parse_chunk``'s install-only FAQ
exception) is a weaker signal than a genuine heading-based ``## Installation`` section the live README
actually has: the furnished page's own FAQ answer can go stale (authored before a README repin, never
refreshed) while the real README's heading section stays current. ``merge_sections`` therefore prefers
the fallback README's own install section over an index ``primary.install`` that is ``all_faq`` (see
``ReadmeSection.all_faq``) when that fallback section exists; an index install section backed by at
least one real heading-based chunk still wins exactly as before, and the original TC-574 case (install
content ONLY ever available as an FAQ chunk, no sidecar README, or a sidecar README with no heading
section) is unaffected either way.

G3/TC-887 (provenance): the index is built from a furnished documentation page, and five pilots' pages
hold a rewritten summary that is not in the README at all, others drop the README's backticks. Answers
quote these sections as README text, so ``pinned_sections`` holds every index section against the README
the sidecar carries: a section whose every line is in it (backticks aside) is returned with the README's
own characters; a section with other text is replaced by the README's section (``superseded`` keeps the
page text so the answer can quote what the README does not say, under its true source); and one the README
has no counterpart for is marked ``unpinned`` so no notice calls it README text.

The module is pure apart from ``read_readme_sections``, which touches the generation store and never
raises: any failure yields the empty ``ReadmeSections``.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass, replace
from functools import lru_cache
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:  # pragma: no cover - typing only
    from foss_mcp.mcp.routing import Scope

# Case-insensitive substrings of the ``Doc:`` title that select each section.
LIMITATIONS_TITLE_PATTERN = "limitation"
INSTALL_TITLE_PATTERN = "install"
CAPABILITIES_TITLE_PATTERN = "capabilit"

_SOURCE_KIND = "self_extracted"
_DOC_PREFIX = "FQN: Doc: "
_FAQ_PREFIX = "FAQ:"
_PART_LINE = re.compile(r"^Part:\s*(\d+)\s+of\s+(\d+)\s*$")
_SOURCE_COMMIT_LINE = re.compile(r"^Source-Commit:\s*(\S+)\s*$")
# The page generator's own lead-in paragraph of the limitations page - not README text.
_LIMITATIONS_LEAD_IN = (
    "Known issues, unsupported functionality, and other troubleshooting-relevant scope boundaries"
)


@dataclass(frozen=True)
class ReadmeSection:
    """One README section as indexed: its ``title``, its assembled ``text``, the source ``commit`` the
    chunks were indexed from (None when no chunk records one), whether the chunks could be put back in
    ``ordered`` README order, how many chunks (``parts``) it was assembled from, and (G3/TC-659)
    whether EVERY one of those chunks was an FAQ-promoted chunk rather than a real heading-based one
    (``all_faq``) - a weaker signal than a genuine heading section; see ``merge_sections``.

    G3/TC-887 (all set only by ``pinned_sections``): ``superseded`` is the index's own text of a section
    this README section replaced because the index's text is not in the README; ``unpinned`` is True for
    an index section whose text is not in the README and that the README has no counterpart for;
    ``restored`` counts the backtick characters given back to a section, which no length cap counts."""

    title: str
    text: str
    commit: str | None
    ordered: bool
    parts: int
    all_faq: bool = False
    superseded: str | None = None
    unpinned: bool = False
    restored: int = 0


@dataclass(frozen=True)
class ReadmeSections:
    limitations: ReadmeSection | None = None
    install: ReadmeSection | None = None
    capabilities: ReadmeSection | None = None
    # G3/TC-561: a README section whose heading names the supported file formats ("Supported formats").
    # Read only from the README markdown, never from the index, so the index's answers do not move.
    formats: ReadmeSection | None = None
    # G3/TC-561: the sentence group of an Extraction notice chunk that states the library cannot be imported.
    import_warning: str | None = None
    # G3/TC-887: the README's prose between its title and its first section heading, which is where many
    # READMEs say what the library reads and writes. Read only from the README markdown.
    introduction: ReadmeSection | None = None


@dataclass(frozen=True)
class _Chunk:
    title: str
    text: str
    commit: str | None
    part: int | None
    is_faq: bool = False


def _strip_lead_in(lines: list[str]) -> list[str]:
    """Drop the generated limitations lead-in sentence (it may wrap over several lines, ending at the
    first line that ends a sentence)."""
    for index, line in enumerate(lines):
        if not line.startswith(_LIMITATIONS_LEAD_IN):
            continue
        end = index
        while end < len(lines) - 1 and not lines[end].rstrip().endswith((":", ".")):
            end += 1
        return lines[:index] + lines[end + 1 :]
    return lines


def _parse_chunk(text: str, pattern: str) -> _Chunk | None:
    """The chunk behind *text* when it is a ``Doc:`` chunk whose title contains *pattern* - a FAQ-titled
    chunk (its first body line starts with ``FAQ:``) is excluded, EXCEPT when *pattern* is the install
    pattern: a C++ pilot's README may document installation only as an FAQ entry (G3/TC-574), and that is
    real install guidance, not too narrow to serve as the whole section the way a LIMITATIONS or
    CAPABILITIES FAQ answer usually is."""
    lines = text.split("\n")
    if not lines or not lines[0].startswith(_DOC_PREFIX):
        return None
    title = lines[0][len(_DOC_PREFIX) :].strip()
    if pattern.lower() not in title.lower():
        return None
    body = lines[1:]
    is_faq = bool(body) and body[0].startswith(_FAQ_PREFIX)
    if is_faq and pattern != INSTALL_TITLE_PATTERN:
        return None
    commit: str | None = None
    part: int | None = None
    kept: list[str] = []
    for line in body:
        commit_match = _SOURCE_COMMIT_LINE.match(line)
        if commit_match is not None:
            commit = commit_match.group(1)
        else:
            kept.append(line)
    # The part marker is the LAST body line (before the Source-Commit line the builder appends).
    while kept and not kept[-1].strip():
        kept.pop()
    part_match = _PART_LINE.match(kept[-1]) if kept else None
    if part_match is not None:
        part = int(part_match.group(1))
        kept.pop()
    if pattern == LIMITATIONS_TITLE_PATTERN:
        kept = _strip_lead_in(kept)
    elif is_faq:
        # Drop the "FAQ: <question>" line itself and the blank line after it; the answer (if any) is
        # the install guidance. A bare FAQ question with no answer at all is not install content,
        # same as before TC-574 - only a question with a real answer behind it is promoted.
        if kept and kept[0].startswith(_FAQ_PREFIX):
            kept = kept[1:]
        while kept and not kept[0].strip():
            kept = kept[1:]
        if not kept:
            return None
    return _Chunk(title=title, text="\n".join(kept).strip("\n"), commit=commit, part=part, is_faq=is_faq)


def _assemble(chunks: list[_Chunk]) -> ReadmeSection | None:
    """One section from the collected chunks of a pattern. Chunks are grouped by title (first-seen
    order); a group is put in ``Part:`` order when every chunk of it carries a marker."""
    if not chunks:
        return None
    titles: list[str] = []
    groups: dict[str, list[_Chunk]] = {}
    for chunk in chunks:
        if chunk.title not in groups:
            titles.append(chunk.title)
            groups[chunk.title] = []
        groups[chunk.title].append(chunk)
    ordered = True
    pieces: list[str] = []
    for title in titles:
        group = groups[title]
        if len(group) == 1:
            pass  # one chunk is trivially in order
        elif all(chunk.part is not None for chunk in group):
            group = sorted(group, key=lambda chunk: chunk.part or 0)
        else:
            ordered = False
        pieces.extend(chunk.text for chunk in group if chunk.text.strip())
    text = "\n\n".join(pieces)
    commit = next((chunk.commit for chunk in chunks if chunk.commit), None)
    if not text.strip():
        return None
    # G3/TC-659: True only when every contributing chunk was FAQ-promoted (never a real heading-based
    # Doc chunk) - the weaker-signal case merge_sections demotes below a live, heading-based README.
    all_faq = all(chunk.is_faq for chunk in chunks)
    return ReadmeSection(
        title="; ".join(titles),
        text=text,
        commit=commit,
        ordered=ordered,
        parts=len(chunks),
        all_faq=all_faq,
    )


_NOTICE_PREFIX = "FQN: Doc: Extraction notice"
_IMPORT_WARNING = re.compile(
    r"\d+ of \d+ source files do not parse as written;.*?cannot be imported at this commit\.",
)


def _import_warning(texts: list[str]) -> str | None:
    """TC-561: the "N of M source files do not parse as written; ...; the library cannot be imported at this
    commit." statement of the Extraction notice chunk, or None when the index holds no such notice."""
    for text in texts:
        if not text.startswith(_NOTICE_PREFIX):
            continue
        match = _IMPORT_WARNING.search(" ".join(text.split()))
        if match is not None:
            return match.group(0)
    return None


def _documents_text(documents: Mapping[str, Mapping[str, str]]) -> list[str]:
    texts: list[str] = []
    for record in documents.values():
        text = record.get("text") if isinstance(record, Mapping) else None
        if isinstance(text, str):
            texts.append(text)
    return texts


def sections_from_documents(documents: Mapping[str, Mapping[str, str]]) -> ReadmeSections:
    """The limitations, installation and capabilities sections held by *documents* (a generation's
    ``lexical_index.documents``: id -> ``{"text": ...}``). Pure."""
    texts = _documents_text(documents)

    def section(pattern: str) -> ReadmeSection | None:
        chunks = [chunk for chunk in (_parse_chunk(text, pattern) for text in texts) if chunk is not None]
        return _assemble(chunks)

    return ReadmeSections(
        limitations=section(LIMITATIONS_TITLE_PATTERN),
        install=section(INSTALL_TITLE_PATTERN),
        capabilities=section(CAPABILITIES_TITLE_PATTERN),
        import_warning=_import_warning(texts),
    )


def read_readme_sections(store: Any, scope: Scope) -> ReadmeSections:
    """The README sections of the active ``self_extracted`` generation of *scope*. Never raises: a store
    that fails, no active generation, or a generation without documents all yield the empty result."""
    try:
        key = "::".join((scope.family, scope.platform, _SOURCE_KIND))
        generation_id = store.read_active(key)
        if not generation_id:
            return ReadmeSections()
        manifest = store.read_generation(key, generation_id)
        lexical = manifest.payload.get("lexical_index") or {}
        documents = lexical.get("documents") or {}
        return sections_from_documents(documents)
    except Exception:  # noqa: BLE001 - README text is a best-effort extra; it must never fail the tool
        return ReadmeSections()


# ---------------------------------------------------------------------
# G3/TC-561: the same sections, read from the repository's own README markdown.
# ---------------------------------------------------------------------

_MARKDOWN_HEADING = re.compile(r"^(#{1,6})[ \t]+(.+?)[ \t]*#*[ \t]*$")
_MARKDOWN_FENCE = re.compile(r"^[ \t]*(```|~~~)")
# Level 2 to 4 headings only: level 1 is the document title.
_MARKDOWN_LEVELS = range(2, 5)
_MARKDOWN_PATTERNS: dict[str, re.Pattern[str]] = {
    "install": re.compile(r"install|getting started", re.IGNORECASE),
    "limitations": re.compile(
        r"limitation|cannot do|can't do|not included|not supported|known issues", re.IGNORECASE
    ),
    "capabilities": re.compile(r"capabilit|what it can do", re.IGNORECASE),
    "formats": re.compile(
        r"\b(?:supported|save|load|input|output|file)\s+(?:file\s+)?formats?\b|\bformats?\s+supported\b|^formats?$",
        re.IGNORECASE,
    ),
}
# G3/TC-798: the formats pattern also matches EXAMPLE headings ("Convert Every Input Format to PDF", "Handle
# an Unrecognized 3D File Format") whose bodies are code recipes, not a statement of what is supported. A
# formats heading is a noun phrase ("Supported formats", "Save formats", "Output formats and limits"); one
# that opens with an imperative verb is a how-to and is rejected, unless it is just that verb directly
# followed by "formats" ("Save formats", "Load formats").
_IMPERATIVE_HEADING_VERBS = frozenset(
    "add build call check choose configure convert create detect export format generate get handle "
    "import insert load make open pass print read render save set show use work write".split()
)
_VERB_THEN_FORMATS = re.compile(r"^\w+\s+(?:file\s+)?formats?$", re.IGNORECASE)


def _is_example_heading(title: str) -> bool:
    """True for a heading that opens with an imperative verb and is not simply "<verb> formats"."""
    words = title.split()
    if not words or words[0].lower() not in _IMPERATIVE_HEADING_VERBS:
        return False
    return _VERB_THEN_FORMATS.match(title.strip()) is None


def _has_prose_or_table(body: str) -> bool:
    """False when *body* is only fenced code and blank lines: a code snippet states no supported format."""
    in_fence = False
    for line in body.splitlines():
        if _MARKDOWN_FENCE.match(line):
            in_fence = not in_fence
        elif not in_fence and line.strip():
            return True
    return False


def _markdown_headings(lines: list[str]) -> list[tuple[int, int, str]]:
    """``(line index, level, title)`` of each ATX heading outside a fenced code block."""
    headings: list[tuple[int, int, str]] = []
    in_fence = False
    for index, line in enumerate(lines):
        if _MARKDOWN_FENCE.match(line):
            in_fence = not in_fence
            continue
        if in_fence:
            continue
        match = _MARKDOWN_HEADING.match(line)
        if match is not None:
            headings.append((index, len(match.group(1)), match.group(2).strip()))
    return headings


def _pick_markdown_section(
    lines: list[str],
    headings: list[tuple[int, int, str]],
    pattern: re.Pattern[str],
    commit: str | None,
    *,
    strict_formats: bool = False,
) -> ReadmeSection | None:
    """The README section(s) whose heading matches *pattern*, each running to the next heading of the same or
    a higher level (its sub-sections included). A matching heading inside an already picked section is part
    of it; a heading that ends in a question mark is a FAQ question, never a section. *strict_formats*
    (G3/TC-798, the formats section only) also rejects an imperative-verb example heading and a body that is
    only fenced code."""
    titles: list[str] = []
    bodies: list[str] = []
    picked_until = -1
    for position, (line, level, title) in enumerate(headings):
        if line < picked_until or level not in _MARKDOWN_LEVELS:
            continue
        if title.endswith("?") or pattern.search(title) is None:
            continue
        if strict_formats and _is_example_heading(title):
            continue
        end = len(lines)
        for next_line, next_level, _ in headings[position + 1 :]:
            if next_level <= level:
                end = next_line
                break
        body = "\n".join(lines[line + 1 : end]).strip("\n")
        if not body.strip() or (strict_formats and not _has_prose_or_table(body)):
            continue
        titles.append(title)
        bodies.append(body)
        picked_until = end
    if not bodies:
        return None
    return ReadmeSection(
        title="; ".join(titles), text="\n\n".join(bodies), commit=commit, ordered=True, parts=len(bodies)
    )


def sections_from_markdown(text: str, *, commit: str | None = None) -> ReadmeSections:
    """The installation, limitations, capabilities and formats sections of a README's markdown *text*, taken
    from its headings. Pure. *commit* is the commit the README was fetched at (``Source-Commit`` of the
    index chunks has no equivalent in a raw README)."""
    lines = text.splitlines()
    headings = _markdown_headings(lines)

    def pick(name: str) -> ReadmeSection | None:
        return _pick_markdown_section(
            lines, headings, _MARKDOWN_PATTERNS[name], commit, strict_formats=name == "formats"
        )

    return ReadmeSections(
        limitations=pick("limitations"),
        install=pick("install"),
        capabilities=pick("capabilities"),
        formats=pick("formats"),
        introduction=_markdown_introduction(lines, headings, commit),
    )


# A line of a README's head that is decoration, not prose: a badge or image, raw HTML, a quote, a table.
_DECORATION_LINE = re.compile(r"^(?:\[!\[|!\[|<|>|\|)")


def _markdown_introduction(
    lines: list[str], headings: list[tuple[int, int, str]], commit: str | None
) -> ReadmeSection | None:
    """G3/TC-887: the prose between the README's ``#`` title and its next heading - or None when the README
    has no level-1 title or no prose there. Code fences, badges, images, HTML and quotes are left out."""
    if not headings or headings[0][1] != 1:
        return None
    start = headings[0][0] + 1
    end = headings[1][0] if len(headings) > 1 else len(lines)
    kept: list[str] = []
    in_fence = False
    for line in lines[start:end]:
        if _MARKDOWN_FENCE.match(line):
            in_fence = not in_fence
        elif not in_fence and not _DECORATION_LINE.match(line.strip()):
            kept.append(line)
    body = "\n".join(kept).strip("\n")
    if not body.strip():
        return None
    return ReadmeSection(title="introduction", text=body, commit=commit, ordered=True, parts=1)


# ---------------------------------------------------------------------
# G3/TC-887: hold the index's sections against the pinned README.
# ---------------------------------------------------------------------

# Lines the page generator writes itself: chunk markers, its note about upstream counts. Not README text.
_GENERATOR_LINE = re.compile(r"^(?:Part:\s*\d+\s+of\s+\d+|Note: counts stated in this section)")

# The README headings that make up the counterpart of an index section the page rewrote.
_COUNTERPART_PATTERNS: dict[str, re.Pattern[str]] = {
    "capabilities": re.compile(r"capabilit|what it can do|^api reference$", re.IGNORECASE),
    "install": re.compile(
        r"^(?:installation|install|dependencies|quick start|getting started)\b", re.IGNORECASE
    ),
    "limitations": _MARKDOWN_PATTERNS["limitations"],
}


def _squash(text: str) -> str:
    return " ".join(text.split())


class _PinnedText:
    """A README text that finds a line in itself: exactly (whitespace-normalised), or with its backticks
    ignored, in which case the README's own characters are given back."""

    def __init__(self, readme: str) -> None:
        self.exact = _squash(readme)
        positions = [index for index, char in enumerate(self.exact) if char != "`"]
        self.bare = "".join(self.exact[index] for index in positions)
        self.positions = positions

    def find(self, line: str) -> str | None:
        """The README's text for *line* (which may differ from it in backticks only), or None."""
        squashed = _squash(line)
        if squashed in self.exact:
            return squashed
        key = _squash(line.replace("`", ""))
        start = self.bare.find(key) if key else -1
        if start < 0:
            return None
        first, last = self.positions[start], self.positions[start + len(key) - 1] + 1
        # A code span that opens just before the match, or closes just after it, belongs to the match.
        opens = self.exact[:first].endswith("`")
        closes = self.exact[last:].startswith("`")
        if self.exact[first:last].count("`") % 2:
            first, last = (first - 1, last) if opens else (first, last + 1 if closes else last)
        elif opens and closes:
            first, last = first - 1, last + 1
        return self.exact[first:last]


@lru_cache(maxsize=8)
def _pinned_text(readme: str) -> _PinnedText:
    return _PinnedText(readme)


def _loose(text: str) -> str:
    """*text* without link targets, list markers, backticks and emphasis marks, in lower case on one line."""
    text = re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", text)
    text = re.sub(r"(?m)^\s*(?:[-*+]|\d+[.)])\s+", "", text)
    return _squash(re.sub(r"[`*]", "", text)).lower()


_loose_readme = lru_cache(maxsize=8)(_loose)


def occurs_in_readme(fragment: str, readme: str) -> bool:
    """True when *fragment* is in *readme*, ignoring whitespace runs, backticks, emphasis marks, link
    targets and letter case: used to tell a statement the README makes from one it does not."""
    return _loose(fragment).rstrip(".") in _loose_readme(readme)


def _held_text(text: str, pinned: _PinnedText) -> tuple[str, bool]:
    """``(text in the README's own characters, True when some line of it is not in the README)``. A table
    row or a generator line the README does not hold is left out: neither is a README statement."""
    held: list[str] = []
    foreign = False
    for line in text.split("\n"):
        stripped = line.strip()
        if not stripped or _squash(stripped) in pinned.exact:
            held.append(line)
            continue
        if _GENERATOR_LINE.match(stripped):
            continue
        found = pinned.find(stripped)
        if found is not None:
            held.append(line[: len(line) - len(line.lstrip())] + found)
        elif not stripped.startswith("|"):
            foreign = True
            held.append(line)
    return "\n".join(held), foreign


def _same_commit(first: str | None, second: str | None) -> bool:
    if not first or not second:
        return True
    return first.lower().startswith(second.lower()) or second.lower().startswith(first.lower())


@lru_cache(maxsize=96)
def _pin_section(name: str, section: ReadmeSection, readme: str, commit: str | None) -> ReadmeSection:
    if not _same_commit(section.commit, commit):
        return section  # a section of another commit is not comparable with this README
    held, foreign = _held_text(section.text, _pinned_text(readme))
    if not foreign:
        if held == section.text:
            return section
        return replace(section, text=held, restored=max(0, held.count("`") - section.text.count("`")))
    lines = readme.splitlines()
    counterpart = _pick_markdown_section(
        lines, _markdown_headings(lines), _COUNTERPART_PATTERNS[name], commit
    )
    if counterpart is None:
        return replace(section, unpinned=True)
    if section.all_faq:
        return section  # merge_sections gives a FAQ answer up for the README's own installation section
    return replace(counterpart, superseded=section.text)


def pinned_sections(index: ReadmeSections, readme: str, *, commit: str | None = None) -> ReadmeSections:
    """*index* (the index's sections) held against *readme*, the repository README at *commit*: see the
    module docstring. Pure."""

    def pin(name: str) -> ReadmeSection | None:
        section = getattr(index, name)
        return None if section is None else _pin_section(name, section, readme, commit)

    return replace(
        index, limitations=pin("limitations"), install=pin("install"), capabilities=pin("capabilities")
    )


def merge_sections(primary: ReadmeSections | None, fallback: ReadmeSections | None) -> ReadmeSections | None:
    """*primary* with each section it lacks taken from *fallback* (the index wins; the README fills the
    rest). ``None`` only when both are ``None``.

    G3/TC-659: one exception to "the index wins" - ``install`` only. When *primary*'s install section
    is ``all_faq`` (every contributing chunk was FAQ-promoted, G3/TC-574's install-only exception,
    never a real ``## Installation``-heading chunk) AND *fallback* has an install section of its own,
    *fallback*'s install wins instead: a live, heading-based README section is a stronger signal than
    a furnished page's FAQ answer, which can go stale (CELLS-CPP-010: authored before a README repin,
    never refreshed) while the real README keeps moving. An index install section backed by at least
    one real heading-based chunk is unaffected and still wins as before; so does the original TC-574
    case, where install content is ONLY ever available as an FAQ chunk (the fallback README has no
    install section of its own to prefer).
    """
    if fallback is None:
        return primary
    if primary is None:
        return fallback
    install = primary.install
    if install is not None and install.all_faq and fallback.install is not None:
        install = fallback.install
    return ReadmeSections(
        limitations=primary.limitations or fallback.limitations,
        install=install or fallback.install,
        capabilities=primary.capabilities or fallback.capabilities,
        formats=primary.formats or fallback.formats,
        import_warning=primary.import_warning or fallback.import_warning,
        introduction=primary.introduction or fallback.introduction,
    )
