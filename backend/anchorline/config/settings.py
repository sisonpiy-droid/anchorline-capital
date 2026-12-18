"""Runtime settings with non-negotiable PAPER-ONLY safety assertions."""

from __future__ import annotations

from datetime import date
from functools import lru_cache
from urllib.parse import urlparse

from pydantic import Field, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

ALLOWED_PAPER_HOSTS = frozenset({"paper-api.alpaca.markets"})
FORBIDDEN_LIVE_HOSTS = frozenset({"api.alpaca.markets", "broker-api.alpaca.markets"})


class PaperTradingViolationError(RuntimeError):
    """Raised whenever any configuration attempts to touch a live trading account."""


class Settings(BaseSettings):
    """Application runtime configuration loaded from environment variables."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
    )

    # Mode — PAPER or SIMULATION only; LIVE is structurally impossible.
    anchorline_mode: str = Field(default="PAPER")
    anchorline_env: str = Field(default="development")

    # Persistence
    database_url: str = Field(default="sqlite:///./anchorline_dev.db")

    # Alpaca Paper Trading API
    alpaca_api_key: str = Field(default="")
    alpaca_secret_key: str = Field(default="")
    alpaca_base_url: str = Field(default="https://paper-api.alpaca.markets")
    alpaca_data_url: str = Field(default="https://data.alpaca.markets")

    # LLM providers (optional; deterministic heuristic fallback runs when unset)
    openrouter_api_key: str = Field(default="")
    openrouter_api_keys: str = Field(default="")  # extra keys, comma-separated; tried in turn after openrouter_api_key
    openrouter_model: str = Field(default="google/gemini-2.5-flash")
    gemini_api_key: str = Field(default="")
    gemini_model: str = Field(default="gemini-3.5-flash")

    # Email Automation
    smtp_host: str = Field(default="smtp.gmail.com")
    smtp_port: int = Field(default=465)
    imap_host: str = Field(default="imap.gmail.com")
    imap_port: int = Field(default=993)
    system_email_address: str = Field(default="")
    system_email_app_password: str = Field(default="")
    karthik_email_address: str = Field(default="squad_1@pg27.mesaschool.co")

    # Supplemental public news feeds
    finnhub_api_key: str = Field(default="")
    sec_user_agent: str = Field(default="AnchorlineCapitalPilot/1.0 (contact@anchorline.local)")

    # Pilot window (America/New_York trading calendar)
    pilot_start_date: date = Field(default=date(2026, 12, 14))
    pilot_end_date: date = Field(default=date(2026, 12, 18))
    pilot_initial_capital_usd: float = Field(default=100_000.00)

    # Security & Cost Tracking
    api_admin_token: str = Field(default="dev-admin-token")
    scheduler_cron_secret: str = Field(default="dev-cron-secret")
    daily_infra_fixed_cost_usd: float = Field(default=0.15)

    @field_validator("anchorline_mode")
    @classmethod
    def validate_mode(cls, value: str) -> str:
        normalized = value.strip().upper()
        if normalized not in {"PAPER", "SIMULATION"}:
            raise PaperTradingViolationError(
                f"ANCHORLINE_MODE='{value}' is forbidden. Only 'PAPER' or 'SIMULATION' is allowed."
            )
        return normalized

    @field_validator("alpaca_base_url")
    @classmethod
    def validate_paper_url(cls, value: str) -> str:
        cleaned = value.strip().rstrip("/")
        parsed = urlparse(cleaned)
        host = (parsed.hostname or "").lower()
        if parsed.scheme != "https" or host in FORBIDDEN_LIVE_HOSTS or host not in ALLOWED_PAPER_HOSTS:
            raise PaperTradingViolationError(
                f"ALPACA_BASE_URL='{value}' is rejected. Anchorline strictly enforces "
                f"https://paper-api.alpaca.markets (PAPER TRADING ONLY)."
            )
        return cleaned

    @model_validator(mode="after")
    def validate_pilot_window(self) -> Settings:
        if self.pilot_end_date < self.pilot_start_date:
            raise ValueError("PILOT_END_DATE cannot precede PILOT_START_DATE.")
        if self.pilot_initial_capital_usd <= 0:
            raise ValueError("PILOT_INITIAL_CAPITAL_USD must be positive.")
        return self

    @property
    def alpaca_configured(self) -> bool:
        return bool(self.alpaca_api_key.strip() and self.alpaca_secret_key.strip())

    @property
    def email_configured(self) -> bool:
        return bool(self.system_email_address.strip() and self.system_email_app_password.strip())

    @property
    def llm_configured(self) -> bool:
        return bool(self.openrouter_api_key.strip() or self.openrouter_api_keys.strip() or self.gemini_api_key.strip())


def assert_paper_trading_only(base_url: str, account_number: str | None = None) -> None:
    """Runtime guard called before EVERY Alpaca broker API request."""
    parsed = urlparse(base_url.strip().rstrip("/"))
    host = (parsed.hostname or "").lower()
    if parsed.scheme != "https" or host not in ALLOWED_PAPER_HOSTS:
        raise PaperTradingViolationError(
            f"Blocked non-paper broker endpoint '{base_url}'. Live trading is permanently disabled."
        )
    if account_number is not None and not account_number.upper().startswith("PA"):
        raise PaperTradingViolationError(
            f"Blocked Alpaca account '{account_number}': paper accounts carry a 'PA' prefix. "
            "Refusing to place orders on a non-paper account."
        )


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()
