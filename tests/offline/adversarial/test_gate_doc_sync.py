"""Adversarial tests for REQ-FH-014: documentation sync checks in scripts/gate.py."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

import scripts.gate as gate

RULES = [
    {"name": "config-and-env", "code": ["backend/core/config.py"], "docs": [".env.example", "README.md"]},
    {
        "name": "backend-components-traceability",
        "code": ["backend/**/*.py"],
        "docs": ["spec/trace-matrix.csv", "spec/untraced-allowlist.yaml"],
        "only_on": "added_or_renamed",
    },
]


@pytest.mark.parametrize(
    ("pattern", "path", "expected"),
    [
        ("backend/**/*.py", "backend/x.py", True),
        ("backend/**/*.py", "backend/a/b/c.py", True),
        ("backend/**", "backend/a/b/c.vue", True),
        ("backend/*.py", "backend/a/c.py", False),
        ("spec/prompts/*.yaml", "spec/prompts/nl_query_v1.0.yaml", True),
        ("spec/prompts/*.yaml", "spec/prompts/sub/x.yaml", False),
        ("README.md", "docs/README.md", False),
    ],
)
def test_glob_semantics(pattern: str, path: str, expected: bool) -> None:
    assert gate.path_matches(path, [pattern]) is expected


@pytest.mark.parametrize(
    ("path", "expected"),
    [
        ("backend/worker/scheduler.py", True),
        ("backend/worker/__init__.py", False),
        ("frontend/src/components/X.vue", True),
        ("frontend/package.json", False),
        ("tests/offline/unit/test_x.py", False),
        ("scripts/gate.py", False),
    ],
)
def test_traceable_source_scope(path: str, expected: bool) -> None:
    assert gate.is_traceable_source(path) is expected


def test_untraced_new_backend_file_rejected() -> None:
    files = ["backend/api/new_router.py", "backend/api/__init__.py", "frontend/src/New.vue", "README.md"]
    errors = gate.find_untraced_components(files, [], [])
    assert any("backend/api/new_router.py" in e for e in errors)
    assert any("frontend/src/New.vue" in e for e in errors)
    assert not any("__init__" in e or "README" in e for e in errors)


def test_traced_or_allowlisted_files_accepted() -> None:
    files = ["backend/a.py", "backend/b.py"]
    rows = [{"req_id": "REQ-FH-001", "component": "backend/a.py"}]
    allow = [{"path": "backend/b.py", "reason": "shared plumbing"}]
    assert gate.find_untraced_components(files, rows, allow) == []


@pytest.mark.parametrize(
    ("entry", "fragment"),
    [
        ({"path": "backend/b.py", "reason": "   "}, "empty reason"),
        ({"path": "backend/b.py"}, "empty reason"),
        ({"reason": "no path"}, "has no path"),
        ({"path": "backend/gone.py", "reason": "deleted long ago"}, "stale entry"),
        ({"path": "backend/a.py", "reason": "double listed"}, "in both"),
    ],
)
def test_allowlist_cannot_be_abused(entry: dict, fragment: str) -> None:
    files = ["backend/a.py", "backend/b.py"]
    rows = [{"req_id": "REQ-FH-001", "component": "backend/a.py"}]
    errors = gate.find_untraced_components(files, rows, [entry])
    assert any(fragment in e for e in errors), errors


def test_code_change_without_doc_change_rejected() -> None:
    errors = gate.check_doc_impact({"backend/core/config.py": "M"}, RULES)
    assert any("config-and-env" in e and "backend/core/config.py" in e for e in errors)


def test_code_change_with_mapped_doc_change_accepted() -> None:
    changes = {"backend/core/config.py": "M", ".env.example": "M"}
    assert gate.check_doc_impact(changes, RULES) == []


def test_only_on_added_ignores_plain_modifications() -> None:
    assert gate.check_doc_impact({"backend/worker/scheduler.py": "M"}, RULES) == []
    errors = gate.check_doc_impact({"backend/worker/new_job.py": "A"}, RULES)
    assert any("backend-components-traceability" in e for e in errors)
    renamed = gate.check_doc_impact({"backend/worker/renamed.py": "R"}, RULES)
    assert any("backend/worker/renamed.py" in e for e in renamed)


def test_unrelated_doc_change_does_not_satisfy_rule() -> None:
    errors = gate.check_doc_impact({"backend/core/config.py": "M", "docs/roadmap.md": "M"}, RULES)
    assert any("config-and-env" in e for e in errors)


@pytest.mark.parametrize(
    "message",
    [
        "fix: typo\n\nDocs-Impact: none - internal refactor, no behaviour change\n",
        "fix: typo\r\n\r\nDocs-Impact: NONE: renamed a private helper\r\n",
    ],
)
def test_waiver_with_reason_accepted(message: str) -> None:
    assert gate.find_docs_impact_waiver(message) is not None
    assert gate.check_doc_impact({"backend/core/config.py": "M"}, RULES, message) == []


@pytest.mark.parametrize(
    "message",
    [
        "fix: typo",
        "Docs-Impact: none",
        "Docs-Impact: none - ",
        "Docs-Impact: none - ok",
        "Docs-Impact: updated - README later",
        "See Docs-Impact: none - not at line start",
    ],
)
def test_waiver_without_valid_reason_rejected(message: str) -> None:
    assert gate.find_docs_impact_waiver(message) is None
    errors = gate.check_doc_impact({"backend/core/config.py": "M"}, RULES, message)
    assert any("config-and-env" in e for e in errors)


@pytest.mark.parametrize(
    "rule",
    [
        {"name": "empty-docs", "code": ["backend/**"], "docs": []},
        {"name": "empty-code", "code": [], "docs": ["README.md"]},
        {"name": "bad-only-on", "code": ["backend/**"], "docs": ["README.md"], "only_on": "sometimes"},
    ],
)
def test_malformed_doc_map_rule_rejected(rule: dict) -> None:
    errors = gate.check_doc_impact({}, [rule])
    assert any(rule["name"] in e for e in errors)


def test_parse_name_status_handles_renames_and_crlf() -> None:
    out = "M\tbackend/a.py\r\nA\tbackend/new.py\nR087\tbackend/old.py\tbackend/moved.py\nD\tREADME.md\n"
    changes = gate.parse_name_status(out)
    assert changes == {
        "backend/a.py": "M",
        "backend/new.py": "A",
        "backend/moved.py": "R",
        "backend/old.py": "D",
        "README.md": "D",
    }


def test_working_tree_waiver_file_and_commit_msg_file(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setattr(gate, "list_repo_files", lambda: [])
    monkeypatch.setattr(gate, "collect_changes", lambda staged, base: {"backend/core/config.py": "M"})
    monkeypatch.setattr(gate, "load_doc_map", lambda: RULES)
    monkeypatch.setattr(gate, "load_untraced_allowlist", lambda: [])
    waiver = tmp_path / ".docs-impact"
    monkeypatch.setattr(gate, "DOCS_IMPACT_WAIVER_FILE", waiver)

    assert any("config-and-env" in e for e in gate.validate_doc_sync([]))

    waiver.write_text("Docs-Impact: none - only comments changed\n", encoding="utf-8")
    assert gate.validate_doc_sync([]) == []

    msg = tmp_path / "COMMIT_EDITMSG"
    msg.write_text("chore: tweak config\n", encoding="utf-8")
    errors = gate.validate_doc_sync([], staged=True, commit_msg_file=str(msg))
    assert any("config-and-env" in e for e in errors), "working-tree waiver must not leak into commit-msg mode"


def test_git_failure_is_reported_not_swallowed(monkeypatch: pytest.MonkeyPatch) -> None:
    def boom() -> list[str]:
        raise RuntimeError("not a git repository")

    monkeypatch.setattr(gate, "list_repo_files", boom)
    errors = gate.validate_doc_sync([])
    assert errors and "Unable to inspect git state" in errors[0]


def test_claude_stop_hook_blocks_with_exit_2_then_allows_retry(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(gate, "validate_doc_sync", lambda *a, **k: ["[REQ-FH-014] boom"])
    monkeypatch.setattr(gate, "load_trace_rows", lambda: [])

    class FakeStdin:
        def __init__(self, text: str) -> None:
            self.text = text

        def isatty(self) -> bool:
            return False

        def read(self) -> str:
            return self.text

    monkeypatch.setattr(gate.sys, "stdin", FakeStdin(json.dumps({"stop_hook_active": False})))
    assert gate.main(["--docs", "--claude-stop-hook"]) == 2
    assert "REQ-FH-014" in capsys.readouterr().err

    monkeypatch.setattr(gate.sys, "stdin", FakeStdin(json.dumps({"stop_hook_active": True})))
    assert gate.main(["--docs", "--claude-stop-hook"]) == 0

    assert gate.main(["--docs"]) == 1
