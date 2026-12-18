import re
from ipaddress import IPv6Address
from typing import Annotated, Literal

import httpx2
from pydantic import (
    AnyUrl,
    BaseModel,
    ConfigDict,
    Field,
    TypeAdapter,
    UrlConstraints,
    field_validator,
)
from pydantic_settings import BaseSettings, SettingsConfigDict

from fast_ddd_adapter.observability import TelemetryExporter

_HTTPS_URL = TypeAdapter(
    Annotated[AnyUrl, UrlConstraints(allowed_schemes=["https"], host_required=True)]
)
_DNS_LABEL = re.compile(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?")


def _valid_jwks_url(value: str) -> bool:
    # Both parsers can discard empty userinfo, a trailing port separator or a fragment.
    authority = re.match(r"(?i:https)://([^/?#]+)", value)
    if not authority or "@" in authority[1] or authority[1].endswith(":"):
        return False
    if re.search(r"[\s\\#]", value):
        return False
    parsed = _HTTPS_URL.validate_python(value, strict=True)
    request = httpx2.URL(value)
    if not request.is_absolute_url or request.scheme != "https" or not parsed.host:
        return False
    if parsed.port == 0 or parsed.port != (request.port or 443):
        return False
    host = request.raw_host.decode("ascii")
    if parsed.host.startswith("["):
        return IPv6Address(host) == IPv6Address(parsed.host[1:-1])
    if parsed.host != host:
        return False
    name = host.removesuffix(".")
    return len(name) <= 253 and all(_DNS_LABEL.fullmatch(label) for label in name.split("."))


class JwtSettings(BaseModel):
    """JWT validation. Claim names have no defaults: they depend on the identity provider."""

    model_config = ConfigDict(hide_input_in_errors=True)

    issuer: str
    audience: str
    jwks_url: str
    algorithms: list[str] = Field(default_factory=lambda: ["RS256", "ES256"])
    user_id_claim: str
    organization_id_claim: str
    permissions_claim: str
    permissions_format: Literal["space_separated", "list"]
    leeway_seconds: int = 30
    jwks_cache_seconds: int = 300

    @field_validator("jwks_url")
    @classmethod
    def validate_jwks_url(cls, value: str) -> str:
        try:
            if _valid_jwks_url(value):
                return value
        except (ValueError, httpx2.InvalidURL):
            pass
        raise ValueError("jwks_url must be an absolute HTTPS URL without credentials or a fragment")

    @field_validator("jwks_cache_seconds")
    @classmethod
    def validate_jwks_cache_seconds(cls, seconds: int) -> int:
        if seconds <= 0:
            raise ValueError("jwks_cache_seconds must be positive")
        return seconds


class KernelSettings(BaseSettings):
    """Settings the kernel needs; a service's own settings class inherits from this.

    Nested values come from ``__``-delimited environment variables, e.g. ``JWT__ISSUER``.
    """

    model_config = SettingsConfigDict(
        env_nested_delimiter="__", extra="ignore", hide_input_in_errors=True
    )

    service_name: str
    database_url: str
    rabbitmq_url: str | None = None
    jwt: JwtSettings
    cors_allow_origins: list[str] = Field(default_factory=list[str])
    public_paths: list[str] = Field(
        default_factory=lambda: ["/health/live", "/health/ready", "/docs", "/openapi.json"]
    )
    lock_timeout_ms: int = 5_000
    statement_timeout_ms: int = 30_000
    idle_in_transaction_session_timeout_ms: int = 60_000
    log_level: str = "INFO"
    telemetry_exporter: TelemetryExporter = "none"


def load_settings[S: BaseSettings](settings_class: type[S]) -> S:
    """Read settings from the environment; missing required values fail startup."""
    return settings_class()
