# Releasing the standalone demo image

This page is for the operator. It follows one image from a build, through the checks that decide whether it may be
hosted, to a record in the project's state machine that cannot be lost. Every registry host below is a placeholder
(`registry.example.internal:5000`); substitute your own. No tool in this repository stores a registry credential,
and none should appear in this file, in a command line you commit, or in a record.

The rule the whole page serves: **an image without a passing gate report for that exact image id is not hosted.**

Status of this image: it is a release candidate for peer testing, not a final release. The independent
pre-production review (REQ-G3-008) is not closed by this page, and nothing here claims that it is. Two kinds of
limitation apply and a peer should read them first: the review is open, and several extractor and documentation
improvements were cut from this release (section 9). No pilot index is partial: every pilot indexes the whole public
surface the extractor found at its pinned commit (for example pdf/java holds 1,239 of 1,239 types). The server still says
how much it holds: symbol chunks carry an `API-Coverage:` line and a miss carries a `coverage_note` only when an index
is partial (section 9, "What tells an agent"). The accepted findings are in section 8 and in
`docs/REVIEW_LEDGER.md`.

## 1. What the standalone demo image is

The demo image is the `demo` stage of `Dockerfile.serving`. It bakes in the ingested data of every pilot in the
Helm chart (`ingestion.pilots` in `infra/helm/foss-mcp/values.yaml`, currently 32), so a peer needs nothing but
Docker: no cluster, no PersistentVolumeClaim, no ingestion Job and no start-up wait.

One image, one container per pilot. A container serves exactly one pilot, chosen at start by
`-e FOSS_MCP_PILOT=<family>/<platform>` (`family_platform` also works). The image's entrypoint,
`infra/demo_entrypoint.py`, sets that pilot's identity from the matching directory under `/data/manifests` and
replaces itself with the HTTP server on port 8080. `docker run IMAGE` with no pilot prints what is baked in and
exits 2; `docker run IMAGE --list` prints one line per baked pilot.

Per-pilot isolation is deliberate and is kept. Each pilot's retrieval index, readiness probe and memory budget stay
its own, so one pilot's data can never answer another pilot's question, and a container that runs out of memory
takes down only its own pilot. The cost is one process per pilot you want to run, which is why the image is made
lean (next section) and why the gate measures memory per container.

## 2. How it is built

1. Compact the baked manifests. Every 4096-dimension chunk vector bloats a generation file by tens of megabytes,
   and the only consumer of the vector index (the `find_examples` fallback) can return only chunks whose text
   contains the `Example:` marker.

   ```powershell
   python scripts/release/compact_demo_manifests.py --dry-run
   python scripts/release/compact_demo_manifests.py
   python scripts/release/compact_demo_manifests.py --check
   ```

   The tool is offline and idempotent. Per scope it keeps only the active generation file and only the vector
   points that carry the example marker. Commit the result: the image is built from committed bytes.
   The committed tree stays under 100 MB (the lean ceiling, raised from 45 MB to 55 MB by OQ-029 and to 100 MB by the operator on 2026-11-26); the exact budgets are pinned in tests/deploy/test_compact_demo_manifests.py.

2. Build the `demo` stage from a clean tree at the commit you want to ship, with an explicit tag that is not
   `latest`, and label it with the full commit id. The label is mandatory: `gatectl release-record` reads
   `org.opencontainers.image.revision` and refuses an image that lacks it, or whose commit is not in this history.

   ```powershell
   $sha = git rev-parse HEAD
   docker build -f Dockerfile.serving --target demo --label org.opencontainers.image.revision=$sha -t foss-mcp-serving:demo-$($sha.Substring(0,7)) .
   ```

   `scripts/release/build_images.py` builds the same labelled images from a `git archive` export of `HEAD`, which
   guarantees that nothing outside the commit reaches the build. It builds the `runtime` stage of the serving image
   (not `demo`) and the ingestion image, so it does not produce the demo image on its own. Use it for those two;
   use the `docker build -f Dockerfile.serving --target demo` command above, with a clean tree, for the demo image.

### Regenerating the demo data without a cluster

The committed `infra/demo-manifests` data is regenerated locally, with no Kubernetes cluster, by one tool:

```powershell
python scripts/release/regenerate_local.py --cohort C1[,C2...]
python scripts/release/regenerate_local.py --only <pilot>
```

It needs Docker, `helm`, the embedding-gateway variables and an ingestion image built from the same tree (default
tag `foss-mcp-ingestion:regen`; build it with `scripts/release/build_images.py`). The gateway variables are read
from the environment by name and their values are never printed, logged or written. For each selected pilot it
renders the ingestion Job with `helm template`, runs the build and ingest steps in the ingestion image against a work
directory outside the repository, and copies back only the active pointer and the active generation file. It refuses
to publish a generation unless every vector index it wrote is 4096-dimensional, because 64-dimension hashing vectors
make `find_examples` permanently lexical-only. `--dry-run` prints every command and changes nothing.

**No credential reaches the step that runs upstream code (G3/TC-908, security).** `build_chunks.py` clones, builds
and RUNS the upstream README and sample code of the pinned library - untrusted content. Before this card, that step
ran in the same container as the step holding the embedding-gateway credential (and, in the Helm Job, as the step
holding `GITHUB_TOKEN`), so a malicious build script or package-install hook in that upstream code could read either
credential from its own process's environment. The build and ingest steps are now two separate `docker run`
invocations, never one: the build container's own environment never names or carries the embedding-gateway
credential at any point in its life (not scrubbed afterwards - it is never given one to begin with), and the ingest
container (which runs no upstream code at all) is the only step ever given the gateway pair. `GITHUB_TOKEN`/`GH_TOKEN`
are no longer forwarded by this tool at all: it already drops the sidecar tail (the GitHub/registry readers) before
running anything, so nothing it runs would ever read one. The two containers share the committed baseline and the
chunk file only through the same bind-mounted work directory (`/tmp` is each container's own ephemeral filesystem
and is not shared between two separate `docker run` invocations the way it is between two steps of one container).
The Helm ingestion Job (section below) has the matching three-way split. `tests/release/test_no_credential_reaches_upstream_code.py`
probes both paths directly.

Two comparators decide whether a regeneration is acceptable. `scripts/release/generation_diff.py` compares the data
two manifest trees hold (symbols, members, signature lines, documentation and example chunks per pilot).
`scripts/release/answer_diff.py` compares what the in-process tool functions would serve from the two trees, with a
seeded query set per pilot, and exits 1 on a lost answer that no `--allow-lost` entry covers. That second one is the "no pilot ever gets
worse" gate: a regeneration can keep every symbol and still stop answering a question a caller used to get a
confident answer to.

Sidecars (the product-reference and recent-releases files in `infra/demo-manifests`) are committed history. The
regeneration tool never rewrites them; they change only through a deliberate data commit.

## 3. The pre-deployment gate

`scripts/release/image_workflow_gate.py` runs the exact image that would ship, one container per pilot, under an
explicit budget (default 256 MiB of memory and 0.5 CPU per container, read-only filesystem, loopback port only, no
mounts, no command override), and proves each container through a real MCP session.

```powershell
python scripts/release/image_workflow_gate.py --image foss-mcp-serving:<tag> --report-dir gate-report
```

For each pilot it waits for `/readyz` to answer 200, runs the eleven checks of
`scripts/poc/pilot_workflow_proof.py`, then three task-oriented workflow entries (`W1` the tool registry lists
`lookup`, `search_symbols`, `get_symbol`, `list_members` and `find_examples`; `W2` `lookup` answers a natural
question and names the pilot's probe symbol; `W3` `find_examples` returns a snippet for a verified example, or is
`not_applicable` when the pilot has none). It samples `docker stats` memory before and after, and removes the
container whatever happens. A pilot fails if any applicable entry fails, if it never became ready, if it was
OOM-killed or exceeded the budget, or if its memory could not be measured. A `not_applicable` entry is never a pass.

The report goes to `--report-dir`: one `<family>_<platform>.json` per pilot and `summary.json`. `summary.json` is the
file the state machine reads. It carries the image's full `sha256:` id, the verdict (`PASS` or `FAIL`), the pilot
counts, the budget, and one object per pilot (the record tool cross-checks that list against the chart). Run the gate
against the exact image you will host: its report names that image id, and a report for any other image proves
nothing about this one. A run with `--only` is a diagnostic and never release evidence.

### Replaying the reported problems against an image

`tests/audit/probes/*.yaml` holds one probe (a tool call and what its answer must look like) for each row of
`docs/ROUND2_REVIEW.md` that a closure card measured. `scripts/audit/replay.py` runs them over the committed data,
over the image that would ship, or over a running deployment:

```powershell
python scripts/audit/replay.py
python scripts/audit/replay.py --image foss-mcp-serving:<tag> --report-dir replay-report
python scripts/audit/replay.py --base-url "https://host.example/{family}-{platform}/mcp" --report-dir replay-report
```

The first calls the real server in-process over `infra/demo-manifests` (it is also the offline regression of
`tests/audit`). The second starts one container per pilot with the gate's own budget and removes it again; no
embedding-gateway variable is passed to it. The third calls the deployment at that URL: the template needs both
placeholders and ends in `/mcp`. Each prints one `id pilot tool MATCH|MISMATCH|ERROR|MANUAL` line per probe, writes
`replay.json` and `replay.md` (to a temporary directory unless `--report-dir` names one) and a hash that is equal
for two runs with the same verdicts and the same failed checks, whatever the mode.

Exit 1 means a row whose disposition is not `OPEN` no longer answers as recorded, or a pilot could not be reached;
exit 2 means nothing was run (bad probe file, pilot, image reference or URL). An `OPEN` probe records a symptom: when
it stops matching it is listed, not failed. Probes were observed without the embedding gateway, so a deployment that
has one may answer a search probe differently; read the served excerpt in the report before judging the row. Rows
closed before probes were required have none: they are listed in `tests/audit/probes/_unprobed.yaml`, and the replay
prints their count. `--only <family>/<platform>` (repeatable) is a diagnostic and never release evidence.

## 4. Hosting

Hosting needs an internal registry host and a login that only you hold. That is owner item **OWNER-13**; it blocks
gate exit for G3 and nothing else. Until you provide the host and run the login, an image stays `LOCAL_ONLY`.

1. Log in yourself, in your own terminal. No tool in this repository reads, passes or stores a registry credential,
   and none has an option for one:

   ```powershell
   docker login registry.example.internal:5000
   ```

2. Check the commands, then push with an explicit registry:

   ```powershell
   python scripts/release/push_image.py --image foss-mcp-serving:<tag> --registry registry.example.internal:5000/foss-mcp --dry-run
   python scripts/release/push_image.py --image foss-mcp-serving:<tag> --registry registry.example.internal:5000/foss-mcp --record push-result.json
   ```

   `push_image.py` refuses an image without an explicit tag other than `latest` and a registry that is not a plain
   `HOST[:PORT][/PATH]`. It tags the image, pushes it, and reads the `digest: sha256:...` line from the push output; a
   push with no digest is not a success. `push-result.json` carries exactly `image`, `pushed_reference`, `digest`,
   `local_image_id` and `timestamp`.

### Delivery runbook: push, pull back, record

Rehearsed on 2026-10-19 against a throw-away local `registry:2` container (SUP-7); the real delivery repeats the same steps with the delivery registry the operator names. The GitLab project registry that was probed on 2026-10-19 is NOT the delivery registry and is never pushed to.

1. Preconditions: the image passed the gate 32/32 and the adversarial suite, `gatectl release-record` wrote the record, and the operator has run `docker login <registry host>` in this shell's Docker config (an agent never logs in and never reads the credential).
2. `python scripts/release/push_image.py --image NAME:TAG --registry HOST[:PORT][/PATH] --dry-run` prints the tag and push commands; run it without `--dry-run` and `--record push-result.json` to push. The result file carries the pushed reference, the local image id and the digest. With the containerd image store (Docker 29 here) the image id, the registry manifest digest and the `Docker-Content-Digest` header are the same `sha256:` value; the rehearsal confirmed it by reading the manifest from the registry.
3. Prove the registry copy, not the local one: remove every local tag of the image first (`docker rmi <pushed reference> NAME:TAG ...`), otherwise the pull reuses the local layers and a half-pushed image would still verify. Then run `python scripts/release/verify_pushed_image.py --push-result push-result.json --record <release record> --report-dir DIR`. It pulls by digest, checks the manifest digest, the image id and the `org.opencontainers.image.revision` label against the record, then runs the 32-pilot workflow gate and the adversarial suite against the digest reference. Exit 0 means verified; the report `verify_pushed_image.json` says which step failed otherwise.
4. Record: `gatectl release-record --push-result push-result.json`, then `gatectl gate-exit G3`, then the push-log row in `evidence/release/push-log.jsonl`.
5. Rehearsal result: push, pull by digest, inspect, manifest, image id and revision steps passed; the gate step FAILED 22 of 32 on purpose of the data: the rehearsed image was the old demo-91dcf9b whose baked Python generations no longer match the fixtures regenerated by TC-532, which is exactly what the gate must report. The final image is gated again after the re-ingest.

## 5. Recording

Recording is what makes the image impossible to lose. From the repository root:

```powershell
python ops/gatectl.py release-record --image foss-mcp-serving:<tag> --gate-report gate-report/summary.json --push-result push-result.json
python ops/gatectl.py state --write
git add evidence/release project/state.yaml
git commit
```

Leave `--push-result` out to record an image that is built and gate-tested but not yet hosted; run the command again
with it after the push. `release-record` asks docker about the real local image and writes nothing unless all of these
hold:

- the reference has an explicit tag other than `latest`;
- the image carries the revision label, and that commit is an ancestor of `HEAD`;
- the gate report is for this image id, its verdict is `PASS`, every pilot in the chart passed, and the pilots it lists
  are exactly the chart's pilots;
- a push result, when given, has a valid `sha256:` digest, a usable pushed reference, and a `local_image_id` equal to
  this image's id.

It then writes `evidence/release/<name>__<tag>--<8 hex>.json` (the reference with `:` as `__` and `/` as `_`, plus an
8-character hash of the full reference, so two references can never share a file) and a copy of the gate report beside
it as `...gate-report.json`. The record is validated against `schemas/release-image.schema.json`. Its status is
`PUSHED` when a registry digest is present and `LOCAL_ONLY` otherwise. Re-recording a tag with a push result upgrades
it; recording again without one never downgrades it; recording a tag for a different image id is refused, so use a new
tag. `gatectl state --write` then derives the `release_images` section of `project/state.yaml` from these files. That
section is derived, never typed by hand.

## 6. What the checks say about it

- `gatectl validate` checks every file in `evidence/release`: it matches the schema; its file name and the gate-report
  path are the ones derived from the image reference; the source commit is in this history; the copied gate report
  exists, its sha256 matches the record, and the numbers in the record still agree with the report itself; the status
  agrees with the presence of a registry digest. It also asserts that the committed `project/state.yaml` equals a fresh
  rebuild.
- `gatectl gate-exit G3` additionally requires at least one record that validates, is `PUSHED`, and carries a `PASS`
  gate report in which every pilot in the chart passed, built from a commit in this history. A `LOCAL_ONLY` image does
  not satisfy it; that is the point at which OWNER-13 matters.
- `tests/deploy/test_release_record_contract.py` pins the record's schema as a contract in CI, and checks that every
  committed record has a gate report whose sha256 matches.

## 7. How a peer pulls and runs it

Prefer the digest from the record (`registry_digest` in `project/state.yaml`) to the tag, so the peer gets exactly the
image that was gate-tested:

```powershell
docker login registry.example.internal:5000
docker pull registry.example.internal:5000/foss-mcp/foss-mcp-serving@sha256:<digest-from-the-record>
docker run --rm <image> --list
docker run -d --rm --read-only --tmpfs /tmp --memory 256m --cpus 0.5 -p 127.0.0.1:8080:8080 -e FOSS_MCP_PILOT=pdf/net <image>
```

The pilot is one of the names `--list` prints. Wait for `http://127.0.0.1:8080/readyz` to answer 200; the container
serves one pilot, so start one container per pilot you need, each on its own host port. The 256 MiB and 0.5 CPU figures
are the budget the image was gated under, not a minimum.

## 8. Known limitations

The image serves 32 pilots. The eight jmap pilots (jmap/cpp, jmap/go, jmap/java, jmap/net, jmap/nodejs, jmap/python, jmap/rust and jmap/typescript) were removed from it on 2026-10-16 because their upstream GitHub repositories no longer exist, so they can neither be extracted nor verified; no entry below applies to them.

These are findings of the independent adversarial reviews that this release accepts rather than fixes. The full
ledger is `docs/REVIEW_LEDGER.md`; each entry below repeats one accepted finding with its reason.

### Example search without the embedding gateway

`find_examples` searches the verified examples lexically first. Its vector stage needs the embedding gateway at run
time to embed the query, because the example vectors baked into the image come from the 4096-dimension gateway model.
Without `FOSS_MCP_EMBEDDING_GATEWAY_ENDPOINT` and `FOSS_MCP_EMBEDDING_GATEWAY_API_KEY` the container searches
examples lexically only, and the mode is `lexical-only`. With both set, and a configured dimension that matches the
stored vectors, the mode is `lexical+vector(gateway)`. The mode means configured, not reachable: nothing checks that
the gateway answers.

You can see the mode in three places, and all three come from the same helper, so they cannot disagree:

- the `example_search` field (with `example_search_reason`) of `report_index_freshness`;
- one startup log record with the message `example search mode`, which carries `example_search`,
  `example_search_reason`, `family` and `platform`;
- the `X-Example-Search` response header on `/readyz`, on both the 200 and the 503 answer, read from the generation
  that is active when the request arrives.

There is no offline fallback, and this is measured, not assumed. The obvious candidate was the hashing embedding
provider, which needs no network. On the 14 verified example chunks of the six pilots that have them, at 64, 256 and
1024 dimensions, the examples' own titles scored 0.159 to 0.599, while unrelated queries such as "bake a chocolate
cake" and "send a fax via modem" scored up to 0.507 at 64 dimensions and up to 0.267 at 1024. No similarity floor
separates the two. Every true query already has full lexical coverage, so the lexical path answers it before a
vector stage would run. A hashed bag of words sees only the tokens the lexical path already sees, so the only extra
queries it could answer are the partial-overlap ones that the lexical coverage floor rejects on purpose, and that
would bring back confident answers to nonsense. So a container without the gateway answers examples lexically, and
says so.

### Independent extraction-fidelity oracle (REQ-G3-009), updated 2026-10-27

Round-3's review (`docs/ROUND3_REVIEW.md`, row RD3-150) found that every prior fidelity test was self-consistency
only: the shipped data is a pure function of the committed fixtures, so nothing independently verified against the
real upstream source. TC-566 answered this with `scripts/release/source_differential.py`, an oracle that reads each
pilot's real source with the *language's own* tooling (never this project's own tree-sitter engine) and diffs it
against the baked `api_surface.json`. TC-566's own closeout claimed the oracle covers the fleet, but it shipped a
real enumerator for Python only — every other platform fell back to `_unimplemented_enumerator`, and nothing in this
repository ever disclosed that gap until now. TC-589 through TC-594 and TC-596 each wired one more real, independent
enumerator; **as of this entry, every platform this chart's 32 pilots actually use — python, go, rust, typescript,
java, net/dotnet and cpp — has a real one** (Python's own `ast`, Go's `go/parser`+`go/ast`, Rust's `syn` crate,
TypeScript's own Compiler API, the JDK's Compiler Tree API, Roslyn's parser, and Clang's own AST, respectively; see
the module docstring of `source_differential.py` for exactly which tool and why). `javascript`/`nodejs` are the only
two platforms still mapped to the stub, and the chart names no pilot for either, so that is not a real gap.

With full coverage landed, this card (TC-595) ran the oracle for real against **all 32 pilots in one pass** —
`python scripts/release/source_differential.py --fixtures tests/fixtures`, no `--only` filter, 32 real upstream
clones at their pinned commits, the real per-language toolchain against each. The result, measured, not assumed:
**29 of 32 pilots disagree with the baked fixture in at least one category** (72,648 real members compared
fleet-wide; 24,565 missing, 59,890 extra, 2,002 signature, 18 static, 2 default, 1,375 enum_value disagreements
summed across those 29). Only 3 pilots reported zero disagreements, and of those, only one — `cells/go` (79 real
members checked, 0 disagreements) — is a genuine clean result. The other two are hollow passes, not fidelity
confirmations, surfaced by this same run: `cells/typescript` compared **zero** real members, because its upstream
repository's declared package entry point (`package.json`'s `"main": "index.ts"`) is a demo script that imports and
calls the library rather than a barrel that re-exports it, and this oracle's TypeScript enumerator (by design)
scopes to symbols reachable from the declared entry point; `tex/python` compared only 7 of its real top-level
classes, because `src/aspose_tex/presentation/__init__.py` (6 more classes, including `TeXOptions` and
`OutputDevice`) has a real syntax error at the pinned commit — the same pre-existing upstream corruption TC-555
already found and the production extractor already works around with a bounded textual repair — and this oracle's
Python enumerator has no such repair, so `ast.parse` fails for the whole file and it is skipped outright, silently.
These two findings, and the full per-pilot, per-category breakdown, are in this card's own commit message
(`docs(release): run the independent oracle fleet-wide and close the Python-only disclosure gap (G3/TC-595)`) and
are registered for follow-up as open questions, not fixed by this card. This closes the Round-3 disclosure gap: what
the oracle covers, and the real result of covering it, is now stated here rather than left unstated.

### Standalone image

- **L-022** A request whose `MCP-Protocol-Version` header is `2026-07-28` is rejected. The server accepts only the
  protocol revisions a client reaches through the `initialize` handshake, and 2026-07-28 is the stateless revision,
  which has no handshake. A client that starts with `initialize`, as the MCP SDK clients do, is not affected.
- **L-054** `find_examples` does not return every example whose text merely uses a word of the query. It judges a
  query on its distinctive words (the product-family word, the platform word and generic words such as `example` do
  not count, and a query with none gets an honest miss), and its word match needs at least 60% of them, weighted by
  rarity, in the example. For up to four distinctive words that is not enough: one of them, or a synonym (`export`
  for `save`), must be in the example's title or begin a longer title word, or a generically titled README example's
  opening sentence must name them, or the example's code must hold an identifier-like query word, an indexed type
  name typed in its own letter case, or, for a single distinctive word, a word few of the product's examples use
  (under further limits). So `save` no longer returns every example whose code calls Save. When all of that finds
  nothing (the standalone image has no semantic search), one word of four characters or more can still be answered,
  by at most three examples whose code holds that compound identifier, or calls or reaches through a member of that
  name (or its get/set accessor) that an indexed type declares; plain `save`, `open`, `create`, `load`, `add`,
  `page`, `text`, `document` and a few runtime member names such as `replace` never are. Such a match says
  `confidence: loose`, `match_basis: identifier_in_example_code_last_resort` and `coverage: 0.0`. When even that
  finds nothing (TC-905), a ONE-WORD query whose single distinctive term is not one of those generic words gets a
  further, still looser last-resort answer: at most three examples whose code holds that word anywhere - including
  inside a string literal or a comment, not only as a real identifier - over a part of the scope's own examples
  (so a word every example's code already holds never qualifies), or a generically titled README example whose
  opening sentence names it; no four-character minimum applies here. That match says `confidence: loose`,
  `match_basis: word_in_example_code_last_resort` and `coverage: 0.0`. "bake a cake" and "hello world" (two or
  more distinctive words) still get an honest miss, and so does the product-family word alone (`cell` on the
  cells pilots). Every example states in `match_basis` what its coverage number means. Ask with a few specific
  words to get a specific example.
- **L-071** Fixed in this release (TC-507, TC-518, TC-542; review finding AGT-02, D-12): get_product_reference now
  fills formats and limitations from the pilot's own indexed README sections (Key Capabilities, Scope and Limitations)
  instead of answering a fixed NotAvailable, so a peer sees the real supported-format and limitation list for every
  pilot that documents one.
- **L-072** The four C++ pilots (pdf/cpp, cells/cpp, slides/cpp and email/cpp) have no package-registry
  check, because C++ has no package-manager coordinate to check. Their install answer says there is no
  package-manager install command and points to where the distribution notes are. A committed test requires the
  registry file to be absent for exactly these four pilots, so the gap cannot hide another one.
- **L-080** Fixed in this release (TC-506; review finding GRR-04, GRR-01): /readyz now requires real floors before
  answering ready (at least 3 indexed symbols, 1 documentation chunk, and a generation whose scope, family and
  platform match this deployment), so a near-empty or wrong-scope generation is reported not ready instead of
  masquerading as healthy.
- **L-089** The server describes each library at one pinned commit, but the install command installs the registry's
  current release, which can be older or newer. pdf/go's index is 66 commits past v0.9.0 and slides/python is 50
  commits past PyPI 26.8.0, so a peer may find a type in `search_symbols` that the installed package lacks. Every
  install answer carries a notice naming the indexed commit, and Go answers give `go get <module>@<commit>`. The server
  does not compute the difference, because that needs network access at ingestion and a new data file per pilot; it is
  planned after the pilot.
- **L-090** Class-expression mixins (an object of functions applied to a class with `Object.assign`) are not flattened by
  the extractor. The only pilots that were built this way were removed from the image, so no pilot of the image is
  affected, and the extractor limitation stays accepted with that risk.
- **L-091** Go and Rust symbol names are package-relative (`Cells`, `session::Session`) and are not import paths. The
  tool descriptions say so, and for Go the install answer gives the module path, which is the import root. A peer still
  has to read the README for sub-package or crate paths.
- **L-095** Ingestion refuses to publish only when the document count drops by more than half. There is no automatic
  gate on signature quality, such as the share of empty types or zero-parameter methods. Signature fidelity in this
  release is pinned by per-language extractor tests, per-pilot fixture tests, and a re-run of the review harnesses on the
  final image. A signature defect in a pilot those tests do not sample could still ship.
- **L-097** Fixed in this release (TC-525, TC-535; review finding RST-08): Go typed constants declared in const (...)
  groups are now folded into their owning type's Members list and indexed by source rather than by centrality, so the
  named constant values the README examples use are retrievable through get_symbol and list_members.
- **L-098** Over stdio, when the client closes stdin while requests are still running, the MCP SDK cancels those
  requests and their replies are lost. A client that waits for its replies before closing is not affected. The
  standalone image serves HTTP, where this does not apply.
- **L-099** Every tool result carries its JSON both as text and as `structuredContent`, which the MCP specification
  recommends for client compatibility. `get_symbol` also carries `raw_text`, the full indexed chunk, beside the parsed
  fields, so its answers are large (about 55 KB for pdf/net `Document`). Clients that read `structuredContent` can
  ignore the text.
- **L-100** Fixed in this release (TC-509; review finding PS-03): /metrics now exposes a full Prometheus exposition
  with family, platform, tool and outcome labels and histograms, not just the two queued and dropped usage-event
  counters, and rejections and readiness failures are logged with a reason.
- **L-102** Fixed in this release (TC-518, TC-542; review finding AGT-02, D-12): pdf/cpp's install section now carries
  real build-from-source steps drawn from its README instead of answering NotAvailable, because C++ coordinates still
  have no package-manager registry to check against in this release.
- **L-105** Each pilot's index holds exactly one version, the pinned commit. `lookup` ignores version words in a
  question (such as "in version 0.1.0") and answers for the indexed version. Use `list_recent_changes` for release
  history and `get_product_reference` install for the indexed commit.
- **L-106** There is no reverse discovery, such as "which method returns a Page". `search_symbols` matches names, not
  return types. It is planned as a later capability.
- **L-107** Fixed in this release (TC-515, TC-517, TC-562, TC-563; review finding RST-09): search_docs now classifies
  documentation by the chunk's own section title rather than keyword hints, so troubleshooting and FAQ content that
  exists in a pilot's README is served as such instead of collapsing into a single generic stub or an unrelated
  category.
- **L-108** Registry verification proves that a package name exists on its registry, not that it is published from the
  configured repository. PyPI `aspose-3d-foss` points to a different repository URL, and cells/typescript's generic
  `excel-cells` does not exist today, so its install answer already says not found, but it would be served as installable
  if someone registered the name. Checking the registry's repository URL is planned after the pilot.
- **L-109** Some upstream packages are themselves defective: the 3d/net package does not work, 3d/python OBJ export is
  buggy and cells/typescript ships a demo-only entry point. These are upstream
  defects. The MCP reports the packages as they are, and `list_recent_changes` labels templated notes.
- **L-110** One item (B08) of the second independent audit was never specified, and no text for it exists anywhere. The
  third and fourth review rounds re-verified every earlier finding and found nothing unmapped. It is retired as
  unidentifiable, and the owner closes it as OWNER-11.
- **L-111** Integration replays worker commits onto main with new hashes, so an ancestry check of the worker commit
  cannot prove integration. A card's integration is proven by its `(G3/TC-NNN)` commit subject on main and its
  acceptance receipt.
- **L-119** `/readyz` reports ready when the pilot's lexical documents are servable. It does not check the
  product-reference or release side files, which are read once at start. If they are missing, those sections answer
  NotAvailable or an empty list.
- **L-120** In the Kubernetes deployment a new generation can be published while a client session is open. The
  standalone image bakes one generation and never re-ingests, so this cannot happen there.
- **L-121** Task-to-API coverage (about 59% of sampled tasks resolved to the right API) was measured in review round 4,
  before the G3 fixes, and was not re-measured on the final image.
- **L-122** cells/rust and cells/typescript answer compatibility NotAvailable, because their manifests state
  no rust-version or engines. The server does not infer one.
- **L-123** The image healthcheck probes every 30 s, so `docker ps` can show "starting" for up to about 30 s after the
  server is ready. The server answers as soon as it starts. A shorter start interval needs Docker Engine 25 or later.
- **L-124** For Rust types, `Bases:` lists implemented traits, including derived ones (`Debug`, `Clone`). Rust has no
  class inheritance, and these are real trait implementations.
- **L-125** `Kind:` lines show the parser's node names (`class_declaration`, `type_spec`, `struct_item`) instead of one
  vocabulary. pdf/cpp's `foundation::` namespace and page/python's `aspose.page.mcp` package are indexed because the
  source declares them public.
- **L-126** For Java and C++, a no-argument `getX()` or `isX()` method is also listed as a property `x`. The method
  itself stays listed. This is a convenience view, not a separate member.
- **L-127** `list_members` returns one flat list of member names without a kind per member. `lookup` answers in one of
  four shapes with no shape field, and clients tell them apart by their fields.
- **L-128** Fixed in this release (TC-515, TC-533; review finding AGT-08, RST-12): Identical-text chunks are now
  deduplicated before serving, and pdf/typescript's FAQ chunks, re-extracted at its single re-pinned commit by TC-533,
  no longer split a question from its answer into separate same-titled chunks, so a search result no longer shows the
  same title more than once for that case.
- **L-129** A repeated `initialize` on an open HTTP session is accepted and replaces that session's client information
  (MCP SDK behaviour). It does not affect other sessions.
- **L-133** The only pilot whose README example verifier added a library directory to the include path so that a quoted
  `#include` line compiles was removed from the image, so no pilot of the image is affected.
- **L-137** The stdio and HTTP transports frame a malformed request line slightly differently, consistent with each
  transport's own protocol; neither transport crashes, leaks data, or serves wrong content as a result. (Review
  finding PS-09.)
- **L-138** This release indexes verified examples only from each pilot's README fences; ingesting additional sources
  such as repo sample programs, CHANGELOG.md or llms.md is deferred to a future release. (Review finding AGT-06.)
- **L-139** Upstream agent_guidance that contradicts the indexed API is already served with an untrusted marker, which
  the pre-production review confirmed is the correct behavior; selectively dropping such sections is not implemented
  in this release. (Review finding AGT-10.)
- **L-140** find_examples reaches a minority of a pilot's indexed types because verified examples are sourced only
  from README fences in this release; this is a known coverage ceiling, not a retrieval defect, and is linked to the
  same README-only sourcing decision recorded elsewhere in this section. (Review finding D-07.)
- **L-142** The pdf family's confidently-wrong retrieval rate (a non-empty answer, not labelled partial, that holds
  none of the intended API in its first ten items) measures higher than every other family's. pdf's platform
  libraries name the same real-world task under structurally different, unrelated API vocabulary across platforms
  (merging two PDFs, for example, reaches `PdfFileEditor.Concatenate` on one platform and `Document.Merge` or
  `Merger` on another), so the miss is spread across many query/API pairs rather than concentrated in one fixable
  bug. This is a retrieval-coverage ceiling of the fixed corpus, not a defect, and no fix date is set. (G3/TC-579.)
- **L-143** Through the public Cloudflare quick tunnel that fronts the operator-local demo hosting stack, an
  occasional call stalls for about 7, 15 or 21 seconds (and, rarely, longer) while identical neighbouring calls answer in
  tens of milliseconds, whatever the tool or pilot; a validation error that needs no index lookup can stall too. The
  round-2 audits recorded this as seven performance findings. It was measured on 2026-11-05 (RT4): 48 concurrent
  sessions through the tunnel clustered at 7.0 to 8.8 seconds per call, the identical load through the nginx gateway
  alone stayed at about 0.9 seconds, serial traffic never stalled on any hop, and the tunnel container logged its own
  reconnects, so the cause is the anonymous quick tunnel's concurrency ceiling and not this server or its gateway.
  Re-measured in-process for this release, 160 sequential calls across eight pilot and tool pairs (including a
  validation error) never exceeded 86 ms. No latency fix was made, because none can be measured here: a durable fix
  needs a Cloudflare named tunnel or a dedicated host, which only an owner can provision (OWNER-17), and the public
  URL proof is to be repeated on the internal cluster ingress instead. A peer who runs the container directly, or
  behind their own ingress, does not go through this hop. (G3/TC-860.)
- **L-144** pdf/python has no `aspose_pdf.Permissions`. The indexed commit c391ee72 holds no such class (the word
  appears once, in a docstring), so this is not an extraction defect: the only published release, the 0.1.0 wheel,
  adds `aspose_pdf.permissions.Permissions`, an `int` subclass of named permission flags. `get_symbol` on that name
  answers a plain miss; the statement that a miss does not mean absent is registry entry PDF-PYTHON-001, served by
  `get_product_reference(limitations)`, by `report_index_freshness` and on the `PdfFileSecurity` symbol, beside the
  earlier project note in the same limitations answer. Accepted until pdf/python is re-pinned to a commit that holds
  the class. (Round-2 finding RD2-210; G3/TC-884.)
- **L-145** pdf/go's `ai` package (`github.com/aspose-pdf-foss/aspose-pdf-foss-for-go/ai`: summary, OCR, chat and
  image-description copilots, `OpenAIClient`, `LLMOCREngine`) is found by name but has no verified example. It runs no
  model itself: its one bundled AI client, `ai.OpenAIClient`, calls an OpenAI-compatible HTTP endpoint (by default
  api.openai.com; a local server such as Ollama also works), so with that client summaries, chat, image descriptions
  and the bundled OCR engine need such a service, and `NewOcrCopilot` also accepts your own `ai.OCREngine`.
  `find_examples` answers that no verified example matches; `get_product_reference(limitations)` carries this
  project's own statement of the above (the `known_hazards` entry of `config/products/pdf/go.yaml`) beside the
  README's AI privacy bullet. (Round-2 finding RD2-191, read at commit cdf43df1; G3/TC-884, G3/TC-895.)
- **L-146** cells/typescript: the README statement 'Add hyperlinks and defined names' (and its diagram's 'Hyperlinks
  and defined names') is not backed by an API. At commit fc186507 the only code for defined names is an always-empty
  `definedNames` element in the workbook writer. `search_docs` serves the upstream statement with no caveat;
  `get_product_reference(limitations)` says there is no defined-name or named-range API, so check there before
  planning on one. (Round-2 finding RD2-116; G3/TC-884.)
- **L-147** pdf/cpp: a `search_docs` search with content_type='troubleshooting' does not reach known defects. The
  category holds one chunk, the README section 'Scope and Limitations', so 'crash', 'error' or 'AES-256' miss there
  although registry entry PDF-CPP-001 records that AES-256 output cannot be decrypted. That entry is served on
  `Aspose::Pdf::Document`, `Aspose::Pdf::CryptoAlgorithm` and `Aspose::Pdf::Text::TextAbsorber` by `get_symbol` and
  by `report_index_freshness`; ask there for defects. (Round-2 finding RD2-182; G3/TC-884.)
- **L-148** pdf/typescript has no `getting_started` and no `troubleshooting` documentation chunks, so `search_docs`
  answers no install, quick-start or limitations text under those categories, although the README at the indexed commit
  155bfc7a has 'Installation', 'Quick Start' and 'Scope and Limitations' sections. The documentation `search_docs`
  serves comes from the product page, which has none of them. Use `get_product_reference(install)` and
  `get_product_reference(limitations)`, which quote the README. (Round-2 finding RD2-224; G3/TC-884.)
- **L-149** pdf/typescript documentation chunks are not text of the indexed repository: they come from the aspose.org
  product page (`content/products.aspose.org/en/pdf/typescript`, Aspose/aspose.org commit 6e6b6ac0), yet each carries
  the library's `Source-Commit` 155bfc7a. The install FAQ there says 'See the install section above for the current
  install command', and `search_docs` serves no such section. Read the Source-Commit line as the library the page
  describes, not as where the text comes from, and take install steps from `get_product_reference(install)`.
  (Found while closing RD2-224; G3/TC-884.)
- **L-150** words/net: 19 of the 20 `developer_guide` chunks carry the one title 'Key Capabilities and API Reference',
  because that long section is indexed in parts that all keep its title. A `search_docs` hit's title therefore does not
  say which part it is: read the chunk text, or use `search_symbols` and `get_symbol` for a type. (Round-2 finding
  RD2-271; G3/TC-884.)
- **L-151** Three indexes lag their package registry and are disclosed instead of re-pinned: cells/python describes
  26.7.0 while PyPI serves 26.10.0 (entries CELLS-PY-009 and, on `SaveFormat`, CELLS-PY-002), pdf/java describes
  26.9.0 while Maven Central lists 26.11.0 (PDF-JAVA-009), and pdf/net describes 26.9.0 while NuGet serves 26.11.0
  (PDF-NET-005, in the limitations and freshness answers and on `get_symbol` and `list_members` of `Page` and 31 other
  types that gained public members). `Document`, `Table`, `TextFragment` and `TextState` gained members too, for
  example `Document.EncryptMetadata`, `Table.CornerRadii`, `TextFragment.BlockBorder` and `TextState.LineBoxAscentEm`,
  but their own symbol answers carry no note, because it would then follow examples that use no missing member. The
  newer packages hold types and members no answer here describes. The reason is recorded in `docs/DECISION_LOG.md`.
  (Round-2 findings RD2-091 and RD2-206; G3/TC-884.)
- **L-152** slides/cpp `search_symbols` can label a hit for a feature word `exact` although the hit does not provide the
  feature: 'transition' answers `EffectFormat`, admitted only through the synonym 'effect', and 'hyperlink' answers the
  interface `IHyperlinkContainer`. Every narrower rule measured on the 729-case retrieval corpus also flips correct
  exact answers (widest: 96 flips, 29 of them intended answers; synonym-only: 92 and 29; partly explained: 69 and 13),
  so no ranking change was made. Read `exact` here as a name or synonym match and check the limitations section.
  (Round-2 finding RD2-230; measured in G3/TC-856, recorded in G3/TC-884.)
- **L-153** pdf/typescript `search_symbols` for 'Signature' ranks types that only declare a member named `signature`
  (`revocation.Crl`, `revocation.OcspResponse`) above types such as `signature.SignatureField`. The narrowest rule that
  fixes it (own-name hits above member-only hits for one-word queries) moved declaring types out of rank 1 for member
  searches (28845 to 27405 of 30417 bare member-name queries) and out of the top 10 entirely in 179 queries on 24
  pilots, so no ranking change was made. Search the qualified name, or read past the first hits. (Round-2 finding
  RD2-222; measured in G3/TC-879, recorded in G3/TC-884.)
- **L-154** cells/go `get_product_reference(agent_guidance)` served the upstream AGENTS.md as written with no
  correction, although at the indexed commit fa4e890e it named nine files, a `SaveFormat`, `ws.DataValidations.Add`
  and a `ws.Cells[...]` map that did not exist. The correction was registry entry CELLS-GO-002, served by
  `get_product_reference(limitations)` and `report_index_freshness`. **Re-verified after the G3/TC-910 re-index**
  (commit d4e55cab7700ad129fb9f5fb930a01a2a9550914, v26.12.0, 2026-12-22): the re-fetched upstream AGENTS.md's file
  list and the API shapes it documents are both correct now, so CELLS-GO-002 is `status: fixed_upstream` and no
  longer carries a live correction notice; this is disclosure, not silent removal - the entry stays in the registry
  with its text rewritten to say so. (Round-2 finding RD2-062; G3/TC-884, G3/TC-910.)
- **L-155** 3d/net `get_product_reference(agent_guidance)` serves the upstream AGENTS.md as written at the indexed
  commit 52b0f00e, uncorrected: the section 'ArrayList<T> Interface Fix (Added 2026-06-12)' appears twice word for
  word, one table row joins two rows with `||`, FbxWriter is called both complete and a stub that throws, and 3MF
  is listed under a stub heading although the README says core 3MF geometry import/export works. A server note on
  that same answer names each of these and quotes the text; it does not say which side is right. For what saving
  FBX does in 26.1.0 see registry entry 3D-NET-003 on `get_symbol(Aspose.ThreeD.Scene)`. (Round-2 findings RD2-015
  and RD2-021; G3/TC-894.)
- **L-156** barcode/python `search_symbols` and `get_symbol` answer a plain miss for `EciHelper` and `Gs1Helper`
  (private classes under `aspose_barcode_foss._internal`, so they are not indexed) and name no registry id and no
  limitation. The README limitations that say ECI and GS1 parsing and validation are not implemented, and that name
  both classes, are served by `get_product_reference(limitations)`, `lookup` and `search_docs`; ask one of those
  after such a miss. (Round-2 finding RD2-047; G3/TC-891.)
- **L-157** `find_examples`'s `known_defects` field can list the same real defects in a different order between
  server processes, for an example whose code names more than one real symbol that carries a known defect.
  `_example_known_defects` (`src/foss_mcp/mcp/tools/find_examples.py`) builds its candidate list by iterating
  `symbol_words(code)`, a `frozenset[str]`; CPython randomizes a `str`'s hash per process by default (no
  `PYTHONHASHSEED` pin), so a `frozenset`'s iteration order is not guaranteed stable across processes. The SET
  of disclosed defect lines for a given example is unaffected (deduplicated and always complete); only their
  ORDER within the `known_defects` tuple can differ from one server process to the next. Found by TC-890
  (G3/TC-885 records it as a numbered limitation, not yet fixed in production source).
- **tex/python's old one-verified-example exception is retired** (G3/TC-885). It previously served one verified
  example because the then-pinned upstream library (commit 181015d2, the then upstream head) did not import
  (`src/aspose_tex/_input/catcode.py` had an IndentationError at line 66). TC-853 (RD2-259) re-pinned tex/python
  to the upstream release 26.11.1 (commit 07db3203), where every source file parses and the library imports
  cleanly; tex/python now serves 12 verified examples. `tests/deploy/test_verified_examples_coverage.py` no
  longer holds any pilot to a global exception: `tests/fixtures/example_floors.json` pins every pilot's own
  measured floor instead, and tex/python's floor (12) is held far above both its retired exception's old value
  (1) and the plan minimum (3).
- **L-158** `search_symbols` misses a bare enum-constant or static-member name when nothing else in the query
  matches anything else (TC-898, G3/REQ-G3-001). Enum constants are rendered only under a chunk's own `Members:`
  block, which no ranking tier reads directly; TC-898 added code to append the declaring enum(s) to an answer
  that ALREADY exists from another tier, but deliberately never in place of a `Miss`. TC-898's own measurement
  (336 real constant names across the 32 pilots) found that letting a `Miss` become a symbol list would have
  replaced 21 of `lookup`'s documentation answers, and inserting the matches higher would have moved existing
  items down in 34 other answers - so the fix was scoped not to do either, and this residual gap was recorded in
  the module's own docstring but never disclosed here until now. The residual gap: a bare query that IS exactly
  such a constant's own name, and nothing else about it (no partial FQN/type-name overlap, no Methods:/Properties:
  declaration) answers, stays a `Miss`; one that answers via many member matches can be pushed to a later page
  instead of the first. Confirmed directly (G3 Step 3, `fleet_live_smoke.py` against image `demo-7fd197b`,
  2026-12-28): `search_symbols(query="NOT_DEFINED")` (slides/cpp, slides/java, slides/python's own
  `NullableBool.NOT_DEFINED`), `search_symbols(query="CHANGE")` (pdf/java) and `search_symbols(query="TEXT")`
  (pdf/python) each return a `Miss` even though the named constant is genuinely present, verbatim, in that
  pilot's served `Members:` text - confirmed by reading the real committed generation manifest directly.
  `get_symbol`/`lookup` on the declaring type's own name still find it; only a bare, isolated constant-name query
  is affected. Not fixed here: a fix to the ranking tiers is search-ranking work, out of scope before launch per
  this plan's decision #4. Tracked as OQ-039.
- **L-159** `pdf/typescript`'s committed fixture (`tests/fixtures/pdf_typescript/api_surface.json`) records that
  the real tree-sitter extractor cannot parse 1 of this pilot's 383 pinned upstream source files
  (`src/uafont.ts: syntax error`); `type_count` is 536, so the pilot is far from empty, but any type declared only
  in that one file is absent from the index. Already present in the committed fixture before this entry (not a new
  finding); surfaced in the open by `fleet_live_smoke.py` (G3 Step 3, 2026-12-28), whose own enum fact (F3) could
  not be constructed for this pilot because the fixture cannot prove whether an enum exists in the unparsed file.
  Not re-indexed here: a re-parse/re-index is out of scope before launch per this plan's decision #4. Tracked as
  OQ-040.
- **Two conformance baselines cannot safely take `strict: true` yet** (G3/TC-777, Q17's own closure action,
  investigated and declined - see `docs/DECISION_LOG.md`'s 2026-11-05 "Q-program status recorded" entry).
  `tests/fixtures/conformance/baseline_symbol_self_retrieval.json` (B4) already carries `strict: true`, set by
  TC-695, because `tests/conformance/test_symbol_self_retrieval.py` checks it through exactly one unified
  measure-then-compare call site, so `assert_no_new_failures` can see every `known_failures` entry that stopped
  reproducing and flag it as stale. `baseline_sentence_wrapped_retrieval.json` (B5,
  `tests/conformance/test_sentence_wrapped_retrieval.py`) and `baseline_precision_and_size_budget.json` (B6,
  `tests/conformance/test_precision_and_size_budget.py`) each have MULTIPLE independent test functions calling
  `assert_no_new_failures` against the SAME shared baseline, each with its own smaller, partial subset of
  observed failures (one sampled sweep, one exhaustive sweep gated behind `FOSS_MCP_CONFORMANCE_EXHAUSTIVE`, one
  precision-side check, and so on). Flipping `strict: true` on either file today would make every sub-case test
  that does not itself observe the FULL known-failure set wrongly report entries it was never in a position to
  observe as "stale", failing cards that never touched the mechanism in question. Fixing this for real means
  funnelling every sub-case's observations into one combined check per baseline (the same structural shape B4
  already has) - a real code change to the test files themselves, with no functional gain today, since both
  files are already fully green under their current, correct, non-strict checks and nothing is being masked by
  leaving them non-strict. This card deliberately does not attempt that refactor; B5 and B6 stay `strict: false`
  until a future card funnels their sub-case tests the way B4's own test already does.
- **`report_index_freshness`'s drift fields structurally cannot resolve beyond `unknown` for several
  `self_extracted` pilots** (G3/TC-780, I14's own closure action, investigated directly, not carded - see
  `docs/DECISION_LOG.md`'s 2026-11-07 "CELLS-CPP-006" entry and this card's own live re-verification).
  `report_index_freshness.py`'s own tri-state verdict can only reach a confident `freshness_state` other than
  `unknown` through one of `current_source_commit`, `releases`, or `registry_served_version` - none of which a
  `self_extracted` pilot with no live upstream repository/registry this project tracks can supply by itself; the
  one already-computed, real signal that DOES exist for these pilots (`pinned_matches_symbols`) is not wired into
  the verdict today. This is not one universal code defect: live-checking the real baked
  `infra/demo-manifests/recent_releases_*.json` sidecars directly, `3d/net`'s is a literal empty list (zero
  releases, hence zero drift-ancestry records to compare against) while every one of seven other pilots checked
  the same way (`cells/net`, `pdf/net`, `slides/java`, `cells/cpp`, `pdf/go`, `cells/python`, plus others this
  card's own ledger rows touch) carries real release-and-drift data - `3d/net`'s own upstream repository has
  simply never had a GitHub Release fetched for it, a per-pilot baked-data gap, not a shared bug. Together these
  two real, structural causes are why `docs/ROUND2_REVIEW.md` rows RD2-017 (`3D-NET-007`), RD2-057
  (`CELLS-CPP-006`), RD2-064 (`CELLS-GO-004`), RD2-081 (`CELLS-NET-006`), RD2-091 (`CELLS-PY-009`), RD2-170
  (`PAGE-PYTHON-004`), RD2-206 (`PDF-NET-005`), and RD2-238 (`SLIDES-JAVA-004`) stay `OPEN` rather than `FIXED` or
  `DISCLOSED` after this card's own individual, live re-verification of each: the gap each one names is real and
  still live today, not stale prose. A future card should either add a new, explicitly-graded `freshness_basis`
  (e.g. `self_extracted_verified`, driven by `pinned_matches_symbols`) that never masquerades as a live registry
  comparison that was never actually made, or extend the release-fetching pipeline to also record tags (not only
  GitHub Releases) for repositories like `3d/net`'s that never publish the latter - neither is attempted here.
  *Update (G3/TC-861, 2026-11-24, re-measured live in-process over the regenerated `infra/demo-manifests`):* the
  drift fields now resolve for most of the pilots named above (TC-560 ancestry, TC-816 registry-served version, plus
  the regenerated sidecars): `cells/cpp`, `cells/go`, `cells/net`, `page/python` and `slides/java` answer a concrete
  `drift`, `published_version` and `drift_message`, so RD2-057, RD2-064, RD2-081, RD2-170 and RD2-238 are `FIXED`
  in `docs/ROUND2_REVIEW.md`. RD2-017 (`3d/net`), RD2-091 (`cells/python`) and RD2-206 (`pdf/net`) stay `OPEN`:
  `3d/net` answers `in_sync` by version string while its 26.1.0 package exports 196 types against the 297 indexed,
  and `cells/python` and `pdf/net` are indexed at an older version than the registry serves, which the freshness
  report and the install notice state in aggregate but no registry entry or limitation id yet covers.
- **Round-2 ledger closure, part 2 (workstreams E and F; G3/TC-862, 2026-11-24).** Nineteen rows re-measured live
  in-process over the regenerated `infra/demo-manifests` (through `serve_stdio.build_stdio_server` and an MCP client),
  with ground truth read from the upstream repositories at the pinned commits. `FIXED`: RD2-066 and RD2-188 (TC-820
  names constants and variables apart from types; `pdf/go` serves 259 types and 98 functions, which is exactly
  234 + 25 types and 92 + 6 functions in the root and `ai` packages by `go doc -all` and `go/ast`), RD2-135 and RD2-254
  (TC-686 alias pointer chunks and dedup: `slides/python` now says 516 types, not 1022), RD2-164 (TC-819), RD2-220
  (TC-821) and RD2-259 (`tex/python` re-pinned to 26.11.1 by TC-853, where all 60 modules of the pinned tree parse, with
  the first-heading preamble loss fixed by TC-870). `DISCLOSED`: RD2-034 (registry entry 3D-PYTHON-009) and RD2-269
  (registry entry WORDS-NET-005). `DEFINITIONAL`: RD2-178 (the `known_hazards` entry of `config/products/pdf/cpp.yaml`
  says what 244 and 263 each count), and RD2-070 and RD2-098, by this definition: the identity model
  (`symbol_identity.py`, TC-612/TC-686) treats two entries as one symbol only when one declaration is reached by several
  paths (a re-export, an `Exported-As`/`Defined-In` pair). A function or method that merely delegates to another
  (`Load`/`LoadWorkbook`, `put_date_time`/`put_datetime`) is a separate public declaration upstream, so it is served as
  its own symbol and no canonical name is marked. `ACCEPTED(P3)`: RD2-123 (C++ data-member default initializers are not
  shown) and RD2-130 (a C# record's synthesized `IEquatable<T>` is not in `bases`); both omit information, neither states
  anything wrong, and both need an extractor change. `OPEN` at that closure, each with its exact probe in
  `tests/audit/probes/ws_ef.yaml`: RD2-047 (`barcode/python`: a symbol miss for `EciHelper` or `Gs1Helper` does not
  point to the README limitation that names them; its doubled function count was fixed by TC-883) and RD2-210
  (`pdf/python` still lacks `Permissions`; a `known_hazards` paragraph says so, but no registry entry or limitation id
  covers it). RD2-043, RD2-191 and RD2-208 were open at that closure too; the G3/TC-895 part below records them.
- **Round-2 ledger closure, part 3 (workstream G, reference-content truth; G3/TC-863, 2026-11-25).** Eighteen rows
  re-measured live in-process over `infra/demo-manifests` (through `serve_stdio.build_stdio_server` and an MCP client),
  with ground truth read statically from the upstream repositories at the pinned commits (nothing upstream was built or
  run). `FIXED`: RD2-005 (TC-812 ends the `3d/java` agent guidance with a correction note naming the indexed `License`
  and `Metered`), RD2-053 (TC-786 and TC-798: `cells/cpp` answers formats and limitations from the README), RD2-069
  (the TC-796 `known_hazards` paragraph of `config/products/cells/go.yaml` now names the missing `cells/go` features in
  limitations), RD2-074 and RD2-122 (TC-798 serves whole statements or marked excerpts) and RD2-083 (TC-652 and TC-816:
  the `cells/python` compatibility answer warns that the registry serves 26.10.0 while the index describes 26.7.0).
  `ACCEPTED(P3)`: RD2-049 (`barcode/python` spells its repository `Barcode` in support and `BarCode` in install, as
  upstream does; both links resolve to the same repository), RD2-050 (no guidance maps a pixel size or margin to the
  `RenderOptions` fields, which are listed truthfully), and RD2-092 and RD2-103 (the `cells/python` and `cells/rust`
  agent guidance is the upstream contributor guide, served unchanged and marked as untrusted upstream content).
  `OPEN`, each with its reason and next action in its row and its probe in `tests/audit/probes/ws_g_a.yaml`: RD2-015
  and RD2-021 (the `3d/net` agent guidance still contradicts itself about 3MF and FBX, repeats a block and joins two
  tables), RD2-056 (the generated `cells/cpp` recipe has `SOURCE_SUBDIR`, but the drift notice of the same install
  answer still gives a FetchContent recipe without it, and the repository has no root `CMakeLists.txt`), RD2-062 (the
  `cells/go` agent guidance still names absent files and APIs), RD2-068 (`cells/go` formats never says `.xlsx` is the
  read/write format), RD2-084 (`cells/python` formats and limitations warn of the newer registry release, but the
  indexed `SaveFormat` answer carries no flag that 26.10.0 adds PDF export), RD2-111 (`cells/typescript` formats omits
  CSV, JSON and Markdown export and says nothing about PDF) and RD2-116 (`search_docs` still serves the
  `cells/typescript` defined-names claim without the caveat that limitations carries).
- **Round-2 ledger closure, part 4 (workstream G, reference-content truth; G3/TC-864, 2026-11-25).** Seventeen rows
  re-measured live in-process over `infra/demo-manifests` (through `serve_stdio.build_stdio_server` and an MCP client),
  with ground truth read from the committed `tests/fixtures/round3_readmes` READMEs and static clones at the pinned
  commits (nothing upstream was built or run). `FIXED`: RD2-150 (TC-561 and TC-786: `imaging/net` formats serves the
  README Supported formats section, and limitations is no longer empty), RD2-221 (TC-561 and TC-786: `pdf/typescript`
  answers formats and limitations from the README), RD2-243, RD2-244 and RD2-245 (TC-561 and TC-787: `slides/net`
  serves the README limitations and Save formats sections) and RD2-279 (TC-798: `words/python` formats serves whole
  sentences). `ACCEPTED(P3)`: RD2-155 (`imaging/net` support links the manifest's old repository name, which answers a
  301 to the current one), RD2-187 (`pdf/cpp` compatibility states only C++20; the compiler floor is on install),
  RD2-194 (`pdf/go` compatibility is the bare value 1.24) and RD2-251 (the `slides/net` agent guidance lists group
  shapes among API absences; limitations gives the precise statement). `OPEN`, each with its reason and next action in
  its row and its probe in `tests/audit/probes/ws_g_b.yaml`: RD2-168 (the `page/python` formats notice asserts a PDF
  contradiction that is not one), RD2-185 (`pdf/cpp` formats has 2 statements and omits raster output), RD2-200
  (`pdf/java` sections disagree on the version), RD2-214 (`pdf/python` formats omits HTML and Markdown export and serves
  an orphan sentence), RD2-232 (`slides/cpp` formats serves a clause cut from the README bullet about what is not in
  the public API, so PDF, HTML and SVG export reads as available, which the README says it is not), RD2-240
  (`slides/java` formats serves clipped clauses too) and RD2-263 (`tex/python` formats never names DVI output). Two
  further defects seen while measuring are not fixed here and need their own cards. First, for `pdf/go`, `pdf/java`,
  `pdf/net`, `slides/python` and `cells/rust` the formats and limitations text is not the upstream README at the pinned
  commit (it comes from the TC-119 sealed candidate pages; of the units checked, only 2, both on `pdf/go` limitations,
  were found there), although the served notice calls it verbatim README text at that commit. Second, the
  "Contradiction disclosed" sentences in formats notices (27 of them across 14 pilots) include pairs that do not
  contradict each other, as seen on `page/python`, `pdf/cpp`, `pdf/python`, `pdf/typescript`, `slides/java` and
  `words/python`.
- **Round-2 ledger closure, part 5 (workstream I, documentation categories; G3/TC-865, 2026-11-25).** Sixteen rows
  re-measured live in-process over `infra/demo-manifests` (through `serve_stdio.build_stdio_server` and an MCP client),
  with ground truth read statically from the upstream repositories at the pinned commits (nothing upstream was built or
  run). How many documentation chunks each category holds is served, with an explicit 0 for an empty one: every
  `search_docs` miss carries `content_type_counts` and `report_index_freshness` carries
  `documentation_content_type_counts` (TC-677, TC-651). Why a category is empty is not served: there is no
  `upstream_has_none` or `not_extracted` reason, so a 0 does not by itself mean that the repository has no such text
  (`pdf/typescript` below is a case where it has). For the 14 pilots of these rows whose `faq` is 0, the pinned
  repository has no FAQ section or file; their READMEs only link an external how-to and FAQ site on kb.aspose.org, and
  apart from one `words/net` `developer_guide` chunk neither a documentation chunk nor a `get_product_reference`
  section carries that link. `FIXED`: RD2-010, RD2-025, RD2-075, RD2-089, RD2-101, RD2-181, RD2-192, RD2-205, RD2-233
  and RD2-262 (the empty `faq` category is now visible in one call instead of only through repeated misses).
  `DISCLOSED`: RD2-137 (`email/python` has one troubleshooting chunk, its README Scope and Limitations section, and no
  FAQ; the pinned repository has no other such text, and the served counts say 1 and 0). `ACCEPTED(P3)`: RD2-045
  (`3d/typescript` still offers `faq` as a `content_type` value although it holds nothing) and RD2-145 (every
  `html/python` troubleshooting hit is the same single chunk, its README Scope and Limitations section, and `faq` is
  empty). `OPEN`, each with its reason and next action in its row and its probe in `tests/audit/probes/ws_i.yaml`:
  RD2-182 (a `pdf/cpp` troubleshooting search finds neither of the two defects the audit reproduced), RD2-224
  (`pdf/typescript` serves no `getting_started` or `troubleshooting` chunk although its README has those sections) and
  RD2-271 (19 of the 20 `words/net` `developer_guide` chunks share one title). One further defect seen while measuring
  is not fixed here and needs its own card: the `pdf/typescript` documentation chunks come from an aspose.org product
  page, and the text checked from them is nowhere in the repository at 155bfc7a, yet each chunk carries that commit as
  its `Source-Commit`; its install FAQ also points to an "install section above" that `search_docs` does not serve.
- **Round-2 ledger closure, example rows (workstreams C and D; G3/TC-881, 2026-11-26).** Thirty-four rows re-measured
  live in-process over `infra/demo-manifests` after the example adoption cards (TC-873, TC-875 to TC-878), without an
  embedding gateway, so examples were matched on their words only; upstream sample names were read from file listings
  at the pinned commits and nothing upstream was built or run. Meeting a pilot's minimum number of verified examples
  did not close a row: a row is closed only where the served examples answer what the finding asked. `FIXED`: RD2-012
  (the crashing `3d/net` README example is no longer served), RD2-030 (the `3d/python` STL and glTF snippets are
  complete), RD2-143 (the `html/python` stylesheet example is found), RD2-190 (the `pdf/go` bookmark example carries
  its import), RD2-204 (a `pdf/net` table example shows creation, extraction and the border requirement), RD2-207
  (`pdf/net` serves 15 verified examples) and RD2-284 (the truncated `words/python` base64 literal is gone).
  `DISCLOSED`: RD2-237 (the `slides/java` clone example carries registry entry SLIDES-JAVA-010B). `ACCEPTED(P3)`:
  RD2-186 (a query that is only the word `pdf` misses without the clause about semantic search) and RD2-273 (an unused
  `using` directive in a `words/net` merge example). `OPEN`, 24 rows, each with the failing query and the next action
  in its row and its probe in `tests/audit/probes/ws_cd_a.yaml` or `ws_cd_b.yaml`. Of these, RD2-078, RD2-097,
  RD2-121 and RD2-203 fail in example matching although a served example holds the words (`style` on `cells/net`,
  `load` on `cells/rust`, `save_to_eml` on `email/cpp`, `hello world` on `pdf/net`). The others lack a verified
  example for something the finding named: RD2-009, RD2-032, RD2-039, RD2-054, RD2-088, RD2-095, RD2-106, RD2-152,
  RD2-167, RD2-177, RD2-183, RD2-189, RD2-198, RD2-211, RD2-223, RD2-242, RD2-255, RD2-266 and RD2-277; and on
  `note/python` (RD2-163) no answer says that the sample `.one` files the examples open are in `testfiles/` of the
  upstream repository.
- **Round-2 ledger, rows recorded after their fixes (G3/TC-894, 2026-11-26).** Twenty-five rows whose behaviour
  TC-879, TC-884, TC-887 or TC-889 changed without editing the ledger, or that those cards left unrecorded,
  re-measured live in-process over `infra/demo-manifests`; this replaces the OPEN status the parts above give them.
  `FIXED`: RD2-028, RD2-056, RD2-068, RD2-168, RD2-185, RD2-200, RD2-232 and RD2-263. `DISCLOSED`: RD2-015 and
  RD2-021 (L-155, with a server note on the `3d/net` agent_guidance answer; for FBX also 3D-NET-003), RD2-017
  (3D-NET-007), RD2-062 (CELLS-GO-002, L-154), RD2-084 (CELLS-PY-002), RD2-091 (CELLS-PY-009, L-151), RD2-111
  (CELLS-TYPESCRIPT-009 for the missing PDF export), RD2-116 (L-146), RD2-182 (L-147), RD2-206 (PDF-NET-005, L-151),
  RD2-210 (PDF-PYTHON-001, L-144), RD2-222 (L-153), RD2-224 (L-148), RD2-230 (L-152) and RD2-271 (L-150).
  `ACCEPTED(P3)`: RD2-240. `OPEN`: RD2-214 (`pdf/python` formats omits the README bullet on PDF/A and PDF/UA, and its
  PDF/X line refers back to it). Each has its probe in `tests/audit/probes/` and its status in
  `tests/fixtures/round2_recorded_batch.json`.
- **Round-2 ledger, rows recorded with the last reference fixes (G3/TC-895, 2026-11-26).** Re-measured live
  in-process over `infra/demo-manifests`, without an embedding gateway; this replaces the OPEN status the parts
  above give these rows. `FIXED`: RD2-214 (`pdf/python` formats serves the PDF/A and PDF/UA bullet right before the
  PDF/X line that refers to it; the eight-line limit now leaves out the line about greyscale and multi-page TIFF
  output) and RD2-121 (`email/cpp` answers every query of the finding, `save_to_eml` included). `DISCLOSED`:
  RD2-078 (`cells/net` now answers `style` and `merge` too; `cell`, the product-family word, stays a miss by the
  rule L-054 states, and no served `cells/net` example holds `csv`) and RD2-191 (L-145). Two answers changed
  without a row of their own here: the `3d/net` known hazard presents no export format as safe and names the
  registered export defects, and `tex/python` formats discloses that its README both claims to parse LaTeX and says
  LaTeX is not implemented. Recorded after TC-883: `FIXED`: RD2-043 (`3d/typescript` reports 141 of 141 types, the
  141 exported declarations at 66cb26df; the 9 `Gltf*` interfaces their modules do not export are no longer served)
  and RD2-208 (`pdf/net` tags a `const` field `[const]` beside `[event]` and `[static, readonly]`, with a note naming
  each tag shown). `OPEN`: RD2-047 (`barcode/python` counts each function once, 9 of 9, but a symbol miss for
  `EciHelper` or `Gs1Helper` still names no registry id or limitation). Each row has its probe in
  `tests/audit/probes/` and its status in `tests/fixtures/round2_recorded_batch.json`.
- **Round-2 ledger, example gaps (G3/TC-893, 2026-11-26).** Re-measured offline over the regenerated
  `infra/demo-manifests` of the seven pilots this card re-ingests; this replaces the OPEN status the parts above give
  these rows. `FIXED`: RD2-054 (`cells/cpp` serves conditional formatting, data validation, page setup, named range
  and SUM formula programs; `table` still misses because the public headers declare no table type), RD2-095 and
  RD2-097 (`cells/rust` serves the style and loading samples; `style`, `loading`, `pagesetup`, `load`, `formula` and
  `save` answer; the loading example uses no repair flag or load diagnostic, which the library never reads or records
  at the pinned commit), RD2-177 and RD2-183 (`pdf/cpp` serves text extraction, TIFF and Standard14 rendering,
  watermark, image, merge/split and table programs), RD2-189 (`pdf/go` serves create, rotate, crop, annotate, search,
  sign and redact programs) and RD2-223 (`pdf/typescript` serves watermark, signing, PDF/A, merge/split, table,
  rotation and flow programs; the literal query `PDF/A` still reads as the word `pdf` alone). `DISCLOSED`: RD2-106
  (`cells/typescript` serves a data validation example titled as in memory only and a `toCsv` export; protection,
  merge and number format still miss because those calls have no effect, which the limitations and symbol answers
  say). `OPEN`: RD2-039 (`3d/typescript` serves one Collada export example only; the 3MF, glTF, STL and Collada
  import calls that would answer the other words are broken at the pinned commit). Each row has its probe in
  `tests/audit/probes/` and its status in `tests/fixtures/round2_recorded_batch.json`.
- **Round-2 ledger, Python example gaps (G3/TC-891, 2026-11-27).** Re-measured offline over the regenerated
  `infra/demo-manifests` of the ten Python pilots this card re-ingests, without an embedding gateway; this replaces
  the OPEN status the parts above give these rows. `FIXED`: RD2-032 (`3d/python` serves a save-then-reload program;
  `load`, `reimport` and `from_file` answer), RD2-088 (`cells/python` serves picture, date and encrypted-load
  programs), RD2-167 (`page/python` serves PostScript and XPS drawing programs), RD2-211 (`pdf/python` answers
  encrypt, decrypt, split, form, rotate, crop, search, replace, annotation, sign, redact, compress, attachment and
  create) and RD2-277 (`words/python` serves paragraph style and header-and-footer programs; no find-and-replace
  symbol exists). `DISCLOSED`: RD2-047 (L-156) and RD2-163 (the `note/python` limitations answer says the sample
  `.one` files are in `testfiles/` of the repository and not in the installed package). `OPEN`: RD2-255
  (`slides/python` answers image, notes, clone, markdown, connector, picture, animation and save; `chart` and
  `hyperlink` still miss, and chart examples stay excluded). Each row has its probe in `tests/audit/probes/` and its
  status in `tests/fixtures/round2_recorded_batch.json`.
- **The independent extraction-fidelity oracle program (`O1`-`O10`, REQ-G3-012) is closed** (G3/TC-781, O10's own
  closure action; every figure below re-verified directly against `docs/ORACLE_TRIAGE.md` and the real commits
  named, not transcribed from any card's prose). Nine implementation cards each fixed one real, distinct
  oracle-engine or extractor gap, confirmed `FIXED` by this card's own fresh, twice-green run of the suite named
  below: `TC-623`/`TC-624` (O1, resolving shell/definition same-name collisions and verifying inherited members
  against their named ancestor in the diff engine), `TC-676` (O2, the schema-validated Python public-API
  definition), `TC-679` (O3, wiring `excluded_dirs` into `enumerate_python`'s own directory check), `TC-682` (O4,
  Python kw-only/`*args`/`**kwargs`/`enum.auto()` signature completeness), `TC-689` (O5, Java enum-constant
  constructor arguments), `TC-690` (O6, synthesized public TypeScript constructor-parameter properties), `TC-691`
  (O7, the real Go/Rust/C++ disagreement classification that became `docs/ORACLE_TRIAGE.md`), `TC-692`/`TC-693`
  (O8, the hollow-pass guard and the per-pilot regression ratchet committed at `tests/fixtures/oracle/
  snapshot.json`), and `TC-694` (O9, resolving `TYPESCRIPT_NPM_PACKAGE_DIR` from `NPM_CONFIG_PREFIX`).

  Every real oracle-disagreement classification this project has ever made now ends in one of the plan's two
  allowed closure states for an oracle class - `FIXED` or `DEFINITIONAL` - never a third "disclosed limitation
  only" state. The two cross-cutting buckets confirmed three times independently (`OQ-020` Java, `OQ-021` .NET,
  `OQ-022` C++) are classified `DEFINITIONAL` here, for the first time by name, because each is a direct,
  confirmed consequence of what the oracle and its diff engine are deliberately defined to measure, not a
  correctness gap in either side's real extracted data: ancestor-member flattening (a member really declared only
  on a base class, which the oracle's parse-phase-only design, by deliberate scope, never replicates onto a
  served subclass - `pdf/cpp`'s `Annotation : BaseParagraph`; `email/cpp`'s `cfb_storage`/`cfb_stream` : `cfb_node`,
  24 promoted members, 0 remainder; `slides/cpp`'s `SimpleColorFormat : ColorFormat` and `Slide : BaseSlide`; and
  `pdf/go`'s own Go-specific struct-embedding-promotion variant, 480 promoted members, 0 remainder) and bare-name/
  overload-unaware matching (`diff_symbol`'s own bare-name comparison merges every real overload of one name into
  a single comparison, so `cells/cpp`'s 13, `email/cpp`'s 7, and `slides/cpp`'s 37 `signature` findings are each
  confirmed, individually, to be real overload sets colliding under one name, not a real signature disagreement
  in either side's extraction). `TC-732`'s own individual root-causing of the three previously-"by inspection
  alone" C++ pilots (`cells/cpp`, `slides/cpp`, `email/cpp`) landed exactly these two buckets and no new,
  unresolved third class.
- **Two real oracle *measurement* gaps `TC-732` found are named here honestly, not silently absorbed into O10's
  closure** (G3/TC-781). These are not disagreement classifications - they are header-resolution failures that
  leave real fixture content entirely unmeasured, so additional, currently-invisible `extra`/`missing` findings
  may exist behind them: `cells/cpp`'s real upstream repository nests its public headers one level deeper
  (`Aspose.Cells.Foss.Cpp/include/...`) than the oracle's C++ enumerator's own "`include/` directly under the
  repo root" fallback assumes, failing 110 of 186 headers; `slides/cpp`'s real upstream `#include <pugixml.hpp>`
  has no vendored copy available to the enumerator in the tested environment, failing 63 of 234 headers (and,
  once fetched, contaminating the count with 24 unrelated `pugixml` symbols - also not a real `slides/cpp`
  finding). Neither is `FIXED` (no `source_differential.py`/enumerator change has been made) nor `DEFINITIONAL`
  (a tooling coverage gap is not a by-design scope boundary) - naming them here precisely means a future card
  inherits them as real, bounded follow-up work, not an invisible gap behind an apparently-fully-closed oracle
  program.
- **The real oracle test suite closing this program was re-run fresh by this card, with Docker running, twice
  identically** (G3/TC-781): `tests/release/test_source_differential.py`, `test_oracle_shell_resolution.py`,
  `test_oracle_inherited_verification.py`, `test_oracle_triage_doc.py`, and `tests/deploy/
  test_release_known_limitations.py` together collect 342 tests; both runs reported 342 passed, 0 failed, exit
  code 0.
- **19 `docs/ROUND2_REVIEW.md` rows naming an O-series card stay honestly `OPEN`, not silently implied resolved
  by this closure** (`RD2-017`, `RD2-034`, `RD2-041`, `RD2-057`, `RD2-064`, `RD2-081`, `RD2-091`, `RD2-123`,
  `RD2-130`, `RD2-160`, `RD2-164`, `RD2-170`, `RD2-191`, `RD2-206`, `RD2-208`, `RD2-210`, `RD2-220`, `RD2-238`,
  `RD2-269`). Each was already individually investigated and correctly left `OPEN` by `TC-780`'s own I14 pass
  minutes before this card ran, for its own distinct, already-recorded reason (`docs/DECISION_LOG.md`'s
  2026-11-13 I14 entry) - O10 does not re-touch, re-count, or re-disposition any of them.
- **RESOLVED by G3/TC-783 (`load_manifest_sidecar` now reads the sidecar's `family` back); re-verified live by G3/TC-857 on
  2026-11-23: through the real serving wiring, a `subject.kind: package` entry such as `3D-JAVA-004` (3d/java has no
  manifest `known_hazards`) now reaches `get_product_reference`'s "limitations" answer. The paragraph below is the
  historical record of the defect as G3/TC-782 found it.** **The TC-641 (KD4) library-level `known_defects` merge into `get_product_reference`'s "limitations" answer
  is wired but structurally dead for every deployment, because `inputs.family` is never populated** (G3/TC-782,
  found while live-verifying C11's own 80 real `docs/ROUND2_REVIEW.md` C-series rows, not carded separately since
  the fix is a production-source change out of this pure-ledger card's own scope). `_known_defects_for_limitations`
  (`src/foss_mcp/mcp/tools/get_product_reference.py`) reads `inputs.family` and returns `()` - no hazard, no
  behavior change - whenever it is `None`; `infra.fetch_product_reference.load_manifest_sidecar`, the ONLY function
  that builds a served `ProductReferenceInputs` from a pilot's sidecar (used both by the real serving path,
  `infra/serve_http.py`'s `_serving_product_reference_inputs_without_known_hazards`, and by this project's own
  `tests/conformance/test_reference_content.py`), never sets `family=` at all - confirmed live, directly against
  the real serving wiring (`infra.serve_http._serving_product_reference_inputs`, not a mock): every real
  `subject.kind: package`/`commit` entry checked (`3D-JAVA-004`, `CELLS-RUST-011`, `PAGE-PYTHON-006`,
  `TEX-PYTHON-001`, `SLIDES-PY-001`, `IMAGING-NET-004`) returns zero merged hazards despite being a live, `open`
  registry entry naming exactly that pilot. `3D-NET-001` (`docs/ROUND2_REVIEW.md` row `RD2-011`) only reaches the
  served "limitations" answer today by a coincidence: the SAME real finding was independently, separately
  disclosed via the older, still-working TC-582 mechanism (`config/products/3d/net.yaml`'s own manifest-authored
  `known_hazards:` block, read directly by `infra/serve_http.py`'s `_with_deployment_known_hazards` with no
  dependency on `inputs.family`) - its presence is not evidence the newer KD4 path works. `method`/`class`-kind
  `known_defects` entries (KD2, `get_symbol`/`list_members`) are unaffected: confirmed live that `get_symbol` still
  correctly surfaces `SLIDES-JAVA-010`/`SLIDES-JAVA-010B` for `slides/java`, since that path never reads
  `inputs.family` either. Not fixed here (a production-source change, out of this card's `write_paths`); a future
  card should either have `load_manifest_sidecar` read the sidecar's own already-written `"family"` JSON field
  (`infra/fetch_product_reference.py` already writes it at ingestion time) into `ProductReferenceInputs.family`,
  or have `infra/serve_http.py` pass `deployment_config.family` through explicitly before calling
  `_known_defects_for_limitations`.

### Kubernetes chart (not part of the standalone release)

- **L-115** The serving pod's init container waits for the product-reference and recent-releases side files
  with a bounded deadline (`initGate.timeoutSeconds`, default 3900 s). A GitHub 403 during ingestion that holds
  past that bound no longer leaves the pod stuck in Init: the gate logs which files are missing and exits 0, and
  the pod starts WITHOUT them (degraded), not stuck. The standalone image has no init container.
- **L-116** `scripts/deploy/install_pilots.py` runs `helm upgrade --install --wait` without `--atomic`, so a failed
  install is not rolled back automatically. This is an operator tool, not part of the image.
- **L-117** The chart's NetworkPolicy allows traffic between all pods in the namespace, so pilots can reach each
  other. The standalone image runs one pilot per container.
- **L-118** The chart does not `required()` the family and platform values, so an unset release falls back to pdf/net.
  The standalone entrypoint refuses to start without a valid pilot.

- **L-134** All of this release's pilots are deployed from one image tag per gate, verified by the fleet-consistency
  test at deploy time, not by a one-time manual check. (Review finding FK8S-04.)
- **L-135** This release's own namespace retains only the generations its own retention policy keeps; pods or PVCs in
  other namespaces on a shared cluster are outside this product's control. (Review finding FK8S-10.)
- **L-141** The richer CMake-based install guidance for a pilot whose README documents install via a manifest path
  or a separate README document depends on a working GitHub token in the cluster's ingestion Job. That token is not
  currently available, so no pilot's baked product-reference sidecar carries these fields yet; ingestion now logs
  this fetch's failure visibly instead of swallowing it silently, and the gap closes on its own once the token is
  replaced, with no further release action needed. (Review finding RD3-080.)

### Reported, not defects

The reviews reported these, and they were checked and are not defects. They are listed so that every reported
finding has a published answer.

- **L-104** Reported: a class with a member named X outranks the types named X in `search_symbols`. Not reproduced:
  `search_symbols` ranks type-name matches above member-name matches, so "PageSize" and "IPresentation" return the
  type first. The three words/python `Document` results are three real upstream classes.
- **L-130** Reported: imaging/net serves only 3 types. Its extraction is not truncated (`type_count` 3, `truncated`
  false), so these three types are the library's whole public surface.
- **L-131** Three reported problems were false alarms. pdf/net's license is MIT, as its csproj states;
  `infra/rollback.py` is a tested operator command (tests/infra/test_rollback.py), not dead code; and repeated
  identical queries give identical answers.
- **L-132** Reported: `gatectl validate` failed during one audit. It was a transient mismatch while acceptance
  receipts were being written; `gatectl validate` passes on main and is run again at gate exit.

- **L-136** A developer-tooling docstring in prove_pilots.py has stale wording from an earlier, smaller fleet size;
  the script's behavior and constants are correct and unaffected. (Review finding FK8S-12.)

## 9. Deferred extraction improvements

These extractor improvements were planned and are not in this release. The full list of review findings is in `docs/REVIEW_LEDGER.md`.

- **TC-397** Would have fixed C++ extraction: parameters read from the declarator, out-of-line member definitions attached to their class, free functions published only from public headers, header-only constructors captured. Affected pilots are the four C++ pilots: pdf/cpp, cells/cpp, slides/cpp and email/cpp. A peer may see C++ parameter types without qualifiers or defaults, constructors missing, some free functions defined in headers missing, and functions defined only in `.cpp` files still listed.
- **TC-398** Would have made Go, Rust and TypeScript publish only their public API, with methods attached to their receiver type and import paths for symbol names. Affected pilots are pdf/go and cells/go (Go), cells/rust (Rust), and pdf/typescript, cells/typescript and 3d/typescript (TypeScript). A peer will see Go and Rust symbol names that are not import paths, and non-exported helpers or trait boilerplate listed as top-level functions.
- **TC-402** Would have re-extracted the four C++ fixtures at their pinned library commits with the corrected C++ extractor. Affected pilots are pdf/cpp, cells/cpp, slides/cpp and email/cpp. A peer will see the earlier C++ signatures unchanged.
- **TC-403** Would have re-extracted the six Go, Rust and TypeScript fixtures at their pinned library commits. Affected pilots are pdf/go, cells/go, cells/rust, pdf/typescript, cells/typescript and 3d/typescript. A peer will see the earlier fixtures unchanged.
- **TC-428** Would have fixed Go struct fields whose tag was published as their type. Affected pilots are the Go pilots pdf/go and cells/go. A peer may see a field type shown as a tag such as `json:"id,omitempty"` instead of the Go type.
- **TC-475** Would have filled empty JavaScript parameter and return types from the JSDoc tags. The only pilot it concerned was removed from the image, so no pilot of the image is affected.
- **TC-526** Would have fixed Java and Rust signature fidelity. Java (3d/java, cells/java, pdf/java, slides/java): a varargs parameter is dropped (`setPages(int... pages)` is served `setPages()`, 6 of 6 cases measured), generic bounds and `throws` clauses are not shown, public fields are not listed (34 properties of 3d/java such as the Quaternion `x`, `y`, `z`, `w`), no method is marked `static` (none of the 71, 76 and 159 static methods counted in three Java pilots), and a getter such as `isIdentity()` is also listed as a property `identity` that reads like a field. Rust (cells/rust): no method records its receiver, so cells/rust's 259 associated functions look like its 1,434 methods, and 6 cells/rust chunks are derive boilerplate. The `API-Coverage` line counts types, so no response marks these gaps.
- **TC-527** Would have served member documentation for Java and C# (13 pilots: the five Java and the eight .NET pilots). The first sentence of each member's comment is already in the fixtures (pdf/net 3,887 of 4,887 members of the first 300 types, cells/java 2,199 of 2,677, words/net 3,363 of 3,506) but no symbol chunk renders it, and the Javadoc `@param`, `@return`, `@throws` and C# `<param>`, `<returns>`, `<exception>` text is dropped. In 65 blind coding tasks on 13 pilots the served signatures were never wrong (0 in 1,037 calls), but 8 of 13 option, error and format tasks forced a guess and none of the 13 was fully answered. A peer gets signatures without parameter meaning, units, index base or exceptions.
- **TC-528** Would have served the same member documentation for Python (12 pilots), TypeScript and Node.js (5), Go (3), Rust (2) and C++ (5). Docstring Args, Returns and Raises, TSDoc, godoc, rustdoc and Doxygen text is not served. For example, the second `Document.save` call of pdf/python raises `FileExistsError` because `overwrite` defaults to False, which its docstring states and the index does not. A Python summary wrapped over two lines is served cut mid-sentence, and a sentence containing `e.g.` is cut there (cells/go `Cells`).
- **TC-531** Would have re-extracted the five Java fixtures at their pinned commits with the fidelity and documentation work, and raised pdf/java from 300 to its whole 1,239 types. The whole pdf/java surface (1,239 types) is indexed since TC-550, but the fidelity and documentation work still was not done: a peer sees the earlier Java signatures and documentation.

### What tells an agent

The coverage caveats that already exist are the only signal. Every symbol chunk carries an `API-Coverage:` line, for pdf/java `1239 of 1239 types`, and a pilot with functions adds a functions clause. `get_symbol` misses carry a `coverage_note`, and `search_symbols` and `lookup` misses carry it too (TC-515, TC-520). `report_index_freshness` returns `indexed_types`, `total_types` and the same note. Nothing marks a missing member, a dropped varargs parameter, a missing static mark or missing parameter documentation, so a peer must read the library's source or README for those.

### Not part of this release

`mcp-gateway`, the nginx reverse proxy of the development cluster, is not part of the release. It exists only in the cluster, is not in git, and routes only 14 of the pilots. Neither is anything in the Kubernetes chart's cluster install beyond what section 8 already lists under the chart. The standalone image is the release.
