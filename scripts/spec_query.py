#!/usr/bin/env python3
"""Minimal-disclosure query helper for FinancialHub spec artifacts.

Allows AI coding agents and humans to fetch only the exact subset of
spec/requirements.yaml needed for the current task, without loading the
entire register into context.

Examples:
    python scripts/spec_query.py --invariants
    python scripts/spec_query.py --component backend/ai/gateway.py
    python scripts/spec_query.py --id REQ-FH-003
    python scripts/spec_query.py --list-components
    python scripts/spec_query.py --docs-for backend/worker/scheduler.py
"""

from __future__ import annotations

import argparse
import csv
import json
import sys
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent
REQ_FILE = ROOT / "spec" / "requirements.yaml"
TRACE_FILE = ROOT / "spec" / "trace-matrix.csv"
DOC_MAP_FILE = ROOT / "spec" / "doc-map.yaml"


def load_requirements() -> tuple[list[dict], dict[str, dict]]:
    with REQ_FILE.open("r", encoding="utf-8") as f:
        data = yaml.safe_load(f) or {}
    reqs = data.get("requirements", [])
    by_id = {r["id"]: r for r in reqs if "id" in r}
    return reqs, by_id


def load_trace_rows() -> list[dict[str, str]]:
    if not TRACE_FILE.exists():
        return []
    with TRACE_FILE.open("r", encoding="utf-8", newline="") as f:
        return list(csv.DictReader(f))


def resolve_with_dependencies(seed_ids: list[str], by_id: dict[str, dict]) -> list[dict]:
    """Return requested entries plus all transitive depends_on entries in stable order."""
    visited: set[str] = set()
    ordered: list[dict] = []

    def visit(rid: str) -> None:
        if rid in visited:
            return
        visited.add(rid)
        entry = by_id.get(rid)
        if not entry:
            return
        for dep in entry.get("depends_on", []):
            visit(dep)
        ordered.append(entry)

    for rid in seed_ids:
        visit(rid)
    return ordered


def normalize_path(p: str) -> str:
    return p.replace("\\", "/").strip().lstrip("./")


def emit(payload: object, fmt: str) -> None:
    if fmt == "json":
        print(json.dumps(payload, ensure_ascii=False, indent=2))
    else:
        print(yaml.safe_dump(payload, allow_unicode=True, sort_keys=False))


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Minimal-disclosure query tool for FinancialHub spec/."
    )
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument(
        "--invariants",
        action="store_true",
        help="Return only active type: invariant entries.",
    )
    group.add_argument(
        "--component",
        type=str,
        help="Return requirements mapped to a component path (plus transitive depends_on).",
    )
    group.add_argument(
        "--id",
        dest="req_ids",
        nargs="+",
        help="Return specific requirement ID(s) plus transitive depends_on.",
    )
    group.add_argument(
        "--docs-for",
        nargs="+",
        help="List docs that spec/doc-map.yaml (REQ-FH-014) requires you to update when changing these paths.",
    )
    group.add_argument(
        "--list-components",
        action="store_true",
        help="List all component paths in spec/trace-matrix.csv with their req IDs.",
    )
    parser.add_argument(
        "--format",
        choices=["yaml", "json"],
        default="yaml",
        help="Output format (default: yaml).",
    )

    args = parser.parse_args()
    reqs, by_id = load_requirements()
    trace_rows = load_trace_rows()

    if args.invariants:
        invs = [r for r in reqs if r.get("type") == "invariant"]
        emit({"invariants": invs}, args.format)
        return 0

    if args.docs_for:
        sys.path.insert(0, str(ROOT))
        from scripts.gate import path_matches  # same glob semantics as the gate

        with DOC_MAP_FILE.open("r", encoding="utf-8") as f:
            rules = (yaml.safe_load(f) or {}).get("rules", []) or []
        result: dict[str, list[dict]] = {}
        for raw in args.docs_for:
            path = normalize_path(raw)
            result[path] = [
                {"rule": r.get("name"), "update_one_of": list(r.get("docs") or []), "only_on": r.get("only_on", "any")}
                for r in rules
                if path_matches(path, list(r.get("code") or []))
            ]
        emit({"docs_for": result}, args.format)
        return 0

    if args.list_components:
        mapping: dict[str, list[str]] = {}
        for row in trace_rows:
            comp = normalize_path(row.get("component", ""))
            rid = (row.get("req_id") or "").strip()
            if comp and rid:
                mapping.setdefault(comp, []).append(rid)
        emit({"components": mapping}, args.format)
        return 0

    if args.req_ids:
        missing = [rid for rid in args.req_ids if rid not in by_id]
        if missing:
            print(f"ERROR: Unknown requirement ID(s): {', '.join(missing)}", file=sys.stderr)
            return 1
        resolved = resolve_with_dependencies(args.req_ids, by_id)
        emit({"requirements": resolved}, args.format)
        return 0

    if args.component:
        target = normalize_path(args.component)
        matched_rows = [
            row
            for row in trace_rows
            if target == normalize_path(row.get("component", ""))
            or target in normalize_path(row.get("component", ""))
        ]
        if not matched_rows:
            print(
                f"No trace-matrix entries matched component '{args.component}'. "
                "Use --list-components to inspect mapped components.",
                file=sys.stderr,
            )
            return 1
        seed_ids = [row["req_id"].strip() for row in matched_rows if row.get("req_id")]
        resolved = resolve_with_dependencies(seed_ids, by_id)
        emit(
            {
                "query_component": target,
                "trace_matches": matched_rows,
                "requirements": resolved,
            },
            args.format,
        )
        return 0

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
