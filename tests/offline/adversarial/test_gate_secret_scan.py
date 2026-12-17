"""Adversarial tests for REQ-FH-012: Secret leakage & .gitignore enforcement in scripts/gate.py."""

from __future__ import annotations

from pathlib import Path

import pytest

import scripts.gate as gate


def _setup_repo_root(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    *,
    gitignore_content: str | None = ".env\n__pycache__/\n",
    env_content: str | None = None,
) -> Path:
    if gitignore_content is not None:
        (tmp_path / ".gitignore").write_text(gitignore_content, encoding="utf-8")
    if env_content is not None:
        (tmp_path / ".env").write_text(env_content, encoding="utf-8")

    monkeypatch.setattr(gate, "ROOT", tmp_path)
    monkeypatch.setattr(gate, "GITIGNORE_FILE", tmp_path / ".gitignore")
    monkeypatch.setattr(gate, "ENV_FILE", tmp_path / ".env")
    return tmp_path


def test_clean_repo_with_gitignored_env_passes(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    fake_secret = "LIVE_TEST_SECRET_VALUE_987654321"
    _setup_repo_root(
        monkeypatch,
        tmp_path,
        env_content=f"CUSTOM_API_KEY={fake_secret}\n",
    )
    (tmp_path / "backend").mkdir()
    (tmp_path / "backend" / "app.py").write_text("import os\nkey = os.getenv('CUSTOM_API_KEY')\n", encoding="utf-8")

    errors = gate.scan_secrets()
    assert errors == []


def test_missing_gitignore_or_missing_env_entry_fails(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    _setup_repo_root(monkeypatch, tmp_path, gitignore_content=None)
    errors_missing = gate.scan_secrets()
    assert any("REQ-FH-012" in e and "Missing .gitignore" in e for e in errors_missing)

    _setup_repo_root(monkeypatch, tmp_path, gitignore_content="*.pyc\n.venv/\n")
    errors_no_env = gate.scan_secrets()
    assert any("REQ-FH-012" in e and ".env" in e for e in errors_no_env)


def test_live_env_secret_leaked_in_source_detected_and_redacted(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    fake_secret = "SUPER_SECRET_TOKEN_XYZ_123456789"
    _setup_repo_root(
        monkeypatch,
        tmp_path,
        env_content=f"MY_SERVICE_TOKEN={fake_secret}\n",
    )
    (tmp_path / "leak.py").write_text(f'TOKEN = "{fake_secret}"\n', encoding="utf-8")

    errors = gate.scan_secrets()
    assert any("REQ-FH-012" in e and "leak.py" in e for e in errors)
    # Secret value must NEVER be echoed back in error messages
    assert all(fake_secret not in e for e in errors)


def test_hardcoded_credential_patterns_detected(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    _setup_repo_root(monkeypatch, tmp_path)
    # Construct synthetic test credentials dynamically so this test file itself stays clean
    synthetic_openai = "sk-" + "AbCdEfGhIj1234567890XyZ"
    synthetic_eodhd = "EODHD_API_KEY=" + "0123456789ab" + "." + "1234567"

    (tmp_path / "bad_openai.py").write_text(f'KEY = "{synthetic_openai}"\n', encoding="utf-8")
    (tmp_path / "bad_eodhd.yaml").write_text(f"env: {synthetic_eodhd}\n", encoding="utf-8")

    errors = gate.scan_secrets()
    assert any("bad_openai.py" in e for e in errors)
    assert any("bad_eodhd.yaml" in e for e in errors)


def test_env_example_and_actual_env_exempt_from_scan(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    fake_secret = "EXAMPLE_SECRET_VALUE_999888777"
    _setup_repo_root(
        monkeypatch,
        tmp_path,
        env_content=f"PROVIDER_API_KEY={fake_secret}\n",
    )
    (tmp_path / ".env.example").write_text("PROVIDER_API_KEY=your_key_here\n", encoding="utf-8")

    errors = gate.scan_secrets()
    assert errors == []


def test_secret_leaked_in_shell_ini_and_dockerfile_detected(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Adversarial check: secrets leaked in .sh, .ini, or Dockerfile must not evade SCAN_SUFFIXES."""
    fake_secret = "DEPLOY_SECRET_TOKEN_AABBCCDD1122"
    _setup_repo_root(
        monkeypatch,
        tmp_path,
        env_content=f"DEPLOY_API_KEY={fake_secret}\n",
    )
    (tmp_path / "deploy.sh").write_text(f"export DEPLOY_API_KEY={fake_secret}\n", encoding="utf-8")
    (tmp_path / "config.ini").write_text(f"api_key = {fake_secret}\n", encoding="utf-8")
    (tmp_path / "Dockerfile").write_text(f"ENV DEPLOY_API_KEY={fake_secret}\n", encoding="utf-8")

    errors = gate.scan_secrets()
    assert any("deploy.sh" in e for e in errors), "Secret in deploy.sh bypassed scan_secrets()"
    assert any("config.ini" in e for e in errors), "Secret in config.ini bypassed scan_secrets()"
    assert any("Dockerfile" in e for e in errors), "Secret in Dockerfile bypassed scan_secrets()"


def test_gitignore_negation_reexposing_env_rejected(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Adversarial check: !.env after .env in .gitignore un-ignores .env and must fail REQ-FH-012."""
    _setup_repo_root(
        monkeypatch,
        tmp_path,
        gitignore_content=".env\n!.env\n",
    )
    errors = gate.scan_secrets()
    assert any("REQ-FH-012" in e and ".env" in e for e in errors), (
        "Negated '!.env' in .gitignore bypassed REQ-FH-012 check"
    )
