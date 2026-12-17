#!/usr/bin/env python3
"""Local deterministic governance & regression gate for FinancialHub.

Deterministically enforces Type A (AI coding agent) invariants and spec hygiene:
1. Schema validation of spec/requirements.yaml against spec/req-schema.json.
2. REQ-FH-011 (Spec Authority):
   - No status: proposed entry has non-null approved_by / approved_at.
   - Approved/implemented/deprecated entries require non-whitespace human approved_by.
   - No entry has an AI/bot identifier in approved_by (handles underscores & digits).
   - IDs are unique across spec/requirements.yaml and spec/archive/retired.yaml.
   - No active entry depends_on a deprecated or retired requirement ID.
   - No banned vague terms in requirement statements.
3. REQ-FH-012 (No Secret Leakage):
   - .gitignore explicitly excludes .env without a subsequent !.env negation.
   - No non-binary tracked/workspace file contains live .env secret values or hardcoded key patterns.
4. REQ-FH-013 (Anti-Hollow-Test & Traceability Integrity):
   - trace-matrix.csv references only active requirement IDs.
   - Every status: implemented entry has existing component & test_refs files.
   - Every test_* function in tests/offline/**/test_*.py AND any implemented test_refs/verification
     Python file contains at least one substantive non-constant assertion.
5. Runs pytest on tests/offline/ if any offline tests exist.
"""

from __future__ import annotations

import ast
import csv
import json
import re
import subprocess
import sys
from pathlib import Path

import jsonschema
import yaml

ROOT = Path(__file__).resolve().parent.parent
SPEC_DIR = ROOT / "spec"
REQ_FILE = SPEC_DIR / "requirements.yaml"
SCHEMA_FILE = SPEC_DIR / "req-schema.json"
RETIRED_FILE = SPEC_DIR / "archive" / "retired.yaml"
TRACE_FILE = SPEC_DIR / "trace-matrix.csv"
OFFLINE_TESTS_DIR = ROOT / "tests" / "offline"
GITIGNORE_FILE = ROOT / ".gitignore"
ENV_FILE = ROOT / ".env"

BANNED_STATEMENT_PATTERNS = [
    re.compile(r"\bshould\b", re.IGNORECASE),
    re.compile(r"\btry to\b", re.IGNORECASE),
    re.compile(r"\busually\b", re.IGNORECASE),
]

# Uses non-ASCII-letter boundaries so underscores/digits (e.g. ai_agent, gpt4, claude_3) are caught
BANNED_AI_APPROVER_PATTERNS = [
    re.compile(
        r"(?<![A-Za-z])(ai|agent|llm|bot|antigravity|claude|gpt|gemini|copilot|codex)(?![A-Za-z])",
        re.IGNORECASE,
    ),
]

HARDCODED_SECRET_PATTERNS = [
    re.compile(r"\bsk-[A-Za-z0-9]{20,}\b"),
    re.compile(r"EODHD_API_KEY\s*=\s*[0-9a-f]{10,}\.[0-9]{6,}"),
]

SKIP_DIRS = {".git", ".venv", "venv", "node_modules", "__pycache__", ".pytest_cache", "data"}
BINARY_SUFFIXES = {
    ".png",
    ".jpg",
    ".jpeg",
    ".gif",
    ".ico",
    ".webp",
    ".pdf",
    ".zip",
    ".gz",
    ".tar",
    ".parquet",
    ".db",
    ".sqlite",
    ".sqlite3",
    ".pyc",
    ".pyo",
    ".exe",
    ".dll",
    ".so",
    ".woff",
    ".woff2",
}


def load_yaml(path: Path) -> dict:
    with path.open("r", encoding="utf-8") as f:
        return yaml.safe_load(f) or {}


def load_trace_rows() -> list[dict[str, str]]:
    if not TRACE_FILE.exists():
        return []
    with TRACE_FILE.open("r", encoding="utf-8", newline="") as f:
        return list(csv.DictReader(f))


def validate_spec() -> tuple[list[str], dict[str, dict], list[dict[str, str]]]:
    errors: list[str] = []

    req_data = load_yaml(REQ_FILE)
    with SCHEMA_FILE.open("r", encoding="utf-8") as f:
        schema = json.load(f)

    validator = jsonschema.Draft202012Validator(schema)
    for err in sorted(validator.iter_errors(req_data), key=lambda e: list(e.path)):
        path_str = ".".join(str(p) for p in err.path) or "<root>"
        errors.append(f"[schema] {path_str}: {err.message}")

    active_reqs = req_data.get("requirements", [])
    retired_data = load_yaml(RETIRED_FILE) if RETIRED_FILE.exists() else {}
    retired_reqs = retired_data.get("retired_requirements", [])

    active_by_id: dict[str, dict] = {}
    for req in active_reqs:
        rid = req.get("id", "<missing>")
        if rid in active_by_id:
            errors.append(f"[id] Duplicate active requirement ID: {rid}")
        active_by_id[rid] = req

        stmt = req.get("statement", "")
        for pat in BANNED_STATEMENT_PATTERNS:
            if pat.search(stmt):
                errors.append(f"[style] {rid} statement contains banned vague term '{pat.pattern}'")

        status = req.get("status")
        approved_by = req.get("approved_by")
        approved_at = req.get("approved_at")

        # REQ-FH-011: Spec authority checks
        if status == "proposed" and (approved_by is not None or approved_at is not None):
            errors.append(f"[REQ-FH-011] {rid} is 'proposed' but has non-null approved_by/approved_at")

        if status in {"approved", "implemented", "deprecated"}:
            if not isinstance(approved_by, str) or not approved_by.strip():
                errors.append(
                    f"[REQ-FH-011] {rid} has status '{status}' but approved_by is empty or whitespace-only"
                )

        if isinstance(approved_by, str) and approved_by.strip():
            for pat in BANNED_AI_APPROVER_PATTERNS:
                if pat.search(approved_by):
                    errors.append(
                        f"[REQ-FH-011] {rid} approved_by='{approved_by}' appears to be an AI/bot identifier"
                    )

    retired_ids: set[str] = set()
    for req in retired_reqs:
        rid = req.get("id", "<missing>")
        if rid in retired_ids or rid in active_by_id:
            errors.append(f"[id] Retired ID collides with existing ID: {rid}")
        retired_ids.add(rid)

    for rid, req in active_by_id.items():
        if req.get("status") == "retired":
            errors.append(f"[lifecycle] {rid} has status 'retired' but is still in active requirements.yaml")
        for dep in req.get("depends_on", []):
            if dep in retired_ids:
                errors.append(f"[REQ-FH-011] {rid} depends_on retired ID: {dep}")
            elif dep not in active_by_id:
                errors.append(f"[REQ-FH-011] {rid} depends_on unknown ID: {dep}")
            elif active_by_id[dep].get("status") == "deprecated":
                errors.append(f"[REQ-FH-011] {rid} depends_on deprecated ID: {dep}")

    trace_rows = load_trace_rows()
    for idx, row in enumerate(trace_rows, start=2):
        rid = (row.get("req_id") or "").strip()
        if rid not in active_by_id:
            errors.append(f"[trace] Line {idx}: req_id '{rid}' not found in active requirements.yaml")

    return errors, active_by_id, trace_rows


def _load_live_env_secrets() -> list[str]:
    """Read non-empty secret values from local .env without ever printing them."""
    if not ENV_FILE.exists():
        return []
    secrets: list[str] = []
    for raw in ENV_FILE.read_text(encoding="utf-8", errors="ignore").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, val = line.split("=", 1)
        val = val.strip().strip('"').strip("'")
        key_upper = key.strip().upper()
        if any(tok in key_upper for tok in ("KEY", "SECRET", "TOKEN", "PASSWORD")) and len(val) >= 8:
            secrets.append(val)
    return secrets


def _gitignore_excludes_env(gitignore_path: Path) -> bool:
    """Verify .gitignore excludes .env and does not re-expose it via a later !.env negation."""
    ignored = False
    for raw in gitignore_path.read_text(encoding="utf-8", errors="ignore").splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if line in {".env", "/.env", "*.env"}:
            ignored = True
        elif line in {"!.env", "!/.env"}:
            ignored = False
    return ignored


def _is_binary_file(path: Path) -> bool:
    if path.suffix.lower() in BINARY_SUFFIXES:
        return True
    try:
        with path.open("rb") as f:
            chunk = f.read(4096)
        return b"\x00" in chunk
    except OSError:
        return True


def scan_secrets() -> list[str]:
    """REQ-FH-012: Verify .env is gitignored and no secret values leak into repo files."""
    errors: list[str] = []

    if not GITIGNORE_FILE.exists():
        errors.append("[REQ-FH-012] Missing .gitignore file.")
    elif not _gitignore_excludes_env(GITIGNORE_FILE):
        errors.append("[REQ-FH-012] .gitignore does not effectively exclude '.env' (missing or negated).")

    live_secrets = _load_live_env_secrets()

    for path in ROOT.rglob("*"):
        if any(part in SKIP_DIRS for part in path.parts):
            continue
        if not path.is_file() or path == ENV_FILE or path.name == ".env.example":
            continue
        if _is_binary_file(path):
            continue
        try:
            text = path.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            continue

        rel = path.relative_to(ROOT).as_posix()
        for secret in live_secrets:
            if secret in text:
                errors.append(f"[REQ-FH-012] Live .env secret value detected in '{rel}' (value redacted).")
                break

        for pat in HARDCODED_SECRET_PATTERNS:
            if pat.search(text):
                errors.append(f"[REQ-FH-012] Hardcoded credential pattern matched in '{rel}'.")
                break

    return errors


def _is_constant_expr(expr: ast.AST) -> bool:
    """Return True if an AST expression evaluates purely from literals/constants."""
    if isinstance(expr, ast.Constant):
        return True
    if isinstance(expr, ast.UnaryOp):
        return _is_constant_expr(expr.operand)
    if isinstance(expr, ast.BinOp):
        return _is_constant_expr(expr.left) and _is_constant_expr(expr.right)
    if isinstance(expr, ast.BoolOp):
        return all(_is_constant_expr(v) for v in expr.values)
    if isinstance(expr, ast.Compare):
        return _is_constant_expr(expr.left) and all(_is_constant_expr(c) for c in expr.comparators)
    if isinstance(expr, (ast.Tuple, ast.List, ast.Set)):
        return all(_is_constant_expr(e) for e in expr.elts)
    if isinstance(expr, ast.Dict):
        return all(k is not None and _is_constant_expr(k) for k in expr.keys) and all(
            _is_constant_expr(v) for v in expr.values
        )
    return False


def _has_substantive_assertion(fn_node: ast.FunctionDef | ast.AsyncFunctionDef) -> bool:
    """Return True if a test function has at least one non-constant assert or pytest.raises."""
    for node in ast.walk(fn_node):
        if isinstance(node, ast.Assert):
            if _is_constant_expr(node.test):
                continue
            return True
        if isinstance(node, ast.Call):
            func = node.func
            if isinstance(func, ast.Attribute) and func.attr in {
                "raises",
                "warns",
                "fail",
                "assertEqual",
                "assertTrue",
                "assertFalse",
                "assertIn",
                "assertRaises",
            }:
                return True
    return False


def validate_implemented_and_tests(
    active_by_id: dict[str, dict], trace_rows: list[dict[str, str]]
) -> list[str]:
    """REQ-FH-013: Verify implemented traceability targets exist and all test files are non-hollow."""
    errors: list[str] = []
    trace_by_id: dict[str, list[dict[str, str]]] = {}
    for row in trace_rows:
        rid = (row.get("req_id") or "").strip()
        if rid:
            trace_by_id.setdefault(rid, []).append(row)

    py_tests_to_check: set[Path] = set()

    for rid, req in active_by_id.items():
        if req.get("status") != "implemented":
            continue
        rows = trace_by_id.get(rid, [])
        if not rows:
            errors.append(f"[REQ-FH-013] {rid} is 'implemented' but missing from spec/trace-matrix.csv")
        for row in rows:
            comp = (row.get("component") or "").strip()
            if not comp or not (ROOT / comp).exists():
                errors.append(f"[REQ-FH-013] {rid} component path does not exist: '{comp}'")
            verif = (row.get("verification") or "").strip()
            if verif:
                vpath = ROOT / verif
                if vpath.exists() and vpath.suffix == ".py":
                    py_tests_to_check.add(vpath.resolve())

        test_refs = req.get("fit_criterion", {}).get("test_refs", [])
        if not test_refs:
            errors.append(f"[REQ-FH-013] {rid} is 'implemented' but fit_criterion.test_refs is empty")
        for tref in test_refs:
            tpath = ROOT / tref
            if not tpath.exists():
                errors.append(f"[REQ-FH-013] {rid} test_ref does not exist: '{tref}'")
            elif tpath.suffix == ".py":
                py_tests_to_check.add(tpath.resolve())

    if OFFLINE_TESTS_DIR.exists():
        for test_file in OFFLINE_TESTS_DIR.rglob("test_*.py"):
            py_tests_to_check.add(test_file.resolve())

    for test_file in sorted(py_tests_to_check):
        try:
            rel = test_file.relative_to(ROOT.resolve()).as_posix()
        except ValueError:
            rel = test_file.as_posix()
        try:
            tree = ast.parse(test_file.read_text(encoding="utf-8"), filename=rel)
        except SyntaxError as exc:
            errors.append(f"[REQ-FH-013] Syntax error in test file '{rel}': {exc}")
            continue

        test_fns = [
            n
            for n in ast.walk(tree)
            if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)) and n.name.startswith("test_")
        ]
        if not test_fns:
            errors.append(f"[REQ-FH-013] Test file '{rel}' defines zero test_* functions.")
        for fn in test_fns:
            if not _has_substantive_assertion(fn):
                errors.append(
                    f"[REQ-FH-013] Hollow test detected: '{rel}::{fn.name}' has no substantive assertion."
                )

    return errors


def run_offline_tests() -> int:
    if not OFFLINE_TESTS_DIR.exists():
        print("[tests] No tests/offline directory found; skipping pytest.")
        return 0
    test_files = list(OFFLINE_TESTS_DIR.rglob("test_*.py"))
    if not test_files:
        print("[tests] No offline test_*.py files yet; skipping pytest.")
        return 0
    print(f"[tests] Running pytest on {len(test_files)} offline test file(s)...")
    result = subprocess.run([sys.executable, "-m", "pytest", str(OFFLINE_TESTS_DIR)], cwd=ROOT)
    return result.returncode


def main() -> int:
    print("=== FinancialHub Local Governance Gate ===")
    spec_errors, active_by_id, trace_rows = validate_spec()
    secret_errors = scan_secrets()
    impl_errors = validate_implemented_and_tests(active_by_id, trace_rows)

    all_errors = spec_errors + secret_errors + impl_errors
    if all_errors:
        print(f"FAILED with {len(all_errors)} governance error(s):")
        for e in all_errors:
            print(f"  - {e}")
        return 1

    print("[spec]   Schema, REQ-FH-011 authority, IDs, dependencies, and trace-matrix OK.")
    print("[secret] REQ-FH-012 .gitignore & repository secret scan OK.")
    print("[tests]  REQ-FH-013 traceability & anti-hollow-test AST check OK.")

    rc = run_offline_tests()
    if rc != 0:
        print(f"FAILED: offline tests exited with code {rc}.")
        return rc

    print("=== GATE PASSED ===")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
