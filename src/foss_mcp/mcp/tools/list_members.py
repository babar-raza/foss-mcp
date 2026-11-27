"""list_members: the class graph - every method, property, and enum value a symbol declares.

Reuses ``get_symbol``'s exact-FQN lookup rather than a second parallel one, so an absent FQN
is the identical explicit ``NotFound`` in both tools, never a near match invented here. An
``Example: ...`` or ``Doc: ...`` pseudo-FQN is not a symbol, so it is a ``NotFound`` here too
(TC-386) rather than an empty member list.
"""

from __future__ import annotations

from foss_mcp.indexing.chunk_builder import NOT_IMPLEMENTED_PHRASE
from foss_mcp.indexing.generation_manifest import GenerationManifestStore
from foss_mcp.mcp.routing import Scope
from foss_mcp.mcp.tools.get_symbol import (
    _TYPE_LIMITATION_PREFIX,
    NotedResolvedSignature,
    NotedSignature,
    NotFound,
    ResolvedSignature,
    get_symbol,
)


def list_members(store: GenerationManifestStore, scope: Scope, fqn: str) -> tuple[str, ...] | NotFound:
    """Every method, property, and enum member *fqn* declares, in declaration order - methods
    first, then properties, then enum members. An absent FQN returns the same ``NotFound``
    ``get_symbol`` would. Base types are NOT included here - a base type is not a child of *fqn*,
    it stays exposed only through ``get_symbol``'s own ``bases`` field.

    TC-794 (RD2-254): a Python re-export shell FQN is answered with its definition's members -
    ``get_symbol`` resolves the shell to its definition before this
    function reads ``methods``/``properties``/``members`` off it, so both tools agree.

    TC-639 (KD2, G3/REQ-G3-015): this tool's return shape is a flat ``tuple[str, ...]`` - it has no
    field to add a ``known_defects`` list to without breaking its existing, simple contract. Its
    established precedent (TC-559's own type-level ``Limitation:`` line, below) is to PREPEND any
    type-level disclosure line directly into that same tuple, so it is chosen here too: a type-level
    known-defect disclosure line is prepended the same way, right after the limitation line and
    before the member lists.

    G3/TC-906 (F14): a ``<Type>.<member>`` answer carries the same warnings ``get_symbol`` gives for
    that name - the type-level limitation line and the known-defect lines lead the member's own lines
    (``save`` is exactly the member a data-loss entry is about).
    """
    signature = get_symbol(store, scope, fqn)
    if isinstance(signature, NotFound):
        return signature
    # TC-822 (RD2-208): a .NET answer with ``[event]`` / ``[readonly]`` / ``[static, readonly]`` members
    # carries one line that explains those tags. TC-840: it is an explanatory convention note, so it never
    # precedes a ``Limitation:`` / known-defect / "not implemented" line - it sits right after them, ahead of
    # the member lines.
    tag_note = signature.notes if isinstance(signature, NotedSignature | NotedResolvedSignature) else ()
    if isinstance(signature, ResolvedSignature) and signature.member:
        # TC-540: "<Type>.<member>" returns just that member's lines (all its overloads), led by the
        # warnings that apply to the name (TC-906).
        warnings = (
            tuple(line for line in signature.limitations if line not in signature.member_lines)
            + signature.known_defects
        )
        if not tag_note:
            return warnings + signature.member_lines
        flagged = tuple(line for line in signature.member_lines if NOT_IMPLEMENTED_PHRASE in line.lower())
        rest = tuple(line for line in signature.member_lines if line not in flagged)
        return warnings + flagged + tag_note + rest
    # TC-559: a type that is not implemented says so first (``Limitation: not implemented in this build ...``);
    # a member that is not implemented carries the same phrase on its own line. A working type adds nothing.
    type_limitation = tuple(
        line for line in signature.limitations if line.startswith(_TYPE_LIMITATION_PREFIX)
    )
    return (
        type_limitation
        + signature.known_defects
        + tag_note
        + signature.methods
        + signature.properties
        + signature.members
    )
