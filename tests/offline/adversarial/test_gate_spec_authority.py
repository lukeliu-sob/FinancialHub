"""Adversarial tests for REQ-FH-011: Spec Authority enforcement in scripts/gate.py."""

from __future__ import annotations

from pathlib import Path

import pytest
import yaml

import scripts.gate as gate


def _make_req(
    req_id: str,
    *,
    status: str = "approved",
    approved_by: str | None = "project-owner",
    approved_at: str | None = "2026-12-17",
    statement: str = "The system enforces deterministic point-in-time validation.",
    depends_on: list[str] | None = None,
    superseded_by: str | None = None,
    deprecated_reason: str | None = None,
    deprecated_date: str | None = None,
) -> dict:
    return {
        "id": req_id,
        "type": "invariant",
        "priority": "must",
        "statement": statement,
        "fit_criterion": {
            "metric": "violation_count",
            "threshold": "== 0",
            "method": "adversarial_test",
            "test_refs": ["tests/offline/adversarial/test_gate_spec_authority.py"],
        },
        "source": ["user-request:2026-12-17#test"],
        "obligation_ref": [],
        "rationale": "Deterministic test fixture for REQ-FH-011.",
        "owner": "project-owner",
        "origin": "ai-drafted",
        "approved_by": approved_by,
        "approved_at": approved_at,
        "status": status,
        "depends_on": depends_on or [],
        "regression_scope": ["tests/offline/adversarial/test_gate_spec_authority.py"],
        "superseded_by": superseded_by,
        "deprecated_reason": deprecated_reason,
        "deprecated_date": deprecated_date,
    }


def _setup_spec_env(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    requirements: list[dict],
    retired: list[dict] | None = None,
    trace_csv: str = "req_id,component,verification,monitor\n",
) -> None:
    req_file = tmp_path / "requirements.yaml"
    retired_file = tmp_path / "retired.yaml"
    trace_file = tmp_path / "trace-matrix.csv"

    req_file.write_text(
        yaml.safe_dump({"version": "1.0", "requirements": requirements}, sort_keys=False),
        encoding="utf-8",
    )
    retired_file.write_text(
        yaml.safe_dump({"retired_requirements": retired or []}, sort_keys=False),
        encoding="utf-8",
    )
    trace_file.write_text(trace_csv, encoding="utf-8")

    monkeypatch.setattr(gate, "REQ_FILE", req_file)
    monkeypatch.setattr(gate, "RETIRED_FILE", retired_file)
    monkeypatch.setattr(gate, "TRACE_FILE", trace_file)


def test_valid_spec_passes_authority_checks(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    reqs = [
        _make_req("REQ-FH-101", status="approved"),
        _make_req(
            "REQ-FH-102",
            status="proposed",
            approved_by=None,
            approved_at=None,
            depends_on=["REQ-FH-101"],
        ),
    ]
    _setup_spec_env(
        monkeypatch,
        tmp_path,
        reqs,
        trace_csv="req_id,component,verification,monitor\nREQ-FH-101,scripts/gate.py,tests/x.py,none\n",
    )
    errors, active_by_id, _ = gate.validate_spec()
    assert errors == []
    assert set(active_by_id.keys()) == {"REQ-FH-101", "REQ-FH-102"}


@pytest.mark.parametrize(
    ("approved_by", "approved_at"),
    [
        ("project-owner", None),
        (None, "2026-12-17"),
        ("project-owner", "2026-12-17"),
    ],
)
def test_proposed_with_non_null_approval_rejected(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    approved_by: str | None,
    approved_at: str | None,
) -> None:
    reqs = [
        _make_req(
            "REQ-FH-101",
            status="proposed",
            approved_by=approved_by,
            approved_at=approved_at,
        )
    ]
    _setup_spec_env(monkeypatch, tmp_path, reqs)
    errors, _, _ = gate.validate_spec()
    assert any("REQ-FH-011" in err and "proposed" in err for err in errors)


@pytest.mark.parametrize(
    "approver",
    [
        "ai",
        "agent",
        "llm",
        "bot",
        "antigravity",
        "claude",
        "gpt",
        "gemini",
        "copilot",
        "codex",
        "Claude-Sonnet",
        "AI-Reviewer",
    ],
)
def test_ai_bot_approver_identifiers_rejected(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, approver: str
) -> None:
    reqs = [_make_req("REQ-FH-101", status="approved", approved_by=approver)]
    _setup_spec_env(monkeypatch, tmp_path, reqs)
    errors, _, _ = gate.validate_spec()
    assert any("REQ-FH-011" in err and "AI/bot" in err for err in errors)


@pytest.mark.parametrize(
    "approver",
    [
        "ai_agent",
        "claude_3",
        "gpt4",
        "gemini2",
        "coding_bot",
        "copilot_user",
    ],
)
def test_ai_bot_approver_underscore_and_digit_bypass_rejected(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, approver: str
) -> None:
    """Adversarial check: underscore/digit concatenation must NOT bypass AI approver ban."""
    reqs = [_make_req("REQ-FH-101", status="approved", approved_by=approver)]
    _setup_spec_env(monkeypatch, tmp_path, reqs)
    errors, _, _ = gate.validate_spec()
    assert any("REQ-FH-011" in err for err in errors), (
        f"AI/bot approver '{approver}' bypassed REQ-FH-011 check"
    )


def test_whitespace_only_approved_by_on_approved_req_rejected(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Adversarial check: whitespace-only approved_by must not satisfy human approval."""
    reqs = [_make_req("REQ-FH-101", status="approved", approved_by="   ")]
    _setup_spec_env(monkeypatch, tmp_path, reqs)
    errors, _, _ = gate.validate_spec()
    assert len(errors) > 0, "Whitespace-only approved_by bypassed schema and REQ-FH-011"


def test_active_depends_on_deprecated_retired_or_unknown_rejected(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    reqs = [
        _make_req(
            "REQ-FH-101",
            status="deprecated",
            superseded_by="REQ-FH-102",
            deprecated_reason="Superseded by v2.",
            deprecated_date="2026-12-17",
        ),
        _make_req("REQ-FH-102", status="approved", depends_on=["REQ-FH-101"]),
        _make_req("REQ-FH-103", status="approved", depends_on=["REQ-FH-099"]),
        _make_req("REQ-FH-104", status="approved", depends_on=["REQ-FH-999"]),
    ]
    retired = [{"id": "REQ-FH-099", "reason": "Retired in v1"}]
    _setup_spec_env(monkeypatch, tmp_path, reqs, retired=retired)
    errors, _, _ = gate.validate_spec()
    assert any("REQ-FH-102" in e and "deprecated" in e for e in errors)
    assert any("REQ-FH-103" in e and "retired" in e for e in errors)
    assert any("REQ-FH-104" in e and "unknown" in e for e in errors)


def test_duplicate_and_retired_id_collisions_rejected(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    reqs = [
        _make_req("REQ-FH-101"),
        _make_req("REQ-FH-101"),
    ]
    retired = [{"id": "REQ-FH-101", "reason": "Collision"}]
    _setup_spec_env(monkeypatch, tmp_path, reqs, retired=retired)
    errors, _, _ = gate.validate_spec()
    assert any("Duplicate active requirement ID" in e for e in errors)
    assert any("Retired ID collides" in e for e in errors)


def test_retired_status_in_active_file_and_vague_statements_rejected(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    reqs = [
        _make_req(
            "REQ-FH-101",
            status="retired",
            statement="The system should usually try to validate inputs.",
        )
    ]
    _setup_spec_env(monkeypatch, tmp_path, reqs)
    errors, _, _ = gate.validate_spec()
    assert any("status 'retired'" in e for e in errors)
    assert sum(1 for e in errors if "[style]" in e) == 3
