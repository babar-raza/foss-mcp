# Round-4 reference-surface review (2026-11-27, HEAD `9cadd356`)

Register for the independent review of the reference and freshness answers (3 P0, 9 P1, 10 P2, 5 P3: findings
F01 to F27), kept as `RD4-001` to `RD4-027`. The supervisor re-ran the review's reproduction script; the card
that opened this register re-ran it against its own worktree before changing anything (every scripted item
reproduced) and again afterwards.

- `FIXED`: the served answer no longer has the reported defect, and `tests/deploy/test_review4_ledger.py`
  replays it through the real server over the committed `infra/demo-manifests`.
- `DISCLOSED`: the defect is upstream or in the indexed data; the server now says so where a caller meets it,
  and the same test replays that. It stays open upstream until the library is re-indexed.
- `OPEN`: not closed; the last column names the next action.

No upstream defect named below was reproduced by running a program: they are readings of the code, the
published package files or the upstream changelog, and each registry entry says which.

## Register

| Id | Finding | Sev | Library | Summary | Status | Evidence or next action |
|---|---|---|---|---|---|---|
| RD4-001 | F01 | P0 | pdf/go | The install answer told a caller to pin a commit that leaves redacted text recoverable and predates security releases, with no warning | FIXED | Entries PDF-GO-010 to -015 (code read at cdf43df, the then-indexed commit). G3/TC-910 (2026-12-22) re-indexed pdf/go to 91dec40a431f7b87d7edc13113618c810c692d88 (v0.20.3), a real security release; all 6 entries were re-verified by reproduction (not merely read) and are now `status: fixed_upstream`, so the install answer correctly no longer opens with a SECURITY WARNING. The install answer of every OTHER library with an open security entry on its indexed commit (pdf/net, pdf/cpp, pdf/typescript, cells/go, imaging/net) still starts with the warnings, gives no pin or build advice for that commit and advises the newest release, or the newer upstream code where no release has the fix |
| RD4-002 | F02 | P0 | 27 libraries | Symbol-scoped data-loss, security and privacy warnings were absent from limitations, formats, install and lookup | FIXED | `limitations` lists every open registry entry of the library, one line each ending with its registry id, security, privacy and data loss first, for all 32 libraries. Not covered here: `lookup('known issues')` and `search_docs('limitations')` still answer from documentation only; the `get_product_reference` description now sends a caller to `limitations`. Next for those two tools: a following tools card |
| RD4-003 | F03 | P0 | 3d/java, 3d/net, 3d/typescript, slides/java | `formats` said broken save paths work, with no warning in the answer | FIXED | `formats` of every library with a format-related entry starts with those entries; the four reproduced answers replayed. No README sentence was removed |
| RD4-004 | F04 | P1 | all | The tool description said formats and limitations have no structured source | FIXED | New description; replayed for 32 libraries |
| RD4-005 | F05 | P1 | slides/net | The published package keeps removed slides in the saved file, with no warning | DISCLOSED | SLIDES-NET-010 (read at the package's commit 3a5de34) on `ISlide.Remove`, limitations and freshness. Open upstream in NuGet 26.9.0; the comment write-back is stated from the upstream changelog only |
| RD4-006 | F06 | P1 | 3d/java, 3d/net, 3d/python, words/python | Freshness said fresh, in_sync and 0 commits from equal version strings | FIXED | State and drift `unknown`, distance null, and the message says only version strings were compared. Verdicts measured from commits are unchanged. Not done: comparing 3d/java's tag commit or a package's build commit (needs re-fetched metadata) |
| RD4-007 | F07 | P1 | pdf/java | Install and freshness say Maven serves 26.9.0 although 26.11.0 was published before the index was built | FIXED | G3/TC-918 (2026-12-23): `--registry-ecosystem`/`--registry-coordinate` are now wired into `scripts/refresh/refreshlib/prepare.py`'s real `sidecars()` repin step (read from each pilot's own `package_registry_<key>.json`; never `onboard.py`'s Helm-ingestion-job command - deliberately deferred, OQ-030). `product_reference_pdf_java.json` was regenerated for real against the live Maven Central registry (fetched/checked 2026-12-23T20:04:08Z): the install answer now says "Maven Central serves version 26.12.0" (not the stale 26.9.0), `report_index_freshness`'s `published_version` is `26.12.0`, and `install_served_version` itself was refreshed to match (no longer the stale claim either). Replayed |
| RD4-008 | F08 | P1 | cells/net, cells/python, pdf/net | `compatibility` states target frameworks and Python versions the installed package does not have | FIXED | G3/TC-918 (2026-12-23): the same registry recheck also regenerated `product_reference_cells_net.json`, `product_reference_cells_python.json` and `product_reference_pdf_net.json` for real (fetched/checked 2026-12-23T20:05:30Z / 20:05:38Z / 20:05:47Z). `compatibility` now serves the published package's own live-refetched metadata, labelled as such: cells/net `net8.0` (NuGet nuspec, version 26.10.0), cells/python `>=3.10` (PyPI `info.requires_python`, version 26.10.0), pdf/net `net10.0, .NETFramework4.8, net8.0, net9.0, .NETStandard2.0` (version 26.12.0) - none transcribed from the packaging manifest at the indexed commit any more. Replayed |
| RD4-009 | F09 | P1 | imaging/net | No warning of the hang on the symbol or install; no clone or build steps | DISCLOSED | The install answer starts with the security warning, has clone, checkout and `dotnet build` steps (of the newer upstream code 0f8899f), and `ImageProbe` carries IMAGING-NET-004. The quoted README sentence "Probe never throws" is still served below the warning. Next: re-index |
| RD4-010 | F10 | P1 | cells/java and like cases | A library data-loss warning did not reach the type that loads or saves | FIXED | Entry-point types added to the refs listed in the sweep below; `get_symbol` replayed for each. They do not attach the entry to code examples (`ENTRY_POINT_REFS`) |
| RD4-011 | F11 | P1 | pdf/typescript, tex/python | The licence answer omits the embedded AGPL font notice | FIXED | G3/TC-918 (2026-12-23): both sidecars were re-fetched for real with the current `fetch_product_reference.py`. pdf/typescript's own `THIRD-PARTY-NOTICES.md` genuinely discloses the embedded "URW base35 - AGPLv3 with font exception" font (fetched 2026-12-23T20:05:57Z) and now reaches `get_product_reference(section="license")`'s notice, verbatim, alongside the manifest's own "MIT". tex/python's own `LICENSE-FONTS` file is also now fetched and served (fetched 2026-12-23T20:06:05Z) - but its real content at the indexed commit 07db320334a0a58e11107b6ca8092b2e5047c1f8 says no font is bundled yet ("Full license texts will be added here when fonts are bundled in a future task"): there is no live AGPL notice to disclose for tex/python today, and the original finding's premise that tex/python's LICENSE-FONTS already discloses a bundled font does not hold at this commit. The mechanism is confirmed live and correct for both (it serves whatever the real file actually says); only pdf/typescript's real content happens to be the AGPL notice the finding described. Replayed for both |
| RD4-012 | F12 | P1 | cells/net, cells/java, cells/cpp, cells/rust | "encrypt workbook" answers WorkbookProtection as exact | FIXED | `lookup.py`'s `_unsupported_words` now runs `_encryption_claim_unsupported`, which degrades a loose-tier `exact` match to `partial` with `unmatched_terms=("encrypt",)` whenever the query names encryption but the candidate's own text does not, and attaches a "No file-encryption API" limitation sentence - same class of fix as TC-823/RD2-230, verified not to affect a candidate whose own text really does say "encrypt" (G3/TC-913) |
| RD4-013 | F13 | P2 | large result sets | `search_symbols` next_offset skips results the size cap drops | FIXED | `next_offset` is computed from the matches actually returned, also for the symbols inside `lookup` (that case is stated by `tests/mcp/test_response_budget_paging.py` only). Replayed by following it through every page of "Scene" in 3d/java, 3d/net and 3d/typescript, "slide" (page sizes 50 and 100) in slides/python and "Text" (100) in pdf/net: each match once, in rank order. A page the size cap fills holds fewer matches than top_k and the rest come on the next page; the added warnings make the measured first "Scene" and "slide" pages one match shorter than before this card |
| RD4-014 | F14 | P2 | libraries with symbol entries | `list_members('<Type>.<member>')` dropped the warnings `get_symbol` gives | FIXED | The member answer starts with them; replayed |
| RD4-015 | F15 | P2 | pdf/typescript, slides/cpp, html/python, pdf/cpp | Cut reference sections cannot be read on and are not counted | OPEN | Next: offset paging or chunk ids and a cut count (tools card) |
| RD4-016 | F16 | P2 | pdf/go, cells/go and others | Releases unreachable, wrong advice and in_index null in `list_recent_changes` | OPEN | Next: paging and in_index from ancestry (tools card) |
| RD4-017 | F17 | P2 | 3d/java, 3d/net, slides/net, words/net | `compatibility` invented "Sources disagree" from product versions, a TFM or a build SDK | FIXED | The four are gone. The real cells/go disagreement (AGENTS.md said Go "1.18", go.mod said otherwise, at the then-indexed commit fa4e890e) is itself now gone: G3/TC-910's re-index (2026-12-22, commit d4e55cab7700ad129fb9f5fb930a01a2a9550914, v26.12.0) fetched a current AGENTS.md that agrees with go.mod (both say Go 1.24.5) |
| RD4-018 | F18 | P2 | cells/go | Warnings assert v26.7.1 behaviour although the install command now gives v26.11.0 | OPEN | Next: re-fetch the registry version, drive staleness from the newest known version and re-verify the cells/go entries |
| RD4-019 | F19 | P2 | 3d/typescript, barcode/python, html/python, cells/rust, cells/typescript, pdf/typescript | Source-build answers did not check out the indexed commit | FIXED | Every clone in every install answer is followed by a checkout, the Cargo Git dependency has `rev`, and the "once the repository is live" condition is gone. pdf/typescript checks out the newer code instead (security rule, RD4-001) |
| RD4-020 | F20 | P2 | page/python | `published_version` was the git tag, not what the registry serves | FIXED | 26.9.0 is reported and the tag comparison is worded as one with the tag. The state stays `fresh`: it is measured from commits against the tag, and the message says the registry's commit was not compared |
| RD4-021 | F21 | P2 | cells/rust | Enum variants with a payload are reported as not declared | OPEN | Next: strip the payload from variant names (tools card) |
| RD4-022 | F22 | P2 | 3d/python | A shadowing stub answers as an empty class with no note | OPEN | Next: point the stub at the working class (tools card) |
| RD4-023 | F23 | P3 | 14 libraries | Ledger ids, card ids and local paths in served warnings | FIXED | Served warnings pass through `known_defects.public_text`; reference, freshness and symbol answers replayed for all libraries. Registry entry ids (for example PDF-CPP-014) are the public ids of the disclosures and stay |
| RD4-024 | F24 | P3 | cells/java, words/net, tex/python, pdf/python, html/python | Garbled example queries in tool descriptions | FIXED | The example task is an uncut title starting with an instruction verb, in all 32 descriptions |
| RD4-025 | F25 | P3 | cells/go | Tag v26.7.1 missing from `list_recent_changes` | OPEN | Next: merge all registry tags (tools card) |
| RD4-026 | F26 | P3 | drifted libraries | `fresh` and `stale=false` beside `package_ahead_of_index` | FIXED | Such an answer is `stale`; replayed with each library's own commit |
| RD4-027 | F27 | P3 | various | Small items (miss grammar, ignored offset, old support URL, unindexed exports) | OPEN | Next: tools card |

## Round-2 rows closed on `get_symbol` only

`docs/ROUND2_REVIEW.md` rows RD2-002 (3d/java STL save loses the geometry) and RD2-011 (3d/net formats claim
exports that fail) were marked `DISCLOSED` while the warning reached `get_symbol` and freshness but not the
`formats` answer that made the claim (and, for method entries, not `limitations`). Their history is left as it
is; RD4-002 and RD4-003 close the gap.

## Sweep for F10 (entry-point types added to refs)

| Library | Entries | Type added |
|---|---|---|
| 3d/java | 3D-JAVA-006, -015 | `com.aspose.threed.Scene` |
| 3d/net | 3D-NET-016, -019 | `Aspose.ThreeD.Scene` |
| 3d/typescript | 3D-TYPESCRIPT-011 to -015 | `aspose.threed.Scene.Scene` |
| cells/java | CELLS-JAVA-005 | `org.aspose.cells_foss.Workbook` |
| cells/typescript | CELLS-TYPESCRIPT-003, -004, -005, -008, -015, -016, -017, -019, -020 | `aspose_cells.workbook.Workbook` |
| imaging/net | IMAGING-NET-004 | `Aspose.Imaging.Foss.ImageProbe` |
| pdf/java | PDF-JAVA-002, -010 | `org.aspose.pdf.Document` |
| slides/cpp | SLIDES-CPP-002, -010 | `Aspose::Slides::Foss::Presentation` |
| slides/java | SLIDES-JAVA-010B, -013, -014 | `Presentation` (and `IPresentation` for -013, -014) |
| new entries | PDF-CPP-016, -018, -019, PDF-GO-010 to -015, PDF-NET-011, -012, PDF-TS-012 to -014, NOTE-PY-011, SLIDES-NET-010 | the library's `Document`, `Open` or `Presentation` |

## Upstream drift warnings (audit of 2026-11-27)

Added or re-stated, each confirmed against the indexed commit or the published package named in its entry:
pdf/go PDF-GO-010 to -015; pdf/cpp PDF-CPP-016 to -019; pdf/typescript PDF-TS-012 to -014; pdf/net
PDF-NET-011, -012; pdf/java PDF-JAVA-010 (PDF-JAVA-009's advice corrected); cells/go CELLS-GO-015 to -017;
imaging/net IMAGING-NET-004 (re-stated as a security entry); slides/java SLIDES-JAVA-013, -014; slides/net
SLIDES-NET-010; slides/python SLIDES-PY-011; note/python NOTE-PY-011; cells/typescript CELLS-TYPESCRIPT-020;
slides/cpp SLIDES-CPP-010.

Not added, because it could not be confirmed:

- slides/python "deleted comment text can remain" in the released 26.8.0: the changelog text describes orphaned
  threaded-comment parts, and the 26.8.0 wheel writes no threaded comments.
- pdf/java line-annotation endpoint reset and clipped table rows: wrong output rather than a security, privacy
  or data-loss defect, the second known only from a new code comment.
- pdf/go items stated by the upstream changelog only (for example lost metadata in Optimize, further redaction
  gaps such as inline images and stale ActualText) and the two advisories found not to apply to the indexed code.
- pdf/cpp, pdf/typescript, cells/go, imaging/net and pdf/net items stated by changelogs, commit messages or
  release notes only (for example cells/go unread inline strings, imaging/net wrong dimensions).
