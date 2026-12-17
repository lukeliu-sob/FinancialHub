"""Adversarial tests for REQ-FH-013: Anti-hollow test AST check & traceability in scripts/gate.py."""

from __future__ import annotations

import ast
from pathlib import Path

import pytest

import scripts.gate as gate


def _parse_single_fn(source: str) -> ast.FunctionDef | ast.AsyncFunctionDef:
    tree = ast.parse(source)
    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            return node
    raise AssertionError("No function found in source snippet")


@pytest.mark.parametrize(
    "snippet",
    [
        "def test_ok(x):\n    assert x == 42\n",
        "def test_raises():\n    with pytest.raises(ValueError):\n        int('bad')\n",
        "def test_unittest(self):\n    self.assertEqual(1 + 1, 2)\n",
        "async def test_async(fn):\n    res = await fn()\n    assert res is not None\n",
    ],
)
def test_substantive_assertions_accepted(snippet: str) -> None:
    fn = _parse_single_fn(snippet)
    assert gate._has_substantive_assertion(fn) is True


@pytest.mark.parametrize(
    "snippet",
    [
        "def test_pass():\n    pass\n",
        "def test_ellipsis():\n    ...\n",
        'def test_doc_only():\n    """only a docstring"""\n',
        "def test_assert_true():\n    assert True\n",
        "async def test_async_pass():\n    pass\n",
    ],
)
def test_empty_pass_and_assert_true_rejected(snippet: str) -> None:
    fn = _parse_single_fn(snippet)
    assert gate._has_substantive_assertion(fn) is False


@pytest.mark.parametrize(
    "snippet",
    [
        "def test_const_eq():\n    assert 1 == 1\n",
        "def test_const_str_eq():\n    assert 'ok' == 'ok'\n",
        "def test_truthy_int():\n    assert 1\n",
        "def test_truthy_str():\n    assert 'nonempty'\n",
        "def test_not_false():\n    assert not False\n",
        "def test_true_is_true():\n    assert True is True\n",
    ],
)
def test_tautological_constant_assertions_rejected(snippet: str) -> None:
    """Adversarial check: tautological constant-only assertions must be flagged as hollow."""
    fn = _parse_single_fn(snippet)
    assert gate._has_substantive_assertion(fn) is False, (
        f"Hollow tautological assertion bypassed AST check:\n{snippet}"
    )


def test_zero_test_functions_in_offline_test_file_rejected(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    offline_dir = tmp_path / "tests" / "offline" / "unit"
    offline_dir.mkdir(parents=True)
    (offline_dir / "test_empty_module.py").write_text(
        "def helper():\n    return 1\n", encoding="utf-8"
    )

    monkeypatch.setattr(gate, "ROOT", tmp_path)
    monkeypatch.setattr(gate, "OFFLINE_TESTS_DIR", tmp_path / "tests" / "offline")

    errors = gate.validate_implemented_and_tests({}, [])
    assert any("REQ-FH-013" in e and "zero test_* functions" in e for e in errors)


def test_implemented_req_missing_trace_component_or_test_ref_rejected(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setattr(gate, "ROOT", tmp_path)
    monkeypatch.setattr(gate, "OFFLINE_TESTS_DIR", tmp_path / "tests" / "offline")

    active_by_id = {
        "REQ-FH-201": {
            "id": "REQ-FH-201",
            "status": "implemented",
            "fit_criterion": {"test_refs": []},
        },
        "REQ-FH-202": {
            "id": "REQ-FH-202",
            "status": "implemented",
            "fit_criterion": {"test_refs": ["tests/offline/unit/test_missing.py"]},
        },
    }
    trace_rows = [
        {
            "req_id": "REQ-FH-202",
            "component": "backend/nonexistent.py",
            "verification": "tests/offline/unit/test_missing.py",
            "monitor": "none",
        }
    ]

    errors = gate.validate_implemented_and_tests(active_by_id, trace_rows)
    assert any("REQ-FH-201" in e and "missing from spec/trace-matrix.csv" in e for e in errors)
    assert any("REQ-FH-201" in e and "test_refs is empty" in e for e in errors)
    assert any("REQ-FH-202" in e and "component path does not exist" in e for e in errors)
    assert any("REQ-FH-202" in e and "test_ref does not exist" in e for e in errors)


def test_implemented_req_test_ref_outside_offline_dir_still_checked_for_hollow_tests(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Adversarial check: pointing test_refs outside tests/offline/ must not evade AST check."""
    (tmp_path / "backend").mkdir()
    (tmp_path / "backend" / "comp.py").write_text("X = 1\n", encoding="utf-8")
    (tmp_path / "tests").mkdir()
    (tmp_path / "tests" / "custom_check.py").write_text(
        "def test_hollow_bypass():\n    pass\n", encoding="utf-8"
    )

    monkeypatch.setattr(gate, "ROOT", tmp_path)
    monkeypatch.setattr(gate, "OFFLINE_TESTS_DIR", tmp_path / "tests" / "offline")

    active_by_id = {
        "REQ-FH-203": {
            "id": "REQ-FH-203",
            "status": "implemented",
            "fit_criterion": {"test_refs": ["tests/custom_check.py"]},
        }
    }
    trace_rows = [
        {
            "req_id": "REQ-FH-203",
            "component": "backend/comp.py",
            "verification": "tests/custom_check.py",
            "monitor": "none",
        }
    ]

    errors = gate.validate_implemented_and_tests(active_by_id, trace_rows)
    assert any("REQ-FH-013" in e and "Hollow test" in e for e in errors), (
        "Hollow test in test_refs outside tests/offline/ bypassed REQ-FH-013 AST check"
    )
