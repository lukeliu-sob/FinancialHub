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
5. REQ-FH-014 (Documentation Sync):
   - Every tracked/untracked source file under backend/ (excluding __init__.py) and frontend/src/
     is a component in spec/trace-matrix.csv or listed in spec/untraced-allowlist.yaml with a reason.
   - Every change set touching a path matched by spec/doc-map.yaml also touches one of the mapped
     docs, or carries a "Docs-Impact: none - <reason>" waiver.
6. REQ-FH-019 (English Only): no tracked/untracked text file outside spec/archive/ contains CJK
   characters, except lines under backend/providers/ or tests/ carrying a 'lang-exempt: <reason>' marker.
7. REQ-FH-017 (Generated Docs): README endpoint table and .env.example keys match the code
   (delegates to scripts/gen_docs.py check_generated_docs).
8. Runs pytest on tests/offline/ if any offline tests exist.

Usage:
    python scripts/gate.py                      # full gate (spec, secrets, tests, docs vs working tree)
    python scripts/gate.py --docs               # REQ-FH-014 only, working tree vs HEAD
    python scripts/gate.py --docs --staged --commit-msg-file F   # git commit-msg hook
    python scripts/gate.py --docs --base origin/main             # CI / PR range
    python scripts/gate.py --docs --claude-stop-hook             # Claude Code Stop hook (exit 2 blocks)
"""

from __future__ import annotations

import argparse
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
DOC_MAP_FILE = SPEC_DIR / "doc-map.yaml"
UNTRACED_ALLOWLIST_FILE = SPEC_DIR / "untraced-allowlist.yaml"
DOCS_IMPACT_WAIVER_FILE = ROOT / ".docs-impact"

# REQ-FH-014: "Docs-Impact: none - <reason>" with a reason of at least 4 visible characters.
DOCS_IMPACT_WAIVER_RE = re.compile(
    r"^Docs-Impact:[ \t]*none[ \t]*[-:–—][ \t]*(?P<reason>\S.{3,})$",
    re.IGNORECASE | re.MULTILINE,
)
ENV_FILE = ROOT / ".env"

# REQ-FH-019: CJK scripts (Han, CJK punctuation, Hiragana, Katakana, Hangul, fullwidth forms).
CJK_RE = re.compile(
    "[\u2e80-\u2fdf\u3000-\u303f\u3040-\u30ff\u3100-\u31ff\u3400-\u4dbf\u4e00-\u9fff"
    "\uac00-\ud7af\uf900-\ufaff\uff00-\uffef]"
)
LANG_EXEMPT_RE = re.compile(r"lang-exempt:[ \t]*\S.{3,}")
LANG_EXEMPT_PREFIXES = ("backend/providers/", "tests/")
LANG_SKIP_PREFIXES = ("spec/archive/",)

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


def scan_language(files: list[str] | None = None) -> list[str]:
    """REQ-FH-019: repository text is English; CJK only on marked lines in providers and tests."""
    errors: list[str] = []
    for rel in files if files is not None else list_repo_files():
        rel = rel.replace("\\", "/")
        if rel.startswith(LANG_SKIP_PREFIXES):
            continue
        path = ROOT / rel
        if not path.is_file() or _is_binary_file(path):
            continue
        try:
            text = path.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            continue
        exempt_allowed = rel.startswith(LANG_EXEMPT_PREFIXES)
        for lineno, line in enumerate(text.splitlines(), start=1):
            if not CJK_RE.search(line):
                continue
            if exempt_allowed and LANG_EXEMPT_RE.search(line):
                continue
            errors.append(f"[REQ-FH-019] Non-English (CJK) text in '{rel}' line {lineno}.")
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


# ---------------------------------------------------------------------------
# REQ-FH-014: Documentation Sync
# ---------------------------------------------------------------------------


def is_traceable_source(path: str) -> bool:
    """Return True if a repo-relative POSIX path is in REQ-FH-014 component-coverage scope."""
    if path.startswith("backend/") and path.endswith(".py"):
        return not path.endswith("/__init__.py")
    return path.startswith("frontend/src/")


def glob_to_regex(pattern: str) -> re.Pattern[str]:
    """Translate a path glob (`**` crosses directories, `*` and `?` do not) to a regex."""
    out: list[str] = []
    i = 0
    while i < len(pattern):
        if pattern.startswith("**/", i):
            out.append("(?:.*/)?")
            i += 3
        elif pattern.startswith("**", i):
            out.append(".*")
            i += 2
        elif pattern[i] == "*":
            out.append("[^/]*")
            i += 1
        elif pattern[i] == "?":
            out.append("[^/]")
            i += 1
        else:
            out.append(re.escape(pattern[i]))
            i += 1
    return re.compile("^" + "".join(out) + "$")


def path_matches(path: str, patterns: list[str]) -> bool:
    return any(glob_to_regex(p).match(path) for p in patterns)


def _git(*args: str) -> str:
    result = subprocess.run(
        ["git", *args], cwd=ROOT, capture_output=True, text=True, encoding="utf-8", errors="replace"
    )
    if result.returncode != 0:
        raise RuntimeError(f"git {' '.join(args)} failed: {result.stderr.strip()}")
    return result.stdout


def list_repo_files() -> list[str]:
    """Tracked plus untracked-but-not-ignored files, so brand-new files cannot dodge the check."""
    out = _git("ls-files", "--cached", "--others", "--exclude-standard")
    return sorted({line.strip() for line in out.splitlines() if line.strip()})


def load_untraced_allowlist() -> list[dict]:
    if not UNTRACED_ALLOWLIST_FILE.exists():
        return []
    return load_yaml(UNTRACED_ALLOWLIST_FILE).get("untraced", []) or []


def find_untraced_components(
    repo_files: list[str], trace_rows: list[dict[str, str]], allowlist: list[dict]
) -> list[str]:
    """REQ-FH-014 part 1: every in-scope source file is traced or explicitly allowlisted."""
    errors: list[str] = []
    traced = {(row.get("component") or "").strip().replace("\\", "/") for row in trace_rows}
    existing = set(repo_files)

    allowed: set[str] = set()
    for idx, entry in enumerate(allowlist):
        path = str((entry or {}).get("path") or "").strip()
        reason = str((entry or {}).get("reason") or "").strip()
        if not path:
            errors.append(f"[REQ-FH-014] untraced-allowlist entry #{idx + 1} has no path")
            continue
        if not reason:
            errors.append(f"[REQ-FH-014] untraced-allowlist entry '{path}' has an empty reason")
            continue
        if path not in existing:
            errors.append(f"[REQ-FH-014] untraced-allowlist entry '{path}' does not exist (stale entry)")
        if path in traced:
            errors.append(
                f"[REQ-FH-014] '{path}' is in both trace-matrix.csv and untraced-allowlist.yaml; remove it from the allowlist"
            )
        allowed.add(path)

    for path in repo_files:
        if is_traceable_source(path) and path not in traced and path not in allowed:
            errors.append(
                f"[REQ-FH-014] Untraced component '{path}': add it to spec/trace-matrix.csv "
                "or to spec/untraced-allowlist.yaml with a reason"
            )
    return errors


def parse_name_status(text: str) -> dict[str, str]:
    """Parse `git diff --name-status` output into {path: status letter}; renames map the new path to 'R'."""
    changes: dict[str, str] = {}
    for line in text.splitlines():
        parts = line.rstrip("\r").split("\t")
        if len(parts) < 2 or not parts[0]:
            continue
        status = parts[0][0].upper()
        if status in {"R", "C"} and len(parts) >= 3:
            changes[parts[2]] = status
            if status == "R":
                changes[parts[1]] = "D"
        else:
            changes[parts[1]] = status
    return changes


def collect_changes(staged: bool, base: str | None) -> dict[str, str]:
    """Return {path: status} for the change set under review."""
    if base:
        return parse_name_status(_git("diff", "--name-status", "-M", f"{base}...HEAD"))
    if staged:
        return parse_name_status(_git("diff", "--cached", "--name-status", "-M"))
    changes = parse_name_status(_git("diff", "HEAD", "--name-status", "-M"))
    for path in _git("ls-files", "--others", "--exclude-standard").splitlines():
        if path.strip():
            changes.setdefault(path.strip(), "A")
    return changes


def find_docs_impact_waiver(text: str) -> str | None:
    """Return the waiver reason if text carries a valid 'Docs-Impact: none - <reason>' line."""
    match = DOCS_IMPACT_WAIVER_RE.search(text or "")
    return match.group("reason").strip() if match else None


def load_doc_map() -> list[dict]:
    if not DOC_MAP_FILE.exists():
        return []
    return load_yaml(DOC_MAP_FILE).get("rules", []) or []


def check_doc_impact(changes: dict[str, str], rules: list[dict], waiver_text: str = "") -> list[str]:
    """REQ-FH-014 part 2: code changes matched by a doc-map rule come with a mapped doc change."""
    errors: list[str] = []
    rule_errors: list[str] = []
    for idx, rule in enumerate(rules):
        name = str(rule.get("name") or f"rule#{idx + 1}")
        code_globs = list(rule.get("code") or [])
        doc_globs = list(rule.get("docs") or [])
        only_on = rule.get("only_on")
        if not code_globs or not doc_globs:
            errors.append(f"[REQ-FH-014] doc-map rule '{name}' needs non-empty 'code' and 'docs'")
            continue
        if only_on not in (None, "any", "added_or_renamed"):
            errors.append(f"[REQ-FH-014] doc-map rule '{name}' has unknown only_on '{only_on}'")
            continue
        wanted = {"A", "R", "C"} if only_on == "added_or_renamed" else {"A", "R", "C", "M", "D", "T"}

        doc_paths = {p for p in changes if path_matches(p, doc_globs)}
        triggers = sorted(
            p
            for p, st in changes.items()
            if st in wanted and path_matches(p, code_globs) and p not in doc_paths
        )
        if triggers and not doc_paths:
            shown = ", ".join(triggers[:5]) + (" ..." if len(triggers) > 5 else "")
            rule_errors.append(
                f"[REQ-FH-014] doc-map rule '{name}': changed {shown} but none of {doc_globs} changed"
            )

    if rule_errors and find_docs_impact_waiver(waiver_text) is None:
        errors.extend(rule_errors)
        errors.append(
            "[REQ-FH-014] Update the mapped docs, or waive with a 'Docs-Impact: none - <reason>' line "
            "(commit message trailer; for uncommitted work, in the gitignored .docs-impact file)."
        )
    return errors


def validate_doc_sync(
    trace_rows: list[dict[str, str]],
    staged: bool = False,
    base: str | None = None,
    commit_msg_file: str | None = None,
) -> list[str]:
    """Run both REQ-FH-014 checks against the live repository."""
    try:
        repo_files = list_repo_files()
        changes = collect_changes(staged=staged, base=base)
        if base:
            waiver_text = _git("log", "--format=%B", f"{base}..HEAD")
        elif commit_msg_file:
            waiver_text = Path(commit_msg_file).read_text(encoding="utf-8", errors="replace")
        elif DOCS_IMPACT_WAIVER_FILE.exists():
            waiver_text = DOCS_IMPACT_WAIVER_FILE.read_text(encoding="utf-8", errors="replace")
        else:
            waiver_text = ""
    except (RuntimeError, OSError) as exc:
        return [f"[REQ-FH-014] Unable to inspect git state: {exc}"]

    errors = find_untraced_components(repo_files, trace_rows, load_untraced_allowlist())
    errors += check_doc_impact(changes, load_doc_map(), waiver_text)
    return errors


def validate_generated_docs() -> list[str]:
    """REQ-FH-017: README endpoint table and .env.example keys match code (see scripts/gen_docs.py)."""
    import importlib.util

    spec = importlib.util.spec_from_file_location("fh_gen_docs", ROOT / "scripts" / "gen_docs.py")
    if spec is None or spec.loader is None:
        return ["[REQ-FH-017] Unable to load scripts/gen_docs.py"]
    module = importlib.util.module_from_spec(spec)
    try:
        spec.loader.exec_module(module)
    except Exception as exc:
        return [f"[REQ-FH-017] Unable to load scripts/gen_docs.py: {type(exc).__name__}: {exc}"]
    return module.check_generated_docs()


def stop_hook_already_active(stdin_text: str) -> bool:
    """Claude Code sets stop_hook_active when a Stop hook already blocked once; allow stop then to avoid loops."""
    try:
        payload = json.loads(stdin_text) if stdin_text.strip() else {}
    except json.JSONDecodeError:
        return False
    return bool(isinstance(payload, dict) and payload.get("stop_hook_active"))


def run_docs_only(args: argparse.Namespace) -> int:
    if args.claude_stop_hook:
        stdin_text = "" if sys.stdin is None or sys.stdin.isatty() else sys.stdin.read()
        if stop_hook_already_active(stdin_text):
            return 0
    errors = validate_doc_sync(
        load_trace_rows(), staged=args.staged, base=args.base, commit_msg_file=args.commit_msg_file
    )
    errors += validate_generated_docs()
    if not errors:
        print("[docs]   REQ-FH-014 component coverage & doc-impact OK.")
        print("[docs]   REQ-FH-017 generated README endpoints & .env.example OK.")
        return 0
    stream = sys.stderr if args.claude_stop_hook else sys.stdout
    print(f"FAILED with {len(errors)} documentation-sync error(s):", file=stream)
    for e in errors:
        print(f"  - {e}", file=stream)
    print("  (see spec/doc-map.yaml; 'python scripts/spec_query.py --docs-for <path>' lists required docs;", file=stream)
    print("   'python scripts/gen_docs.py' regenerates the README endpoint table and .env.example keys)", file=stream)
    return 2 if args.claude_stop_hook else 1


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


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="FinancialHub local governance gate.")
    parser.add_argument("--docs", action="store_true", help="Run only the REQ-FH-014 documentation-sync checks.")
    parser.add_argument("--staged", action="store_true", help="Check the staged change set (git hooks).")
    parser.add_argument("--base", help="Check BASE...HEAD and its commit messages (CI / PR review).")
    parser.add_argument("--commit-msg-file", help="Commit message file to search for a Docs-Impact waiver.")
    parser.add_argument(
        "--claude-stop-hook",
        action="store_true",
        help="Claude Code Stop hook mode: errors to stderr, exit 2 to block the agent from stopping.",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    if args.docs:
        return run_docs_only(args)

    print("=== FinancialHub Local Governance Gate ===")
    spec_errors, active_by_id, trace_rows = validate_spec()
    secret_errors = scan_secrets()
    lang_errors = scan_language()
    impl_errors = validate_implemented_and_tests(active_by_id, trace_rows)
    doc_errors = validate_doc_sync(trace_rows, base=args.base) + validate_generated_docs()

    all_errors = spec_errors + secret_errors + lang_errors + impl_errors + doc_errors
    if all_errors:
        print(f"FAILED with {len(all_errors)} governance error(s):")
        for e in all_errors:
            print(f"  - {e}")
        return 1

    print("[spec]   Schema, REQ-FH-011 authority, IDs, dependencies, and trace-matrix OK.")
    print("[secret] REQ-FH-012 .gitignore & repository secret scan OK.")
    print("[lang]   REQ-FH-019 English-only repository text OK.")
    print("[tests]  REQ-FH-013 traceability & anti-hollow-test AST check OK.")
    print("[docs]   REQ-FH-014 component coverage & doc-impact OK.")
    print("[docs]   REQ-FH-017 generated README endpoints & .env.example OK.")

    rc = run_offline_tests()
    if rc != 0:
        print(f"FAILED: offline tests exited with code {rc}.")
        return rc

    print("=== GATE PASSED ===")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
