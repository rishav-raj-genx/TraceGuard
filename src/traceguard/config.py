from __future__ import annotations

import ipaddress
import os
import re
from pathlib import Path, PureWindowsPath
from typing import Final, Self
from urllib.parse import urlsplit

from dotenv.parser import parse_stream
from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    SecretStr,
    ValidationError,
    field_validator,
    model_validator,
)

SCRUB_MAX_DEPTH: Final[int] = 12
MAX_CONTAINER_ITEMS: Final[int] = 1_000
MAX_TEXT_CHARACTERS: Final[int] = 20_000
MAX_API_BODY_BYTES: Final[int] = 2 * 1024 * 1024
MAX_GUARD_BODY_BYTES: Final[int] = 256 * 1024
MAX_JSONL_LINE_BYTES: Final[int] = 1024 * 1024
MAX_INGEST_TRACES: Final[int] = 100
MAX_TRACE_SPANS: Final[int] = 1_000
DEFAULT_PAGE_SIZE: Final[int] = 50
MAX_PAGE_SIZE: Final[int] = 200
MAX_JUDGE_SPAN_CHARACTERS: Final[int] = 2_000
MAX_JUDGE_SPANS: Final[int] = 20
MAX_JUDGE_EVIDENCE_CHARACTERS: Final[int] = 30_000
MAX_JUDGE_REQUEST_CHARACTERS: Final[int] = 40_000
PROVIDER_TIMEOUT_SECONDS: Final[float] = 10.0
JUDGE_TIMEOUT_SECONDS: Final[float] = 30.0
MAX_CALLS_PER_PROVIDER: Final[int] = 1
SDK_MAX_RETRIES: Final[int] = 0
OLLAMA_FOLLOW_REDIRECTS: Final[bool] = False
MAX_RATE_LIMIT_BUCKETS: Final[int] = 4_096
MUTATION_RATE_LIMIT: Final[int] = 60
MUTATION_RATE_WINDOW_SECONDS: Final[float] = 60.0
VERIFY_RATE_LIMIT: Final[int] = 6
VERIFY_RATE_WINDOW_SECONDS: Final[float] = 60.0
PUBLIC_AUDIT_CAPACITY: Final[int] = 2_000

_LOOPBACK_HOSTS: Final[frozenset[str]] = frozenset({"127.0.0.1", "localhost", "::1"})
_PUBLIC_BIND_HOSTS: Final[frozenset[str]] = _LOOPBACK_HOSTS | frozenset({"0.0.0.0", "::"})
_ENV_FIELDS: Final[dict[str, str]] = {
    "TRACEGUARD_DB_PATH": "db_path",
    "TRACEGUARD_UI_DIST": "ui_dist",
    "TRACEGUARD_PUBLIC_DEMO": "public_demo",
    "TRACEGUARD_ALLOW_LIVE_JUDGE": "allow_live_judge",
    "TRACEGUARD_ALLOW_REMOTE_JUDGE": "allow_remote_judge",
    "TRACEGUARD_TRUSTED_PROXY_IPS": "trusted_proxy_ips",
    "RENDER_EXTERNAL_URL": "render_external_url",
    "GEMINI_API_KEY": "gemini_api_key",
    "GROQ_API_KEY": "groq_api_key",
    "TRACEGUARD_GEMINI_MODEL": "gemini_model",
    "TRACEGUARD_GROQ_MODEL": "groq_model",
    "TRACEGUARD_OLLAMA_URL": "ollama_url",
    "TRACEGUARD_OLLAMA_MODEL": "ollama_model",
    "TRACEGUARD_TARGET": "target",
}


class SettingsError(ValueError):
    """A configuration failure whose message contains no supplied values."""


def _default_db_path() -> Path:
    return Path.home() / ".traceguard" / "traceguard.db"


def _default_ui_dist() -> Path:
    return Path(__file__).resolve().parents[2] / "ui" / "dist"


def _resolve_path(value: object, default: Path) -> Path:
    if value is None or value == "":
        path = default
    elif isinstance(value, (str, Path)):
        # Interpret relative Windows separators, but never reinterpret a foreign drive as POSIX.
        if os.name != "nt" and (PureWindowsPath(value).drive or str(value).startswith("\\")):
            raise ValueError("Windows absolute paths require Windows")
        path = Path(str(value).replace("\\", "/"))
    else:
        raise ValueError("expected a filesystem path")
    try:
        if "\x00" in str(path):
            raise ValueError("invalid filesystem path")
        return path.expanduser().resolve()
    except (OSError, RuntimeError, ValueError):
        raise ValueError("invalid filesystem path") from None


def _exact_origin(
    value: str,
    *,
    allow_https: bool = False,
    require_https: bool = False,
    allow_trailing_slash: bool = False,
) -> str:
    try:
        if not value or value.lower() == "null":
            raise ValueError
        if any(char.isspace() or ord(char) < 32 for char in value):
            raise ValueError
        if any(char in value for char in ("\\", "%", "?", "#", "@", "*")):
            raise ValueError
        parts = urlsplit(value)
        if require_https:
            if parts.scheme != "https":
                raise ValueError
        elif parts.scheme == "http":
            if parts.hostname not in _LOOPBACK_HOSTS:
                raise ValueError
        elif parts.scheme == "https":
            if not allow_https:
                raise ValueError
        else:
            raise ValueError
        if not parts.hostname or parts.hostname == "null":
            raise ValueError
        if parts.path not in (("", "/") if allow_trailing_slash else ("",)):
            raise ValueError
        if parts.query or parts.fragment:
            raise ValueError
        if parts.netloc.endswith(":") or (parts.port is not None and not 1 <= parts.port <= 65535):
            raise ValueError
        host = f"[{parts.hostname}]" if ":" in parts.hostname else parts.hostname
        port = f":{parts.port}" if parts.port is not None else ""
        canonical = f"{parts.scheme}://{host}{port}"
        if value != canonical and not (allow_trailing_slash and value == canonical + "/"):
            raise ValueError
        return canonical
    except ValueError:
        raise ValueError("expected an exact HTTP/HTTPS origin with a valid port") from None


def _loopback_url(value: str, *, allow_trailing_slash: bool = False) -> str:
    return _exact_origin(
        value, allow_https=False, require_https=False, allow_trailing_slash=allow_trailing_slash
    )


def _default_loopback_origins(port: int) -> tuple[str, ...]:
    return tuple(
        dict.fromkeys(
            f"http://{host}:{origin_port}"
            for origin_port in (port, 5173)
            for host in ("127.0.0.1", "localhost", "[::1]")
        )
    )


def _parse_strict_bool(value: object) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        normalized = value.strip().lower()
        if normalized in {"true", "false"}:
            return normalized == "true"
    raise ValueError("boolean setting must be true or false")


def _parse_origin_sequence(value: object) -> tuple[str, ...]:
    if isinstance(value, str):
        if not value.strip():
            return ()
        return tuple(item.strip() for item in value.split(","))
    if isinstance(value, (list, tuple)) and all(isinstance(item, str) for item in value):
        return tuple(item.strip() for item in value)
    raise ValueError("origins must be comma-separated text or a sequence of origins")


class Settings(BaseModel):
    model_config = ConfigDict(
        frozen=True, extra="forbid", strict=True, validate_default=True, hide_input_in_errors=True
    )

    db_path: Path = Field(default_factory=_default_db_path)
    host: str = "127.0.0.1"
    port: int = Field(default=8765, ge=1, le=65535)
    cors_origins: tuple[str, ...] = ()
    allowed_origins: tuple[str, ...] = ()
    ui_dist: Path = Field(default_factory=_default_ui_dist)
    public_demo: bool = False
    allow_live_judge: bool = False
    allow_remote_judge: bool = False
    trusted_proxy_ips: tuple[str, ...] = ()
    render_external_url: str = ""
    gemini_api_key: SecretStr = Field(
        default_factory=lambda: SecretStr(""), repr=False, exclude=True
    )
    groq_api_key: SecretStr = Field(default_factory=lambda: SecretStr(""), repr=False, exclude=True)
    gemini_model: str = "gemini-2.5-flash"
    groq_model: str = "llama-3.3-70b-versatile"
    ollama_url: str = "http://localhost:11434"
    ollama_model: str = ""
    target: str = ""

    @field_validator("db_path", mode="plain", json_schema_input_type=str | None)
    @classmethod
    def validate_db_path(cls, value: object) -> Path:
        return _resolve_path(value, _default_db_path())

    @field_validator("ui_dist", mode="plain", json_schema_input_type=str | None)
    @classmethod
    def validate_ui_dist(cls, value: object) -> Path:
        return _resolve_path(value, _default_ui_dist())

    @field_validator("port", mode="before")
    @classmethod
    def validate_port(cls, value: object) -> int:
        if isinstance(value, str) and re.fullmatch(r"[0-9]+", value.strip()):
            return int(value.strip())
        if type(value) is int:
            return value
        raise ValueError("port must be an integer between 1 and 65535")

    @field_validator("public_demo", "allow_live_judge", "allow_remote_judge", mode="before")
    @classmethod
    def validate_bool_flag(cls, value: object) -> bool:
        return _parse_strict_bool(value)

    @field_validator("gemini_api_key", "groq_api_key", mode="plain", json_schema_input_type=str)
    @classmethod
    def validate_secret(cls, value: object) -> SecretStr:
        if isinstance(value, SecretStr):
            return value
        if isinstance(value, str):
            return SecretStr(value)
        raise ValueError("API key must be text")

    @field_validator("gemini_model", "groq_model")
    @classmethod
    def validate_remote_model(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("model must not be empty")
        return value.strip()

    @field_validator("ollama_model", "target", "render_external_url")
    @classmethod
    def validate_optional_text(cls, value: str) -> str:
        return value.strip()

    @field_validator("ollama_url")
    @classmethod
    def validate_ollama_url(cls, value: str) -> str:
        return _loopback_url(value, allow_trailing_slash=True)

    @field_validator("cors_origins", "allowed_origins", mode="before")
    @classmethod
    def validate_origins_input(cls, value: object) -> tuple[str, ...]:
        return _parse_origin_sequence(value)

    @field_validator("trusted_proxy_ips", mode="before")
    @classmethod
    def validate_trusted_proxies(cls, value: object) -> tuple[str, ...]:
        items = _parse_origin_sequence(value)
        normalized: list[str] = []
        for item in items:
            if not item or item == "*":
                raise ValueError("trusted proxy entry must be an explicit IP or CIDR")
            try:
                network = ipaddress.ip_network(item, strict=False)
            except ValueError:
                raise ValueError("trusted proxy entry must be a valid IP or CIDR") from None
            if network.prefixlen == 0 or network.is_unspecified:
                raise ValueError("catch-all or unspecified proxy ranges are forbidden")
            normalized.append(str(network))
        return tuple(dict.fromkeys(normalized))

    @model_validator(mode="after")
    def validate_mode_combinations(self) -> Self:
        allowed_hosts = _PUBLIC_BIND_HOSTS if self.public_demo else _LOOPBACK_HOSTS
        if self.host not in allowed_hosts:
            raise ValueError("host is not allowed for the active mode")
        if self.public_demo and (
            "db_path" not in self.model_fields_set or self.db_path == _default_db_path()
        ):
            raise ValueError("public_demo requires an explicit non-default db_path")

        if self.allowed_origins:
            validated_allowed = tuple(
                dict.fromkeys(
                    _exact_origin(origin, allow_https=self.public_demo)
                    for origin in self.allowed_origins
                )
            )
            object.__setattr__(self, "allowed_origins", validated_allowed)
            object.__setattr__(self, "cors_origins", validated_allowed)
        elif self.cors_origins:
            validated_cors = tuple(
                dict.fromkeys(
                    _exact_origin(origin, allow_https=self.public_demo)
                    for origin in self.cors_origins
                )
            )
            object.__setattr__(self, "cors_origins", validated_cors)
        elif self.public_demo and self.render_external_url:
            render_origin = _exact_origin(
                self.render_external_url, allow_https=True, require_https=True
            )
            resolved = tuple(
                dict.fromkeys((render_origin, *_default_loopback_origins(self.port)))
            )
            object.__setattr__(self, "cors_origins", resolved)
        else:
            object.__setattr__(self, "cors_origins", _default_loopback_origins(self.port))
        return self


def _read_env_file(path: Path) -> dict[str, str]:
    values: dict[str, str] = {}
    try:
        with path.open(encoding="utf-8-sig") as stream:
            for binding in parse_stream(stream):
                if binding.error:
                    raise SettingsError("Malformed dotenv entry")
                if binding.key is None:
                    continue
                if (
                    not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", binding.key)
                    or binding.value is None
                    or binding.key in values
                ):
                    raise SettingsError("Malformed or duplicate dotenv assignment")
                values[binding.key] = binding.value
    except (OSError, UnicodeError):
        raise SettingsError("Cannot read the requested dotenv file") from None
    return values


def load_settings(env_file: Path | None = None) -> Settings:
    file_values = _read_env_file(env_file) if env_file is not None else {}

    def raw(variable: str) -> str | None:
        if variable in os.environ:
            return os.environ[variable]
        return file_values.get(variable)

    values: dict[str, object] = {}
    for variable, field in _ENV_FIELDS.items():
        val = raw(variable)
        if val is not None:
            if field == "db_path" and val.strip() == "":
                continue
            values[field] = val

    # TRACEGUARD_HOST > HOST > default 127.0.0.1
    tg_host = raw("TRACEGUARD_HOST")
    alias_host = raw("HOST")
    if tg_host is not None and tg_host.strip() != "":
        values["host"] = tg_host.strip()
    elif alias_host is not None and alias_host.strip() != "":
        values["host"] = alias_host.strip()

    # explicit nonempty PORT > TRACEGUARD_PORT > default 8765
    alias_port = raw("PORT")
    tg_port = raw("TRACEGUARD_PORT")
    if alias_port is not None and alias_port.strip() != "":
        values["port"] = alias_port
    elif tg_port is not None and tg_port.strip() != "":
        values["port"] = tg_port

    # TRACEGUARD_ALLOWED_ORIGINS > TRACEGUARD_CORS_ORIGINS
    allowed_origins = raw("TRACEGUARD_ALLOWED_ORIGINS")
    cors_origins = raw("TRACEGUARD_CORS_ORIGINS")
    if allowed_origins is not None and allowed_origins.strip() != "":
        values["allowed_origins"] = allowed_origins
    if cors_origins is not None and cors_origins.strip() != "":
        values["cors_origins"] = cors_origins

    try:
        return Settings.model_validate(values)
    except ValidationError as error:
        fields = sorted({
            str(item["loc"][0]) if item["loc"] else "settings"
            for item in error.errors(include_input=False)
        })
        raise SettingsError("Invalid settings: " + ", ".join(fields)) from None
