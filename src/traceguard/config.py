from __future__ import annotations

import os
import re
from pathlib import Path, PureWindowsPath
from typing import Final
from urllib.parse import urlsplit

from dotenv.parser import parse_stream
from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    SecretStr,
    ValidationError,
    ValidationInfo,
    field_validator,
)

SCRUB_MAX_DEPTH: Final[int] = 12
MAX_CONTAINER_ITEMS: Final[int] = 1_000
MAX_TEXT_CHARACTERS: Final[int] = 20_000
MAX_API_BODY_BYTES: Final[int] = 2 * 1024 * 1024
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

_LOOPBACK_HOSTS: Final[frozenset[str]] = frozenset({"127.0.0.1", "localhost", "::1"})
_ENV_FIELDS: Final[dict[str, str]] = {
    "TRACEGUARD_DB_PATH": "db_path",
    "TRACEGUARD_HOST": "host",
    "TRACEGUARD_PORT": "port",
    "TRACEGUARD_CORS_ORIGINS": "cors_origins",
    "TRACEGUARD_UI_DIST": "ui_dist",
    "TRACEGUARD_ALLOW_REMOTE_JUDGE": "allow_remote_judge",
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


def _loopback_url(value: str, *, allow_trailing_slash: bool = False) -> str:
    try:
        if any(char.isspace() or ord(char) < 32 for char in value):
            raise ValueError
        if any(char in value for char in ("\\", "%", "?", "#", "@")):
            raise ValueError
        parts = urlsplit(value)
        if parts.scheme != "http" or parts.hostname not in _LOOPBACK_HOSTS:
            raise ValueError
        if parts.path not in (("", "/") if allow_trailing_slash else ("",)):
            raise ValueError
        if parts.netloc.endswith(":") or (parts.port is not None and parts.port < 1):
            raise ValueError
        host = f"[{parts.hostname}]" if parts.hostname == "::1" else parts.hostname
        port = f":{parts.port}" if parts.port is not None else ""
        canonical = f"http://{host}{port}"
        if value != canonical and not (allow_trailing_slash and value == canonical + "/"):
            raise ValueError
        return canonical
    except ValueError:
        raise ValueError("expected an exact loopback HTTP origin with a valid port") from None


class Settings(BaseModel):
    model_config = ConfigDict(
        frozen=True, extra="forbid", strict=True, validate_default=True, hide_input_in_errors=True
    )

    db_path: Path = Field(default_factory=_default_db_path)
    host: str = "127.0.0.1"
    port: int = Field(default=8765, ge=1, le=65535)
    cors_origins: tuple[str, ...] = ()
    ui_dist: Path = Field(default_factory=_default_ui_dist)
    allow_remote_judge: bool = False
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

    @field_validator("host")
    @classmethod
    def validate_host(cls, value: str) -> str:
        if value not in _LOOPBACK_HOSTS:
            raise ValueError("host must be loopback")
        return value

    @field_validator("port", mode="before")
    @classmethod
    def validate_port(cls, value: object) -> int:
        if isinstance(value, str) and re.fullmatch(r"[0-9]+", value.strip()):
            return int(value.strip())
        if type(value) is int:
            return value
        raise ValueError("port must be an integer between 1 and 65535")

    @field_validator("allow_remote_judge", mode="before")
    @classmethod
    def validate_remote_opt_in(cls, value: object) -> bool:
        if isinstance(value, bool):
            return value
        if isinstance(value, str):
            normalized = value.strip().lower()
            if normalized in {"true", "false"}:
                return normalized == "true"
        raise ValueError("remote judging must be true or false")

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

    @field_validator("ollama_model", "target")
    @classmethod
    def validate_optional_text(cls, value: str) -> str:
        return value.strip()

    @field_validator("ollama_url")
    @classmethod
    def validate_ollama_url(cls, value: str) -> str:
        return _loopback_url(value, allow_trailing_slash=True)

    @field_validator("cors_origins", mode="before")
    @classmethod
    def validate_origins(cls, value: object) -> tuple[str, ...]:
        if isinstance(value, str):
            return tuple(value.split(",")) if value.strip() else ()
        if isinstance(value, (list, tuple)) and all(isinstance(item, str) for item in value):
            return tuple(value)
        raise ValueError("origins must be comma-separated text or a sequence of origins")

    @field_validator("cors_origins")
    @classmethod
    def resolve_origins(cls, value: tuple[str, ...], info: ValidationInfo) -> tuple[str, ...]:
        if not value:
            port = info.data.get("port")
            if not isinstance(port, int):
                # Port validation already prevents constructing the model.
                return ()
            return tuple(
                dict.fromkeys(
                    f"http://{host}:{origin_port}"
                    for origin_port in (port, 5173)
                    for host in ("127.0.0.1", "localhost", "[::1]")
                )
            )
        return tuple(dict.fromkeys(_loopback_url(origin.strip()) for origin in value))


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
    values: dict[str, object] = {}
    for variable, field in _ENV_FIELDS.items():
        if variable in os.environ:
            values[field] = os.environ[variable]
        elif variable in file_values:
            values[field] = file_values[variable]
    try:
        return Settings.model_validate(values)
    except ValidationError as error:
        fields = sorted({str(item["loc"][0]) for item in error.errors(include_input=False)})
        raise SettingsError("Invalid settings: " + ", ".join(fields)) from None
