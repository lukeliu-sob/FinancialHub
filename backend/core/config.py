"""Environment-driven settings for FinancialHub (never logs or exposes secrets)."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv


def _as_bool(val: str | None, default: bool = False) -> bool:
    if val is None:
        return default
    return val.strip().lower() in {"1", "true", "yes", "on"}


# REQ-FH-040: sources whose article pages are fetched for full text; every T1_OFFICIAL and
# T2_MEDIA source by default (owner decision 2026-12-18), T3_SOCIAL sources are left out.
DEFAULT_ARTICLE_TEXT_SOURCES: tuple[str, ...] = (
    "fed_press_rss",
    "ecb_press_rss",
    "bis_press_rss",
    "cnbc_markets_rss",
    "marketwatch_top_rss",
    "wsj_markets_rss",
    "ft_markets_rss",
    "investinglive_rss",
    "scmp_business_rss",
    "sina_7x24",
    "eodhd_news",
)


def _as_csv_tuple(val: str | None, default: tuple[str, ...]) -> tuple[str, ...]:
    if val is None or not val.strip():
        return default
    return tuple(part.strip() for part in val.split(",") if part.strip())


@dataclass(frozen=True)
class Settings:
    database_url: str = "sqlite+aiosqlite:///./data/financialhub.db"
    eodhd_api_key: str = ""
    sec_edgar_user_agent: str = "FinancialHub research@financialhub.local"
    fred_api_key: str = ""
    zhihu_access_secret: str = ""
    llm_enabled: bool = False
    llm_base_url: str = "http://localhost:11434/v1"
    llm_api_key: str = "ollama"
    llm_model: str = "qwen2.5:7b"
    llm_timeout_seconds: float = 30.0
    auth_enabled: bool = False
    auth_secret: str = ""
    trust_proxy_headers: bool = False
    article_text_sources: tuple[str, ...] = DEFAULT_ARTICLE_TEXT_SOURCES

    def __repr__(self) -> str:
        return (
            f"Settings(database_url={self.database_url!r}, "
            f"eodhd_configured={bool(self.eodhd_api_key)}, "
            f"fred_configured={bool(self.fred_api_key)}, "
            f"zhihu_configured={bool(self.zhihu_access_secret)}, "
            f"llm_enabled={self.llm_enabled}, auth_enabled={self.auth_enabled})"
        )

    @classmethod
    def from_env(cls, env_file: Path | str | None = None) -> "Settings":
        if env_file is not None:
            load_dotenv(env_file, override=False)
        else:
            load_dotenv(override=False)

        return cls(
            database_url=os.getenv("DATABASE_URL", "sqlite+aiosqlite:///./data/financialhub.db"),
            eodhd_api_key=os.getenv("EODHD_API_KEY", "").strip(),
            sec_edgar_user_agent=os.getenv(
                "SEC_EDGAR_USER_AGENT", "FinancialHub research@financialhub.local"
            ).strip(),
            fred_api_key=os.getenv("FRED_API_KEY", "").strip(),
            zhihu_access_secret=os.getenv("ZHIHU_ACCESS_SECRET", "").strip(),
            llm_enabled=_as_bool(os.getenv("LLM_ENABLED"), default=False),
            llm_base_url=os.getenv("LLM_BASE_URL", "http://localhost:11434/v1").strip(),
            llm_api_key=os.getenv("LLM_API_KEY", "ollama").strip(),
            llm_model=os.getenv("LLM_MODEL", "qwen2.5:7b").strip(),
            llm_timeout_seconds=float(os.getenv("LLM_TIMEOUT_SECONDS", "30")),
            auth_enabled=_as_bool(os.getenv("AUTH_ENABLED"), default=False),
            auth_secret=os.getenv("AUTH_SECRET", "").strip(),
            trust_proxy_headers=_as_bool(os.getenv("TRUST_PROXY_HEADERS"), default=False),
            article_text_sources=_as_csv_tuple(os.getenv("ARTICLE_TEXT_SOURCES"), DEFAULT_ARTICLE_TEXT_SOURCES),
        )
