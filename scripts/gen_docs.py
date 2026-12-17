#!/usr/bin/env python3
"""Generate and check doc sections that mirror code one-to-one (REQ-FH-017).

1. README.md block between <!-- AUTOGEN:api-endpoints --> markers: every HTTP method/path pair
   registered on the FastAPI app from backend.api.app.create_app().
2. .env.example keys: exactly the env var names read via os.getenv / os.environ in backend/,
   plus the Docker Compose-only names listed under env_compose_only in spec/doc-map.yaml.

Usage:
    python scripts/gen_docs.py           # rewrite README block and .env.example keys
    python scripts/gen_docs.py --check   # exit 1 and list drift without writing
"""

from __future__ import annotations

import argparse
import ast
import re
import sys
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent
README_FILE = ROOT / "README.md"
ENV_EXAMPLE_FILE = ROOT / ".env.example"
DOC_MAP_FILE = ROOT / "spec" / "doc-map.yaml"
BACKEND_DIR = ROOT / "backend"

API_BLOCK = "api-endpoints"
ENV_APPENDED_HEADER = "# === Added by scripts/gen_docs.py (REQ-FH-017): document these ==="
ENV_KEY_RE = re.compile(r"^\s*([A-Z][A-Z0-9_]*)\s*=")
HTTP_METHOD_ORDER = ["GET", "POST", "PUT", "PATCH", "DELETE"]


# ---------------------------------------------------------------------------
# API endpoints
# ---------------------------------------------------------------------------


def collect_app_routes() -> list[tuple[str, str]]:
    """Return (method, path) for every APIRoute on the app built by create_app()."""
    if str(ROOT) not in sys.path:
        sys.path.insert(0, str(ROOT))
    from fastapi.routing import APIRoute

    from backend.api.app import create_app
    from backend.core.config import Settings

    app = create_app(Settings())  # defaults only: never reads .env secrets into generated docs
    routes: list[tuple[str, str]] = []
    for route in app.routes:
        if not isinstance(route, APIRoute):
            continue  # skips FastAPI's own /docs, /redoc, /openapi.json
        for method in route.methods or set():
            if method != "HEAD":
                routes.append((method, route.path))
    return routes


def render_endpoint_table(routes: list[tuple[str, str]]) -> str:
    def key(r: tuple[str, str]) -> tuple[str, int, str]:
        rank = HTTP_METHOD_ORDER.index(r[0]) if r[0] in HTTP_METHOD_ORDER else len(HTTP_METHOD_ORDER)
        return (r[1], rank, r[0])

    lines = ["| Method | Path |", "|---|---|"]
    for method, path in sorted(set(routes), key=key):
        lines.append(f"| `{method}` | `{path}` |")
    return "\n".join(lines)


def _markers(name: str) -> tuple[str, str]:
    return f"<!-- AUTOGEN:{name} -->", f"<!-- /AUTOGEN:{name} -->"


def extract_block(text: str, name: str) -> str | None:
    start, end = _markers(name)
    i, j = text.find(start), text.find(end)
    if i == -1 or j == -1 or j < i:
        return None
    return text[i + len(start) : j].strip("\r\n")


def replace_block(text: str, name: str, body: str) -> str:
    start, end = _markers(name)
    i, j = text.find(start), text.find(end)
    if i == -1 or j == -1 or j < i:
        raise ValueError(f"README is missing the {start} ... {end} markers")
    return text[: i + len(start)] + "\n" + body + "\n" + text[j:]


def check_api_block(readme_text: str, routes: list[tuple[str, str]]) -> list[str]:
    current = extract_block(readme_text, API_BLOCK)
    if current is None:
        return [f"[REQ-FH-017] README.md is missing the AUTOGEN:{API_BLOCK} markers"]
    expected = render_endpoint_table(routes)
    if current.replace("\r\n", "\n").strip() != expected.strip():
        return ["[REQ-FH-017] README.md API endpoint table differs from create_app() routes; run python scripts/gen_docs.py"]
    return []


# ---------------------------------------------------------------------------
# Environment variables
# ---------------------------------------------------------------------------


def _literal_str(node: ast.AST) -> str | None:
    return node.value if isinstance(node, ast.Constant) and isinstance(node.value, str) else None


def _is_os_environ(node: ast.AST) -> bool:
    return (
        isinstance(node, ast.Attribute)
        and node.attr == "environ"
        and isinstance(node.value, ast.Name)
        and node.value.id == "os"
    ) or (isinstance(node, ast.Name) and node.id == "environ")


def scan_env_names(source: str) -> set[str]:
    """Env var names read with a literal name via os.getenv / getenv / os.environ.get / os.environ[...]."""
    names: set[str] = set()
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Call) and node.args:
            func = node.func
            is_getenv = (isinstance(func, ast.Attribute) and func.attr == "getenv") or (
                isinstance(func, ast.Name) and func.id == "getenv"
            )
            is_environ_get = isinstance(func, ast.Attribute) and func.attr == "get" and _is_os_environ(func.value)
            if is_getenv or is_environ_get:
                name = _literal_str(node.args[0])
                if name:
                    names.add(name)
        elif isinstance(node, ast.Subscript) and _is_os_environ(node.value):
            name = _literal_str(node.slice)
            if name:
                names.add(name)
    return names


def collect_backend_env_names() -> set[str]:
    names: set[str] = set()
    for path in sorted(BACKEND_DIR.rglob("*.py")):
        if "__pycache__" in path.parts:
            continue
        names |= scan_env_names(path.read_text(encoding="utf-8"))
    return names


def load_compose_only_names() -> set[str]:
    if not DOC_MAP_FILE.exists():
        return set()
    data = yaml.safe_load(DOC_MAP_FILE.read_text(encoding="utf-8")) or {}
    return {str(n) for n in (data.get("env_compose_only") or [])}


def parse_env_example_keys(text: str) -> list[str]:
    """Active KEY= lines only; commented-out examples (# KEY=...) are ignored."""
    return [m.group(1) for line in text.splitlines() if (m := ENV_KEY_RE.match(line))]


def check_env_example(env_text: str, code_names: set[str], compose_only: set[str]) -> list[str]:
    errors: list[str] = []
    keys = parse_env_example_keys(env_text)
    expected = code_names | compose_only
    dupes = sorted({k for k in keys if keys.count(k) > 1})
    missing = sorted(expected - set(keys))
    extra = sorted(set(keys) - expected)
    if dupes:
        errors.append(f"[REQ-FH-017] .env.example declares keys more than once: {', '.join(dupes)}")
    if missing:
        errors.append(f"[REQ-FH-017] .env.example is missing env vars read in backend/: {', '.join(missing)}")
    if extra:
        errors.append(
            f"[REQ-FH-017] .env.example declares keys nothing reads: {', '.join(extra)} "
            "(remove them, or list Compose-only names under env_compose_only in spec/doc-map.yaml)"
        )
    return errors


def fix_env_example(env_text: str, code_names: set[str], compose_only: set[str]) -> str:
    """Drop active lines for unread keys, append missing keys (empty values) under a header."""
    expected = code_names | compose_only
    kept = [
        line
        for line in env_text.splitlines()
        if not ((m := ENV_KEY_RE.match(line)) and m.group(1) not in expected)
    ]
    present = set(parse_env_example_keys("\n".join(kept)))
    missing = sorted(expected - present)
    if missing:
        if ENV_APPENDED_HEADER not in kept:
            kept += ["", ENV_APPENDED_HEADER]
        kept += [f"{name}=" for name in missing]
    return "\n".join(kept).rstrip("\n") + "\n"


# ---------------------------------------------------------------------------
# Entry points
# ---------------------------------------------------------------------------


def check_generated_docs() -> list[str]:
    """REQ-FH-017 drift check used by scripts/gate.py."""
    try:
        routes = collect_app_routes()
    except Exception as exc:  # import/config failure must fail the gate, not pass silently
        return [f"[REQ-FH-017] Unable to build FastAPI app for endpoint listing: {type(exc).__name__}: {exc}"]
    errors = check_api_block(README_FILE.read_text(encoding="utf-8"), routes)
    errors += check_env_example(
        ENV_EXAMPLE_FILE.read_text(encoding="utf-8"), collect_backend_env_names(), load_compose_only_names()
    )
    return errors


def write_generated_docs() -> list[str]:
    changed: list[str] = []
    readme = README_FILE.read_text(encoding="utf-8")
    new_readme = replace_block(readme, API_BLOCK, render_endpoint_table(collect_app_routes()))
    if new_readme != readme:
        README_FILE.write_text(new_readme, encoding="utf-8")
        changed.append("README.md")
    env_text = ENV_EXAMPLE_FILE.read_text(encoding="utf-8")
    new_env = fix_env_example(env_text, collect_backend_env_names(), load_compose_only_names())
    if new_env != env_text:
        ENV_EXAMPLE_FILE.write_text(new_env, encoding="utf-8")
        changed.append(".env.example")
    return changed


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--check", action="store_true", help="Report drift without writing (exit 1 on drift).")
    args = parser.parse_args(argv)
    if args.check:
        errors = check_generated_docs()
        for e in errors:
            print(e)
        return 1 if errors else 0
    changed = write_generated_docs()
    print("Updated: " + ", ".join(changed) if changed else "Generated docs already up to date.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
