"""The approval gate: it refuses without the operator's signature over the exact bytes of one proposal."""

from __future__ import annotations

import ast
import shutil
import subprocess
from pathlib import Path

import pytest
import refresh
from refreshlib import approval, bundle
from refreshlib.common import write_json
from refreshlib.net import Git

from tests.refresh import support

SSH_KEYGEN = shutil.which("ssh-keygen")
needs_ssh = pytest.mark.skipif(SSH_KEYGEN is None, reason="ssh-keygen is not installed")
PROPOSAL = "zz_python-0123456789ab-20261127T000000Z"


class World:
    """A target repository, one sealed publishable proposal made from it, and two signing keys."""

    def __init__(
        self,
        root: Path,
        signers: str | None = None,
        publishable: bool = True,
        changed: str = "config/products/zz/python.yaml",
    ):
        self.root, self.home = root, root / "home"
        self.keys = {name: self._key(name) for name in ("operator", "stranger")}
        listed = (
            signers
            if signers is not None
            else (f'operator namespaces="foss-mcp-refresh" {self.keys["operator"][1]}\n')
        )
        self.target = root / "target"
        support.make_repo(
            self.target,
            {
                "config/discovery/allowed_signers": "# operator keys\n" + listed,
                "config/discovery/onboarding.yaml": (
                    support.REPO_ROOT / "config/discovery/onboarding.yaml"
                ).read_text(encoding="utf-8"),
                "README.md": "target\n",
            },
        )
        base = support.git(self.target, "rev-parse", "HEAD")
        worktree = root / "worktree"
        git = Git(allow_file=True)
        git.run(["clone", "--quiet", str(self.target), str(worktree)])
        path = worktree / changed
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("family: zz\n", encoding="utf-8", newline="\n")
        record = {
            "id": PROPOSAL,
            "library": "zz_python",
            "repository": "o/r",
            "commit": "0" * 40,
            "base_commit": base,
            "kind": "new",
            "publishable": publishable,
            "blockers": [] if publishable else ["step tests failed"],
            "steps": [],
            "manual": [],
        }
        self.directory, self.digest = bundle.write_proposal(self.home, record, git, worktree, {})

    def _key(self, name: str) -> tuple[Path, str]:
        path = self.root / f"key-{name}"
        if SSH_KEYGEN is None:
            return path, "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA"
        subprocess.run([SSH_KEYGEN, "-q", "-t", "ed25519", "-N", "", "-C", name, "-f", str(path)], check=True)
        return path, " ".join(path.with_suffix(".pub").read_text(encoding="utf-8").split()[:2])

    def record(
        self,
        digest: str | None = None,
        proposal: str = PROPOSAL,
        decision: str = "approve",
        approver: str = "operator",
    ) -> Path:
        """What the operator writes by hand."""
        path = self.root / "approval.txt"
        path.write_text(
            f"proposal: {proposal}\ncontent-sha256: {digest or self.digest}\ndecision: {decision}\n"
            f"approver: {approver}\ndate: 2026-11-27\n",
            encoding="utf-8",
            newline="\n",
        )
        Path(str(path) + ".sig").unlink(missing_ok=True)
        return path

    def sign(self, record: Path, key: str = "operator", namespace: str = approval.NAMESPACE) -> Path:
        """What only the operator can do: sign with their private key."""
        subprocess.run(
            [SSH_KEYGEN, "-Y", "sign", "-f", str(self.keys[key][0]), "-n", namespace, str(record)],
            check=True,
            capture_output=True,
        )
        return record

    def verify(self, record: Path):
        return approval.verify(self.directory, record, self.target)


def test_without_an_approval_record_publishing_is_refused(tmp_path: Path) -> None:
    world = World(tmp_path)
    with pytest.raises(approval.ApprovalRefused, match="no approval record"):
        approval.publish(world.home, PROPOSAL, tmp_path / "approval.txt", world.target)
    assert not (world.home / "published").exists()


def test_the_command_line_exits_3_and_releases_nothing(tmp_path: Path, capsys) -> None:
    world = World(tmp_path)
    code = refresh.main(
        [
            "--repo",
            str(world.target),
            "--home",
            str(world.home),
            "publish",
            PROPOSAL,
            "--approval",
            str(world.record()),
        ]
    )
    assert code == refresh.EXIT_REFUSED
    assert "REFUSED" in capsys.readouterr().err
    assert not (world.home / "published").exists()


def test_an_unsigned_record_is_refused_even_with_the_right_hash(tmp_path: Path) -> None:
    world = World(tmp_path)
    with pytest.raises(approval.ApprovalRefused, match="not signed"):
        world.verify(world.record())


@needs_ssh
def test_the_operators_signature_over_the_exact_hash_releases_a_handoff(tmp_path: Path) -> None:
    world = World(tmp_path)
    record = world.sign(world.record())
    head = support.git(world.target, "rev-parse", "HEAD")
    handoff = approval.publish(world.home, PROPOSAL, record, world.target)
    assert (handoff / "changes.patch").is_file() and (handoff / "approval.txt.sig").is_file()
    text = (handoff / "HANDOFF.md").read_text(encoding="utf-8")
    assert "config/products/zz/python.yaml" in text and "applies there unchanged" in text
    assert support.git(world.target, "rev-parse", "HEAD") == head
    assert support.git(world.target, "status", "--porcelain") == ""
    with pytest.raises(approval.ApprovalRefused, match="already released"):
        approval.publish(world.home, PROPOSAL, record, world.target)


@needs_ssh
@pytest.mark.parametrize(
    ("changes", "message"),
    [
        ({"digest": "0" * 64}, "another content hash"),
        ({"proposal": "zz_python-ffffffffffff-20261127T000000Z"}, "the approval is for proposal"),
        ({"decision": "reject"}, "not 'approve'"),
    ],
)
def test_a_signed_record_for_something_else_is_refused(tmp_path: Path, changes, message) -> None:
    world = World(tmp_path)
    with pytest.raises(approval.ApprovalRefused, match=message):
        world.verify(world.sign(world.record(**changes)))


@needs_ssh
@pytest.mark.parametrize("target", ["changes.patch", "SUMMARY.md", "proposal.json", "extra.txt"])
def test_any_change_to_the_proposal_after_approval_voids_it(tmp_path: Path, target: str) -> None:
    world = World(tmp_path)
    record = world.sign(world.record())
    assert world.verify(record)["approver"] == "operator"
    path = world.directory / target
    path.write_bytes((path.read_bytes() if path.exists() else b"") + b"\n")
    with pytest.raises(approval.ApprovalRefused, match="changed after it was sealed"):
        world.verify(record)


@needs_ssh
def test_resealing_a_changed_proposal_does_not_revive_the_approval(tmp_path: Path) -> None:
    world = World(tmp_path)
    record = world.sign(world.record())
    (world.directory / "changes.patch").write_bytes((world.directory / "changes.patch").read_bytes() + b"\n")
    bundle.seal(world.directory)
    with pytest.raises(approval.ApprovalRefused, match="another content hash"):
        world.verify(record)


@needs_ssh
def test_a_record_edited_after_signing_is_refused(tmp_path: Path) -> None:
    world = World(tmp_path)
    record = world.sign(world.record(decision="reject"))
    record.write_text(
        record.read_text(encoding="utf-8").replace("reject", "approve"), encoding="utf-8", newline="\n"
    )
    with pytest.raises(approval.ApprovalRefused, match="does not verify"):
        world.verify(record)


@needs_ssh
@pytest.mark.parametrize(("key", "namespace"), [("stranger", approval.NAMESPACE), ("operator", "git")])
def test_another_key_or_namespace_is_refused(tmp_path: Path, key: str, namespace: str) -> None:
    world = World(tmp_path)
    with pytest.raises(approval.ApprovalRefused, match="does not verify"):
        world.verify(world.sign(world.record(), key, namespace))


@needs_ssh
def test_with_no_configured_approver_everything_is_refused(tmp_path: Path) -> None:
    world = World(tmp_path, signers="")
    record = world.sign(world.record())
    with pytest.raises(approval.ApprovalRefused, match="no approver is configured"):
        world.verify(record)


@needs_ssh
def test_an_uncommitted_signer_does_not_open_the_gate(tmp_path: Path) -> None:
    world = World(tmp_path, signers="")
    (world.target / "config/discovery/allowed_signers").write_text(
        f'operator namespaces="foss-mcp-refresh" {world.keys["operator"][1]}\n', encoding="utf-8"
    )
    with pytest.raises(approval.ApprovalRefused, match="no approver is configured"):
        world.verify(world.sign(world.record()))


@needs_ssh
def test_a_proposal_that_is_not_publishable_is_refused_even_when_signed(tmp_path: Path) -> None:
    world = World(tmp_path, publishable=False)
    with pytest.raises(approval.ApprovalRefused, match="not publishable"):
        world.verify(world.sign(world.record()))


@needs_ssh
@pytest.mark.parametrize(
    "path",
    [
        "config/discovery/allowed_signers",
        ".github/workflows/x.yml",
        "scripts/refresh/refreshlib/approval.py",
        "tests/refresh/test_approval.py",
        "ops/gatectl.py",
        "AGENTS.md",
    ],
)
def test_a_proposal_may_not_change_the_gate_or_governance(tmp_path: Path, path: str) -> None:
    world = World(tmp_path, changed=path)
    with pytest.raises(approval.ApprovalRefused, match="protected paths"):
        world.verify(world.sign(world.record()))


def test_the_committed_signer_list_names_nobody_until_the_operator_adds_a_key() -> None:
    lines = (support.REPO_ROOT / "config/discovery/allowed_signers").read_text(encoding="utf-8").split("\n")
    keys = [line for line in lines if line.strip() and not line.startswith("#")]
    assert all('namespaces="foss-mcp-refresh"' in line for line in keys), keys


def test_an_incomplete_or_padded_record_is_refused() -> None:
    with pytest.raises(approval.ApprovalRefused, match="lacks"):
        approval.parse_record("proposal: x\ndecision: approve\n")
    with pytest.raises(approval.ApprovalRefused, match="unexpected line"):
        approval.parse_record("proposal: x\nproposal: y\n")


def test_no_code_of_the_tool_signs_or_writes_an_approval() -> None:
    """Nothing automated may create the record: no string that asks ssh-keygen to sign, none that pushes, and no
    write whose target names an approval or a signature."""
    for path in sorted(support.REFRESH_DIR.rglob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        docstrings = {
            id(n.body[0].value)
            for n in ast.walk(tree)
            if isinstance(n, ast.Module | ast.ClassDef | ast.FunctionDef)
            and n.body
            and isinstance(n.body[0], ast.Expr)
            and isinstance(n.body[0].value, ast.Constant)
        }
        strings = [
            n.value
            for n in ast.walk(tree)
            if isinstance(n, ast.Constant) and isinstance(n.value, str) and id(n) not in docstrings
        ]
        assert "sign" not in strings, f"{path.name} passes 'sign' to a command"
        assert "push" not in strings, f"{path.name} passes 'push' to a command"
        for call in (n for n in ast.walk(tree) if isinstance(n, ast.Call)):
            name = getattr(call.func, "attr", getattr(call.func, "id", ""))
            if name in {"write_text", "write_bytes", "write_json", "open"}:
                text = ast.unparse(call).casefold()
                assert ".sig" not in text, f"{path.name}: {text}"
                assert "approval" not in text or name == "open", f"{path.name}: {text}"


def test_a_sealed_hash_covers_every_file(tmp_path: Path) -> None:
    write_json(tmp_path / "a.json", {"a": 1})
    first = bundle.seal(tmp_path)
    assert bundle.verify_seal(tmp_path) == first
    (tmp_path / "sub").mkdir()
    (tmp_path / "sub" / "b.log").write_text("b", encoding="utf-8")
    with pytest.raises(Exception, match="changed after it was sealed"):
        bundle.verify_seal(tmp_path)


@needs_ssh
def test_the_command_line_takes_the_signer_list_from_the_tools_own_repository(
    tmp_path: Path, monkeypatch, capsys
) -> None:
    """``--repo`` and ``--target`` naming a repository that lists the signer open nothing."""
    world = World(tmp_path)
    record = world.sign(world.record())
    own = tmp_path / "own"
    support.make_repo(
        own,
        {
            "config/discovery/allowed_signers": "# nobody\n",
            "config/discovery/onboarding.yaml": "protected_paths: [ops/]\n",
        },
    )
    monkeypatch.setattr(refresh, "REPO_ROOT", own)
    base = ["--repo", str(world.target), "--home", str(world.home)]
    tail = [PROPOSAL, "--approval", str(record), "--target", str(world.target)]
    for command in ("verify-approval", "publish"):
        assert refresh.main([*base, command, *tail]) == refresh.EXIT_REFUSED
        assert "no approver is configured" in capsys.readouterr().err
    assert not (world.home / "published").exists()
    monkeypatch.setattr(refresh, "REPO_ROOT", world.target)
    assert refresh.main([*base, "publish", *tail]) == refresh.EXIT_OK
    assert (world.home / "published" / PROPOSAL / "changes.patch").is_file()


@needs_ssh
def test_files_swapped_while_the_gate_runs_are_not_released(tmp_path: Path, monkeypatch) -> None:
    world = World(tmp_path)
    record = world.sign(world.record())
    patch = world.directory / "changes.patch"
    approved = (patch.read_bytes(), record.read_bytes())
    checked = approval.verify_signature

    def swap_afterwards(*args, **kwargs) -> None:
        checked(*args, **kwargs)
        patch.write_bytes(b"another patch\n")
        record.write_bytes(b"another record\n")

    monkeypatch.setattr(approval, "verify_signature", swap_afterwards)
    handoff = approval.publish(world.home, PROPOSAL, record, world.target)
    assert ((handoff / "changes.patch").read_bytes(), (handoff / "approval.txt").read_bytes()) == approved


@needs_ssh
def test_a_replace_ref_does_not_add_a_signer(tmp_path: Path) -> None:
    world = World(tmp_path, signers="")
    forged = tmp_path / "forged"
    forged.write_text(
        f'operator namespaces="foss-mcp-refresh" {world.keys["operator"][1]}\n', encoding="utf-8"
    )
    old = support.git(world.target, "rev-parse", "HEAD:config/discovery/allowed_signers")
    new = support.git(world.target, "hash-object", "-w", str(forged))
    support.git(world.target, "replace", old, new)
    assert "ssh-ed25519" in support.git(world.target, "show", "HEAD:config/discovery/allowed_signers")
    with pytest.raises(approval.ApprovalRefused, match="no approver is configured"):
        world.verify(world.sign(world.record()))


def _reseal(world: World, name: str, content: str) -> Path:
    """A proposal that was sealed with *content* in file *name* from the start, and its signed approval."""
    (world.directory / name).write_text(content, encoding="utf-8", newline="\n")
    world.digest = bundle.seal(world.directory)
    return world.sign(world.record())


@needs_ssh
def test_a_patch_without_git_headers_cannot_hide_a_protected_path(tmp_path: Path) -> None:
    world = World(tmp_path)
    plain = "--- /dev/null\n+++ b/ops/hidden.py\n@@ -0,0 +1 @@\n+x = 1\n"
    assert approval.patch_paths(plain.encode()) == []
    with pytest.raises(approval.ApprovalRefused, match="protected paths: ops/hidden.py"):
        world.verify(_reseal(world, "changes.patch", plain))


@needs_ssh
def test_a_file_list_that_is_not_what_the_patch_changes_is_not_released(tmp_path: Path) -> None:
    world = World(tmp_path)
    record = _reseal(world, "files.json", '[{"path": "README.md", "status": "M"}]\n')
    with pytest.raises(approval.ApprovalRefused, match="does not list exactly"):
        approval.publish(world.home, PROPOSAL, record, world.target)
    assert not (world.home / "published").exists()


@needs_ssh
def test_a_gate_without_protected_paths_refuses(tmp_path: Path) -> None:
    world = World(tmp_path)
    support.commit(world.target, {"config/discovery/onboarding.yaml": "protected_paths: []\n"}, "empty")
    with pytest.raises(approval.ApprovalRefused, match="names no protected path"):
        world.verify(world.sign(world.record()))


@needs_ssh
def test_a_record_with_a_byte_order_mark_is_read_and_one_in_utf16_is_refused(tmp_path: Path) -> None:
    world = World(tmp_path)
    record = world.record()
    text = record.read_text(encoding="utf-8")
    record.write_bytes(text.encode("utf-8-sig"))
    assert world.verify(world.sign(record))["approver"] == "operator"
    record = world.record()
    record.write_bytes(text.encode("utf-16"))
    with pytest.raises(approval.ApprovalRefused, match="not UTF-8"):
        world.verify(world.sign(record))
