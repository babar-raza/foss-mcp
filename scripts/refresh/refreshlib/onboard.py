"""The file edits that add one library, or move one library's pin, in a prepared copy of the repository.

Each edit is a small, targeted text change that keeps every comment and the existing layout. Anything that cannot
be derived with certainty becomes a "manual" item in the proposal instead of a guess. Tests pins are never edited:
a test that fails after these edits is reported for a person to re-pin or fix.
"""

from __future__ import annotations

import ast
import re
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from refreshlib.common import SAFE_PATH_RE, RefreshError, chart_pilots, load_yaml, pilot_key, write_text

COMPOSE = "docker-compose.yml"
VALUES = "infra/helm/foss-mcp/values.yaml"
DOCKERFILE = "Dockerfile.ingestion"
HOSTING = "infra/hosting"
PILOTS_PY = "scripts/deploy/pilots.py"
REGEN_PY = "scripts/release/regenerate_local.py"
IDENTITY_PY = "src/foss_mcp/mcp/identity.py"
EXTRACTION_PY = "src/foss_mcp/extraction/run_extraction.py"
# The chart's library keys that become build_chunks.py flags, in the Job template's order.
LIBRARY_FLAGS = (
    ("repository", "--library-repository"),
    ("commit", "--library-commit"),
    ("platform", "--library-platform"),
    ("csproj", "--library-csproj"),
    ("packageName", "--library-package-name"),
    ("modulePath", "--library-module-path"),
    ("crateName", "--library-crate-name"),
    ("javaPackages", "--library-java-packages"),
    ("cppSourceDir", "--library-cpp-source-dir"),
    ("cppTarget", "--library-cpp-target"),
    ("cppWarnings", "--library-cpp-warnings"),
    ("cppVerifyMode", "--library-cpp-verify-mode"),
    ("cppCompat", "--library-cpp-compat"),
)


def _read(root: Path, relative: str) -> str:
    return (Path(root) / relative).read_text(encoding="utf-8")


def _write(root: Path, relative: str, text: str) -> None:
    write_text(Path(root) / relative, text)


def _replace_once(text: str, old: str, new: str, where: str) -> str:
    if text.count(old) != 1:
        raise RefreshError(f"{where}: expected exactly one {old!r}, found {text.count(old)}")
    return text.replace(old, new)


# -- what a new pilot looks like ------------------------------------------------------------------------------


def java_packages(paths: list[str]) -> str | None:
    """The common root package of the library's Java sources, from their directory layout."""
    packages = []
    for path in paths:
        match = re.search(
            r"(?:^|/)(?:src/main/java|main/java|src|main)/((?:[a-z0-9_]+/)+)[A-Z]\w*\.java$", path
        )
        if match and "/test" not in "/" + path:
            packages.append(match.group(1).rstrip("/").split("/"))
    packages = [p for p in packages if p[0] in {"com", "org", "net", "io"}]
    if not packages:
        return None
    common = packages[0]
    for parts in packages[1:]:
        length = 0
        while length < min(len(common), len(parts)) and common[length] == parts[length]:
            length += 1
        common = common[:length]
    return ".".join(common) if len(common) >= 2 else None


def library_block(
    repository: str,
    commit: str,
    platform: str,
    tree: Mapping[str, Any],
    onboarding: Mapping,
    source_paths: list[str],
) -> tuple[dict[str, str], str | None, list[str]]:
    """``(library, manifestPath, manual items)`` for the chart entry of a new pilot."""
    manual: list[str] = []
    library = {
        "repository": repository,
        "commit": commit,
        "platform": onboarding["library_platform"][platform],
    }
    manifests = list(tree.get("build_manifests") or [])
    manifest = manifests[0] if manifests else None
    # An upstream file name: the chart, the compose file and the container scripts put it into shell commands,
    # one of which runs beside the gateway key.
    if manifest is not None and not SAFE_PATH_RE.fullmatch(manifest):
        raise RefreshError(
            f"the build manifest path {manifest[:120]!r} holds characters that may not enter a command; "
            "a person has to onboard this library"
        )
    if manifest is None:
        manual.append(
            "no build manifest: choose the pilot's manifestPath (none is set, so no product-reference "
            "sidecar is fetched) and decide how the library is installed"
        )
    declared = tree.get("manifest_package")
    required = {"go": "modulePath", "rust": "crateName", "typescript": "packageName"}
    if platform == "net":
        if manifest:
            library["csproj"] = manifest
        if len(manifests) > 1:
            manual.append(f"{len(manifests)} project files; confirm library.csproj = {manifest}")
    elif platform == "java":
        packages = java_packages(source_paths)
        if packages:
            library["javaPackages"] = packages
            manual.append(f"confirm library.javaPackages = {packages} (derived from the source layout)")
        else:
            manual.append("set library.javaPackages (it could not be derived)")
    elif platform in required:
        if declared:
            library[required[platform]] = declared
        else:
            manual.append(f"set library.{required[platform]} (the manifest declares no name)")
    elif platform == "cpp":
        manual.append("set library.cppSourceDir, cppTarget, cppWarnings and cppVerifyMode (not derivable)")
    return library, manifest, manual


def pilot_entry(
    family: str,
    platform: str,
    library: Mapping[str, str],
    manifest: str | None,
    max_types: int,
    memory: str | None = None,
) -> dict[str, Any]:
    key = f"{family}_{platform}"
    entry: dict[str, Any] = {
        "family": family,
        "platform": platform,
        "sourceKind": "self_extracted",
        "heldBy": f"ingestion-{family}-{platform}",
        "apiSurface": f"/app/fixtures/{key}/api_surface.json",
        "title": f"{family}/{platform} API surface",
        "maxTypes": max_types,
    }
    if memory:
        entry["ingestionMemoryLimit"] = memory
    entry["furnishedPage"] = f"/app/fixtures/furnished/{key}/pages/_index.md"
    if manifest:
        entry["manifestPath"] = manifest
    entry["library"] = dict(library)
    return entry


def _values_block(entry: Mapping[str, Any]) -> list[str]:
    lines = []
    for index, (name, value) in enumerate((k, v) for k, v in entry.items() if k != "library"):
        lines.append(f"    {'- ' if index == 0 else '  '}{name}: {value}")
    lines.append("      library:")
    for name, value in entry["library"].items():
        rendered = f'"{value}"' if name == "commit" or str(value).startswith("@") else value
        lines.append(f"        {name}: {rendered}")
    return lines


def add_chart_pilot(root: Path, entry: Mapping[str, Any]) -> None:
    lines = _read(root, VALUES).split("\n")
    try:
        start = lines.index("  pilots:", lines.index("ingestion:"))
    except ValueError as error:
        raise RefreshError(f"{VALUES}: cannot find ingestion.pilots") from error
    last = start
    for number in range(start + 1, len(lines)):
        line = lines[number]
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        if line.startswith("    "):
            last = number
            continue
        break
    lines[last + 1 : last + 1] = _values_block(entry)
    _write(root, VALUES, "\n".join(lines))
    added = [p for p in chart_pilots(root) if pilot_key(p) == f"{entry['family']}_{entry['platform']}"]
    if added != [dict(entry)]:
        raise RefreshError(f"{VALUES}: the appended pilot does not read back as written")


# -- docker-compose.yml ---------------------------------------------------------------------------------------


def next_host_port(compose: str) -> int:
    ports = [int(p) for p in re.findall(r'"(\d{4,5}):8080"', compose)]
    if not ports:
        raise RefreshError(f"{COMPOSE}: no published serving port found")
    return max(ports) + 1


def compose_services(entry: Mapping[str, Any], port: int) -> str:
    family, platform = entry["family"], entry["platform"]
    key, name = f"{family}_{platform}", f"{family}-{platform}"
    library = entry["library"]
    chunks = f"/tmp/{key}_chunks.json"
    command = [
        "python /app/infra/build_chunks.py",
        f"--api-surface {entry['apiSurface']}",
        f'--title "{entry["title"]}"',
        f"--max-types {entry['maxTypes']}",
        f"--furnished-page {entry['furnishedPage']}",
    ]
    command += [f"{flag} {library[k]}" for k, flag in LIBRARY_FLAGS if k in library]
    command += [
        f"--verification-cache /app/fixtures/verified_examples/{key}.json",
        f"--verification-cache-out /data/manifests/verification_cache_{key}.json",
        f"--out {chunks}",
        "&&",
        "python /app/infra/ingest.py",
        f"--family {family}",
        f"--platform {platform}",
        "--source-kind self_extracted",
        f"--chunks {chunks}",
        "--manifest-store /data/manifests",
        "--embedding-provider foss_mcp.indexing.hashing_embedding_provider:HashingEmbeddingProvider",
        "--vector-scope examples",
        "--vector-decimals 5",
        f"--api-surface {entry['apiSurface']}",
        f"--held-by {entry['heldBy']}",
    ]
    if entry.get("manifestPath"):
        command += [
            "&&",
            "{ python /app/infra/fetch_product_reference.py",
            f"--repository {library['repository']}",
            f"--platform {platform}",
            f"--manifest-path {entry['manifestPath']}",
            f"--ref {library['commit']}",
            f"--output /data/manifests/product_reference_{key}.json",
            f'|| echo "WARNING: fetch_product_reference.py failed for {family}/{platform} (exit $?)"; }}',
            "&&",
            "{ python /app/infra/verify_product_reference_install.py",
            f"--family {family}",
            f"--platform {platform}",
            "--manifests-dir /data/manifests",
            "|| true; }",
        ]
    command += [
        "&&",
        "{ python /app/infra/fetch_recent_releases.py",
        f"--repository {library['repository']}",
        f"--output /data/manifests/recent_releases_{key}.json",
        "|| true; }",
    ]
    body = "\n".join(f"        {line}" for line in command)
    return f"""
  # Added by scripts/refresh: {family}/{platform}, source_repository {library["repository"]},
  # source_commit {library["commit"]}.
  ingest-{name}:
    build:
      context: .
      dockerfile: Dockerfile.ingestion
    image: foss-mcp-ingestion:local
    volumes:
      - manifests-{name}:/data/manifests
    entrypoint: ["sh", "-c"]
    command:
      - >-
{body}

  serving-{name}:
    <<: *serving-base
    ports:
      - "{port}:8080"
    volumes:
      - manifests-{name}:/data/manifests
    environment:
      FOSS_MCP_FAMILY: {family}
      FOSS_MCP_PLATFORM: {platform}
      FOSS_MCP_SOURCE_KIND: self_extracted
      FOSS_MCP_EMBEDDING_GATEWAY_ENDPOINT: ${{FOSS_MCP_EMBEDDING_GATEWAY_ENDPOINT:-}}
      FOSS_MCP_EMBEDDING_GATEWAY_API_KEY: ${{FOSS_MCP_EMBEDDING_GATEWAY_API_KEY:-}}
"""


def add_compose(root: Path, entry: Mapping[str, Any]) -> int:
    text = _read(root, COMPOSE)
    volumes = list(re.finditer(r"(?m)^  manifests-[a-z0-9-]+:\n", text))
    if not volumes:
        raise RefreshError(f"{COMPOSE}: no manifests volume found")
    name = f"{entry['family']}-{entry['platform']}"
    end = volumes[-1].end()
    text = text[:end] + f"  manifests-{name}:\n" + text[end:]
    port = next_host_port(text)
    text = text.rstrip("\n") + "\n" + compose_services(entry, port)
    _write(root, COMPOSE, text)
    return port


# -- the other rosters ----------------------------------------------------------------------------------------


def add_dockerfile_copy(root: Path, key: str) -> None:
    lines = _read(root, DOCKERFILE).split("\n")
    copies = [
        i
        for i, line in enumerate(lines)
        if re.match(r"COPY tests/fixtures/[a-z0-9_]+/api_surface\.json ", line)
    ]
    if not copies:
        raise RefreshError(f"{DOCKERFILE}: no api_surface COPY line found")
    lines.insert(
        copies[-1] + 1, f"COPY tests/fixtures/{key}/api_surface.json ./fixtures/{key}/api_surface.json"
    )
    _write(root, DOCKERFILE, "\n".join(lines))


def add_hosting(root: Path, family: str, platform: str) -> list[str]:
    """pilots.txt, the recorded demo compose and nginx files. The public gateway is rendered separately."""
    pilot, name = f"{family}/{platform}", f"{family}-{platform}"
    pilots = [line for line in _read(root, f"{HOSTING}/pilots.txt").split("\n") if line.strip()]
    _write(root, f"{HOSTING}/pilots.txt", "\n".join(sorted([*pilots, pilot])) + "\n")

    compose = _read(root, f"{HOSTING}/compose.yaml")
    blocks = re.findall(r"(?ms)^  mcp-[a-z0-9]+-[a-z]+:\n.*?(?=^  mcp-|^networks:)", compose)
    services = [b for b in blocks if "FOSS_MCP_PILOT" in b]
    if not services:
        raise RefreshError(f"{HOSTING}/compose.yaml: no pilot service found")
    template = services[-1]
    old = re.search(r'FOSS_MCP_PILOT: "([a-z0-9]+)/([a-z]+)"', template)
    if not old:
        raise RefreshError(f"{HOSTING}/compose.yaml: the last pilot service has no pilot name")
    block = template.replace(f"mcp-{old[1]}-{old[2]}", f"mcp-{name}").replace(
        f'"{old[1]}/{old[2]}"', f'"{pilot}"'
    )
    compose = _replace_once(
        compose, "  mcp-gateway:\n", block + "  mcp-gateway:\n", f"{HOSTING}/compose.yaml"
    )
    _write(root, f"{HOSTING}/compose.yaml", compose)

    nginx = _read(root, f"{HOSTING}/nginx.conf").split("\n")
    locations = [i for i, line in enumerate(nginx) if re.match(r"\s*location ~ \^/[a-z0-9]+/[a-z]+\(", line)]
    if not locations:
        raise RefreshError(f"{HOSTING}/nginx.conf: no per-pilot location found")
    indent = nginx[locations[-1]][: len(nginx[locations[-1]]) - len(nginx[locations[-1]].lstrip())]
    line = (
        f"{indent}location ~ ^/{pilot}(?:/(?<rest>mcp/?)?)?$ {{ set $pilot {name}; proxy_set_header Host "
        "mcp-$pilot; proxy_pass http://mcp-$pilot:8080/$rest$is_args$args; }"
    )
    nginx.insert(locations[-1] + 1, line)
    _write(root, f"{HOSTING}/nginx.conf", "\n".join(nginx))
    return [f"{HOSTING}/pilots.txt", f"{HOSTING}/compose.yaml", f"{HOSTING}/nginx.conf"]


def bump_pilot_count(root: Path) -> int:
    count = len(chart_pilots(root))
    text = _read(root, PILOTS_PY)
    text, replaced = re.subn(r"(?m)^PILOT_COUNT = \d+$", f"PILOT_COUNT = {count}", text)
    if replaced != 1:
        raise RefreshError(f"{PILOTS_PY}: PILOT_COUNT not found")
    _write(root, PILOTS_PY, text)
    return count


def _dict_value(source: str, variable: str, key: str | None) -> ast.expr:
    for node in ast.parse(source).body:
        target = node.targets[0] if isinstance(node, ast.Assign) else getattr(node, "target", None)
        if isinstance(target, ast.Name) and target.id == variable and isinstance(node.value, ast.Dict):
            if key is None:
                return node.value
            for name, value in zip(node.value.keys, node.value.values, strict=True):
                if isinstance(name, ast.Constant) and name.value == key:
                    return value
    raise RefreshError(f"{variable}[{key!r}] not found")


def _insert_before_closer(source: str, node: ast.expr, addition: str) -> str:
    """Insert *addition* as the last element of the tuple or dict literal *node*."""
    lines = source.splitlines(keepends=True)
    offset = sum(len(line) for line in lines[: node.end_lineno - 1])
    column = len(lines[node.end_lineno - 1].encode("utf-8")[: node.end_col_offset].decode("utf-8"))
    closer = offset + column - 1
    head = source[:closer].rstrip()
    if not head.endswith(","):
        head += ","
    tail = source[closer:]
    return f"{head} {addition}\n{tail}" if node.lineno != node.end_lineno else f"{head} {addition}{tail}"


def add_cohort(root: Path, key: str, cohort: str) -> None:
    source = _read(root, REGEN_PY)
    source = _insert_before_closer(source, _dict_value(source, "COHORTS", cohort), f'"{key}",')
    ast.parse(source)
    _write(root, REGEN_PY, source)


def add_family_display(root: Path, family: str, display: str) -> bool:
    source = _read(root, IDENTITY_PY)
    table = _dict_value(source, "FAMILY_DISPLAY", None)
    if any(isinstance(k, ast.Constant) and k.value == family for k in table.keys):
        return False
    source = _insert_before_closer(source, table, f'"{family}": "{display}",')
    ast.parse(source)
    _write(root, IDENTITY_PY, source)
    return True


def set_recommended_max_types(root: Path, pilot: str, value: int) -> None:
    source = _read(root, EXTRACTION_PY)
    table = _dict_value(source, "RECOMMENDED_MAX_TYPES", None)
    existing = {k.value for k in table.keys if isinstance(k, ast.Constant)}
    if pilot in existing:
        source, replaced = re.subn(rf'(?m)^(\s*"{re.escape(pilot)}": )\d+,', rf"\g<1>{value},", source)
        if replaced != 1:
            raise RefreshError(f"{EXTRACTION_PY}: cannot re-set RECOMMENDED_MAX_TYPES[{pilot!r}]")
    else:
        source = _insert_before_closer(source, table, f'"{pilot}": {value},')
    ast.parse(source)
    _write(root, EXTRACTION_PY, source)


def write_product_manifest(
    root: Path, family: str, platform: str, repository: str, display: str, onboarding: Mapping[str, Any]
) -> str:
    relative = f"config/products/{family}/{platform}.yaml"
    path = Path(root) / relative
    if path.exists():
        raise RefreshError(f"{relative} already exists")
    schedule = onboarding["schedule"]
    text = f"""# Product manifest for the {display} family, platform {platform}.
#
# `repository` is the upstream GitHub full_name, verbatim, as listed by automated discovery (scripts/refresh);
# it is never reconstructed from family or platform.
family: "{family}"
platform: {platform}
repository: {repository}
schedule:
  cron: "{schedule["cron"]}"
  timezone: {schedule["timezone"]}
storage_topology: {onboarding["storage_topology"]}
"""
    write_text(path, text)
    data = load_yaml(path)
    if data.get("repository") != repository or data.get("family") != family:
        raise RefreshError(f"{relative} does not read back as written")
    return relative


# -- moving a pin ---------------------------------------------------------------------------------------------


def repin(root: Path, key: str, old: str, new: str) -> list[str]:
    """Replace the pin of one pilot in the chart and in its compose service. Nothing else is rewritten."""
    family, platform = key.split("_", 1)
    changed = []
    values = _read(root, VALUES)
    block = re.search(
        rf"(?ms)^    - family: [\"']?{family}[\"']?\n      platform: {platform}\n.*?(?=^    - family:|^\S|\Z)",
        values,
    )
    if not block or block[0].count(old) != 1:
        raise RefreshError(f"{VALUES}: the pin {old[:12]} of {key} was not found exactly once")
    _write(root, VALUES, values[: block.start()] + block[0].replace(old, new) + values[block.end() :])
    changed.append(VALUES)
    compose = _read(root, COMPOSE)
    service = re.search(rf"(?ms)^  ingest-{family}-{platform}:\n.*?(?=^  [A-Za-z#]|\Z)", compose)
    if service and old in service[0]:
        updated = service[0].replace(old, new)
        head = compose[: service.start()]
        comment = re.search(r"(?:^  #[^\n]*\n)+\Z", head, re.MULTILINE)
        if comment:
            head = head[: comment.start()] + comment[0].replace(old, new)
        _write(root, COMPOSE, head + updated + compose[service.end() :])
        changed.append(COMPOSE)
    return changed


def remaining_references(
    root: Path, needle: str, folders: tuple[str, ...] = ("tests", "config", "docs")
) -> list[str]:
    """Committed files that still name *needle* (the old pin): a person decides each one."""
    found = []
    for folder in folders:
        for path in sorted((Path(root) / folder).rglob("*")):
            if (
                path.is_file()
                and path.suffix in {".py", ".yaml", ".yml", ".json", ".md"}
                and path.stat().st_size < 4_000_000
            ):
                if needle[:12] in path.read_text(encoding="utf-8", errors="replace"):
                    found.append(path.relative_to(root).as_posix())
    return found
