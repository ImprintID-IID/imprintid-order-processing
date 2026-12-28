"""Settings, read from environment variables that start with IOP_.

Secrets have no defaults. A missing secret stops the application at start-up.
"""

import base64
from functools import lru_cache
from pathlib import Path
from typing import Literal
from zoneinfo import ZoneInfo

from pydantic import SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="IOP_", env_file=".env", extra="ignore", env_ignore_empty=True)

    environment: Literal["development", "test", "production"] = "production"
    database_url: SecretStr
    secret_key: SecretStr
    mfa_encryption_key: SecretStr
    allowed_origins: list[str] = ["http://localhost:5173"]
    cookie_secure: bool = True
    business_timezone: str = "America/New_York"
    log_level: str = "INFO"

    # Accounts and sessions
    password_min_length: int = 12
    temporary_password_hours: int = 24
    lock_threshold: int = 5
    lock_minutes: int = 15
    # The office shares one public address, so this is deliberately high.
    ip_failure_limit: int = 60
    session_idle_minutes: int = 30
    session_max_hours: int = 12
    sign_in_step_minutes: int = 15
    max_sessions_per_user: int = 2
    requests_per_minute: int = 300

    # Documents
    storage_path: Path = Path("var/documents")
    max_files_per_batch: int = 50
    max_file_mb: int = 25
    max_unsubmitted_files: int = 200  # per person; unused uploads are removed after a day
    malware_scanner: str = ""  # address of ClamAV, such as "clamav:3310"

    # Processing
    worker_concurrency: int = 8
    job_lease_seconds: int = 300
    retry_delays_seconds: list[int] = [15, 60, 180, 300, 360]

    # Outside services. All are off until they are set up here.
    # Business Central: made-up records, or a Sandbox. There is deliberately no option for production.
    business_central_mode: Literal["simulated", "sandbox"] = "simulated"
    business_central_concurrency: int = 4
    bc_environment: str = ""
    bc_company: str = ""
    # Item category code to vendor category, such as {"TEES": "IID"}
    bc_vendor_by_category: dict[str, Literal["IID", "USPP", "XBRANDS", "China", "Mango"]] = {}

    # The application's own identity in Microsoft Entra ID, for Business Central and Power Automate
    entra_tenant_id: str = ""
    entra_client_id: str = ""
    entra_client_secret: SecretStr | None = None

    # Azure Document Intelligence. The free plan (F0) and the paid one (S0) have different limits.
    ocr_mode: Literal["off", "azure_free", "azure_standard"] = "off"
    ocr_endpoint: str = ""
    ocr_key: SecretStr | None = None

    # A language model on Azure OpenAI. This is a paid service.
    ai_mode: Literal["off", "azure_openai"] = "off"
    ai_endpoint: str = ""
    ai_key: SecretStr | None = None
    ai_deployment: str = ""

    # The address of a flow that starts with "When an HTTP request is received"
    power_automate_url: SecretStr | None = None
    # "entra" signs in to the flow. "url" relies on the secret in the address alone.
    power_automate_sign_in: Literal["entra", "url"] = "entra"

    @field_validator("secret_key")
    @classmethod
    def _long_secret(cls, value: SecretStr) -> SecretStr:
        if len(value.get_secret_value()) < 32:
            raise ValueError("IOP_SECRET_KEY needs at least 32 characters")
        return value

    @field_validator("mfa_encryption_key")
    @classmethod
    def _aes_key(cls, value: SecretStr) -> SecretStr:
        if len(base64.urlsafe_b64decode(value.get_secret_value())) != 32:
            raise ValueError("IOP_MFA_ENCRYPTION_KEY must be 32 bytes in URL-safe base64")
        return value

    @model_validator(mode="after")
    def _complete_services(self) -> "Settings":
        entra = ("entra_tenant_id", "entra_client_id", "entra_client_secret")
        needed: dict[str, tuple[str, ...]] = {}
        if self.business_central_mode == "sandbox":
            needed["Business Central"] = ("bc_environment", "bc_company", *entra)
        if self.ocr_mode != "off":
            needed["OCR"] = ("ocr_endpoint", "ocr_key")
        if self.ai_mode != "off":
            needed["The AI service"] = ("ai_endpoint", "ai_key", "ai_deployment")
        if self.power_automate_url and self.power_automate_sign_in == "entra":
            needed["Power Automate"] = entra
        for service, names in needed.items():
            if missing := [f"IOP_{n.upper()}" for n in names if not getattr(self, n)]:
                raise ValueError(f"{service} is turned on but not set up: {', '.join(missing)}")
        flow = self.power_automate_url.get_secret_value() if self.power_automate_url else ""
        if any(url and not url.startswith("https://") for url in (self.ocr_endpoint, self.ai_endpoint, flow)):
            raise ValueError("Addresses of outside services must start with https://")
        return self

    @model_validator(mode="after")
    def _production_rules(self) -> "Settings":
        if self.environment == "production":
            if not self.cookie_secure:
                raise ValueError("IOP_COOKIE_SECURE can't be turned off in production")
            if any(not origin.startswith("https://") for origin in self.allowed_origins):
                raise ValueError("IOP_ALLOWED_ORIGINS must use https in production")
            if self.business_central_mode == "simulated":
                raise ValueError("IOP_BUSINESS_CENTRAL_MODE can't be simulated in production")
        return self

    @property
    def tz(self) -> ZoneInfo:
        return ZoneInfo(self.business_timezone)

    @property
    def cookie_name(self) -> str:
        return "__Host-iop_session" if self.cookie_secure else "iop_session"


@lru_cache
def get_settings() -> Settings:
    return Settings()  # type: ignore[call-arg]
