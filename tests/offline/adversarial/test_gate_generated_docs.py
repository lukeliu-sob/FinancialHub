"""Adversarial tests for REQ-FH-017: generated README endpoints and .env.example keys."""

from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest

import scripts.gate as gate

_SPEC = importlib.util.spec_from_file_location(
    "fh_gen_docs_test", Path(__file__).resolve().parents[3] / "scripts" / "gen_docs.py"
)
gen = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(gen)

README = "# X\n\n<!-- AUTOGEN:api-endpoints -->\n{body}\n<!-- /AUTOGEN:api-endpoints -->\n\n## After\n"
ROUTES = [("POST", "/api/v1/intelligence/refresh"), ("GET", "/api/v1/intelligence"), ("GET", "/health")]


def test_endpoint_table_is_sorted_and_deduplicated() -> None:
    table = gen.render_endpoint_table(ROUTES + [("GET", "/health"), ("DELETE", "/api/v1/intelligence")])
    lines = table.splitlines()
    assert lines[:2] == ["| Method | Path |", "|---|---|"]
    assert lines[2:] == [
        "| `GET` | `/api/v1/intelligence` |",
        "| `DELETE` | `/api/v1/intelligence` |",
        "| `POST` | `/api/v1/intelligence/refresh` |",
        "| `GET` | `/health` |",
    ]


def test_up_to_date_block_passes_and_crlf_is_tolerated() -> None:
    text = README.format(body=gen.render_endpoint_table(ROUTES))
    assert gen.check_api_block(text, ROUTES) == []
    assert gen.check_api_block(text.replace("\n", "\r\n"), ROUTES) == []


def test_new_route_without_readme_update_rejected() -> None:
    text = README.format(body=gen.render_endpoint_table(ROUTES[1:]))
    errors = gen.check_api_block(text, ROUTES)
    assert any("REQ-FH-017" in e and "differs" in e for e in errors)


def test_hand_edited_block_rejected() -> None:
    body = gen.render_endpoint_table(ROUTES) + "\n| `GET` | `/api/v1/made-up` |"
    errors = gen.check_api_block(README.format(body=body), ROUTES)
    assert any("differs" in e for e in errors)


def test_missing_markers_rejected_and_replace_refuses() -> None:
    errors = gen.check_api_block("# README without markers\n", ROUTES)
    assert any("missing the AUTOGEN" in e for e in errors)
    with pytest.raises(ValueError):
        gen.replace_block("# no markers", "api-endpoints", "x")


def test_replace_block_preserves_surrounding_text() -> None:
    text = README.format(body="stale")
    out = gen.replace_block(text, "api-endpoints", gen.render_endpoint_table(ROUTES))
    assert out.startswith("# X\n\n<!-- AUTOGEN:api-endpoints -->\n| Method")
    assert out.endswith("<!-- /AUTOGEN:api-endpoints -->\n\n## After\n")
    assert gen.check_api_block(out, ROUTES) == []


def test_scan_env_names_covers_all_read_forms() -> None:
    src = (
        "import os\nfrom os import getenv, environ\n"
        "a = os.getenv('A_KEY')\n"
        "b = os.environ.get('B_KEY', 'x')\n"
        "c = os.environ['C_KEY']\n"
        "d = getenv('D_KEY')\n"
        "e = environ.get('E_KEY')\n"
        "name = 'DYNAMIC'\nf = os.getenv(name)\n"
        "g = {**os.environ}\n"
    )
    assert gen.scan_env_names(src) == {"A_KEY", "B_KEY", "C_KEY", "D_KEY", "E_KEY"}


def test_env_example_keys_ignore_comments() -> None:
    text = "# A=1\nA_KEY=1\n  # DATABASE_URL=postgres\nB_KEY=\n\nnot a key\n"
    assert gen.parse_env_example_keys(text) == ["A_KEY", "B_KEY"]


def test_env_example_missing_extra_and_duplicate_rejected() -> None:
    text = "A_KEY=1\nSTALE_KEY=2\nA_KEY=3\nPOSTGRES_DB=x\n"
    errors = gen.check_env_example(text, {"A_KEY", "NEW_KEY"}, {"POSTGRES_DB"})
    assert any("missing" in e and "NEW_KEY" in e for e in errors)
    assert any("nothing reads" in e and "STALE_KEY" in e for e in errors)
    assert any("more than once" in e and "A_KEY" in e for e in errors)
    assert not any("POSTGRES_DB" in e for e in errors)


def test_env_example_in_sync_passes() -> None:
    assert gen.check_env_example("# c\nA_KEY=1\nPOSTGRES_DB=x\n", {"A_KEY"}, {"POSTGRES_DB"}) == []


def test_fix_env_example_appends_missing_drops_stale_keeps_comments() -> None:
    text = "# Providers\nA_KEY=1\nSTALE_KEY=2\n# STALE_KEY=commented example stays\n"
    fixed = gen.fix_env_example(text, {"A_KEY", "NEW_KEY"}, set())
    assert "STALE_KEY=2" not in fixed
    assert "# STALE_KEY=commented example stays" in fixed
    assert "# Providers\nA_KEY=1" in fixed
    assert fixed.endswith(gen.ENV_APPENDED_HEADER + "\nNEW_KEY=\n")
    assert gen.check_env_example(fixed, {"A_KEY", "NEW_KEY"}, set()) == []
    assert gen.fix_env_example(fixed, {"A_KEY", "NEW_KEY"}, set()) == fixed  # idempotent


def test_real_app_routes_exclude_framework_docs() -> None:
    routes = gen.collect_app_routes()
    paths = {p for _, p in routes}
    assert ("POST", "/api/v1/intelligence/refresh") in routes
    assert "/openapi.json" not in paths and "/docs" not in paths
    assert all(m != "HEAD" for m, _ in routes)


def test_repository_generated_docs_in_sync() -> None:
    assert gen.check_generated_docs() == []


def test_gate_surfaces_generated_doc_drift(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    fake_scripts = tmp_path / "scripts"
    fake_scripts.mkdir()
    (fake_scripts / "gen_docs.py").write_text(
        "def check_generated_docs():\n    return ['[REQ-FH-017] drift']\n", encoding="utf-8"
    )
    monkeypatch.setattr(gate, "ROOT", tmp_path)
    assert gate.validate_generated_docs() == ["[REQ-FH-017] drift"]

    (fake_scripts / "gen_docs.py").write_text("raise ImportError('fastapi missing')\n", encoding="utf-8")
    errors = gate.validate_generated_docs()
    assert errors and "Unable to load" in errors[0]
