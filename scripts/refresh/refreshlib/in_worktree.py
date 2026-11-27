#!/usr/bin/env python3
"""Small steps that must run with the PREPARED repository's own code, in their own process.

``prepare`` runs this file as a script, never imports it, so the worktree's modules (not the tool's checkout)
are the ones that build the furnished page and render the ingestion command.

    python in_worktree.py page WORKTREE PILOT.json README OUT     furnished page from the pinned README
    python in_worktree.py chain WORKTREE FAMILY_PLATFORM TAG      the chart's build_chunks and ingest commands

Exit codes: 0 done; 3 the README is too thin to be a documentation page; 1 anything else.
"""

from __future__ import annotations

import json
import shlex
import subprocess
import sys
import tempfile
from pathlib import Path

EXIT_THIN_README = 3


def _use(worktree: Path, *folders: str) -> None:
    for folder in reversed(folders):
        sys.path.insert(0, str(worktree / folder))


def furnished_page(worktree: Path, pilot_file: Path, readme: Path, out: Path) -> int:
    _use(worktree, "src", "infra")
    import generate_furnished_page as generator

    pilot = json.loads(pilot_file.read_text(encoding="utf-8"))
    library = pilot["library"]
    text = readme.read_text(encoding="utf-8", errors="replace")
    try:
        fields = generator.parse_readme(library["repository"], library["commit"], text)
    except generator.ReadmeTooThinError as error:
        print(f"README too thin: {error}", file=sys.stderr)
        return EXIT_THIN_README
    page = generator.build_page_from_readme(pilot, fields)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_bytes(page.encode("utf-8"))
    print(
        json.dumps(
            {"found": list(fields.found), "missing": list(fields.missing), "examples": fields.example_count}
        )
    )
    return 0


def chain(worktree: Path, key: str, tag: str) -> int:
    _use(worktree, "scripts/release", "scripts/deploy", "src", "infra")
    import regenerate_local as regen

    (pilot,) = regen.pilots.select_pilots(regen.pilots.load_pilots(), [key])
    with tempfile.TemporaryDirectory() as values_dir:
        (values_file,) = regen.pilots.write_values([pilot], Path(values_dir))
        command = regen.helm_template_command(pilot, tag, values_file, regen.CHART)
        rendered = subprocess.run(command, capture_output=True, text=True, encoding="utf-8", check=False)
    if rendered.returncode != 0:
        print(rendered.stderr[-2000:], file=sys.stderr)
        return 1
    joined, dropped = regen.build_chain(
        regen.extract_job_args(rendered.stdout), epoch=regen.DEFAULT_SOURCE_DATE_EPOCH
    )
    segments: list[list[str]] = [[]]
    for token in shlex.split(joined):
        if token == "&&":
            segments.append([])
        else:
            segments[-1].append(token)
    print(
        json.dumps(
            {
                "segments": segments,
                "dropped": dropped,
                "memory": regen.memory_cap(pilot),
                "dimension": regen.EXPECTED_VECTOR_DIMENSION,
                "pilot": pilot,
            }
        )
    )
    return 0


def main(argv: list[str]) -> int:
    if len(argv) == 5 and argv[0] == "page":
        return furnished_page(Path(argv[1]), Path(argv[2]), Path(argv[3]), Path(argv[4]))
    if len(argv) == 4 and argv[0] == "chain":
        return chain(Path(argv[1]), argv[2], argv[3])
    print(__doc__, file=sys.stderr)
    return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
