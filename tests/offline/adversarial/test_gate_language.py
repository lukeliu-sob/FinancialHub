"""Adversarial tests for REQ-FH-019: English-only repository text in scripts/gate.py.

CJK sample strings are built from code points so this file itself contains no CJK characters.
"""

from __future__ import annotations

from pathlib import Path

import pytest

import scripts.gate as gate

HAN = chr(0x592E) + chr(0x884C)  # two Han ideographs
KANA = chr(0x30C6) + chr(0x30B9)  # two Katakana characters
HANGUL = chr(0xD14C) + chr(0xC2A4)  # two Hangul syllables
FULLWIDTH_COLON = chr(0xFF1A)


def _repo(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, files: dict[str, str]) -> list[str]:
    for rel, content in files.items():
        p = tmp_path / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(content, encoding="utf-8")
    monkeypatch.setattr(gate, "ROOT", tmp_path)
    return sorted(files)


def test_english_only_repository_passes(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    files = _repo(
        monkeypatch,
        tmp_path,
        {
            "frontend/src/App.vue": "<template><h1>Watchlist</h1></template>\n",
            "docs/roadmap.md": "# Roadmap - cafe resume naive\n",
            "backend/core/models.py": "NAME = 'Apple Inc.'\n",
        },
    )
    assert gate.scan_language(files) == []


@pytest.mark.parametrize("sample", [HAN, KANA, HANGUL, "Price" + FULLWIDTH_COLON + "10"])
def test_cjk_in_ui_doc_or_spec_is_rejected(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, sample: str
) -> None:
    files = _repo(
        monkeypatch,
        tmp_path,
        {
            "frontend/src/components/NewsHubView.vue": f"<span>{sample}</span>\n",
            "docs/plan.md": f"line one\n{sample}\n",
            "spec/glossary.md": f"| {sample} |\n",
        },
    )
    errors = gate.scan_language(files)
    assert len(errors) == 3
    assert all("REQ-FH-019" in e for e in errors)
    assert any("docs/plan.md' line 2" in e for e in errors)


def test_exempt_marker_only_allowed_in_providers_and_tests(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    marked = f'"{HAN}"  # lang-exempt: external source field name\n'
    files = _repo(
        monkeypatch,
        tmp_path,
        {
            "backend/providers/market/registry.py": marked,
            "tests/offline/unit/test_x.py": marked,
            "backend/api/app.py": marked,
            "frontend/src/App.vue": f"<!-- {HAN} lang-exempt: label text -->\n",
        },
    )
    errors = gate.scan_language(files)
    flagged = sorted(e.split("'")[1] for e in errors)
    assert flagged == ["backend/api/app.py", "frontend/src/App.vue"]


def test_marker_without_reason_or_on_other_line_does_not_exempt(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    files = _repo(
        monkeypatch,
        tmp_path,
        {
            "tests/offline/unit/test_a.py": f'x = "{HAN}"  # lang-exempt:\n',
            "tests/offline/unit/test_b.py": f'# lang-exempt: fixture data\nx = "{HAN}"\n',
        },
    )
    errors = gate.scan_language(files)
    assert len(errors) == 2
    assert any("test_b.py' line 2" in e for e in errors)


def test_archive_and_binary_files_are_skipped(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    files = _repo(monkeypatch, tmp_path, {"spec/archive/retired.yaml": f"note: {HAN}\n"})
    (tmp_path / "assets").mkdir()
    (tmp_path / "assets" / "blob.bin").write_bytes(b"\x00" + HAN.encode("utf-8"))
    assert gate.scan_language([*files, "assets/blob.bin"]) == []
