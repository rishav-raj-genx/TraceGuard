from __future__ import annotations

import json
import math
import re
from datetime import date, datetime, timezone
from pathlib import Path, PosixPath, PurePath, PurePosixPath, PureWindowsPath, WindowsPath
from types import GetSetDescriptorType, MemberDescriptorType
from typing import Final
from zoneinfo import ZoneInfo

from pydantic import BaseModel

from traceguard.config import MAX_CONTAINER_ITEMS, MAX_TEXT_CHARACTERS, SCRUB_MAX_DEPTH
from traceguard.models import JsonValue

_REDACTED: Final = "[REDACTED]"
_CIRCULAR: Final = "[CIRCULAR]"
_MAX_DEPTH: Final = "[MAX_DEPTH]"
_TRUNCATED: Final = "[TRUNCATED]"
_UNSUPPORTED: Final = "[UNSUPPORTED]"
_MAX_OUTPUT_NODES: Final = 10_000
_MAX_INTEGER_BITS: Final = 4_096
_MAX_REDACTION_PASSES: Final = 4
_TELEMETRY_KEYS: Final = frozenset({"inputtokens", "outputtokens", "totaltokens", "tokencount"})
_EXACT_SENSITIVE_KEYS: Final = frozenset({
    "ssn",
    "socialsecurity",
    "socialsecuritynumber",
    "pan",
    "pancard",
    "pannumber",
    "aadhaar",
    "aadhaarnumber",
    "uidai",
    "cardnumber",
    "creditcard",
    "creditcardnumber",
    "debitcard",
    "debitcardnumber",
    "cvv",
    "cvc",
})
_SENSITIVE_KEYS: Final = (
    "password",
    "passwd",
    "secret",
    "token",
    "apikey",
    "authorization",
    "credential",
    "cookie",
    "privatekey",
)
_PATH_TYPES: Final = (
    Path,
    PosixPath,
    WindowsPath,
    PurePath,
    PurePosixPath,
    PureWindowsPath,
)
_SURROGATES: Final = re.compile(r"[\ud800-\udfff]")
_KEY_SEPARATORS: Final = re.compile(r"[^a-z0-9]")
_PROVIDER_SECRET: Final = re.compile(
    r"(?:AIza|sk-|gsk_|gh[pousr]_|github_pat_)[A-Za-z0-9_-]{8,}", re.IGNORECASE
)
_BEARER: Final = re.compile(r"\bbearer[ \t]+[A-Za-z0-9._~+/=-]+", re.IGNORECASE)
_ASSIGNMENT: Final = re.compile(
    r"(?<![A-Za-z0-9_.-])(?P<name>[A-Za-z_][A-Za-z0-9_.-]*)[ \t]*=[ \t]*"
)
_ASSIGNMENT_VALUE: Final = re.compile(
    r"""(?P<value>"(?:\\[\s\S]|[^"\\])*(?:"|\\?\Z)"""
    r"|'(?:\\[\s\S]|[^'\\])*(?:'|\\?\Z)|[^\s;]+)",
)
_EMAIL: Final = re.compile(
    r"(?<![A-Za-z0-9.!#$%&'*+/=?^_`{|}~-])"
    r"[A-Za-z0-9.!#$%&'*+/=?^_`{|}~-]{1,64}@"
    r"(?:[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?\.)+[A-Za-z]{2,63}"
    r"(?![A-Za-z0-9_-])"
)
_STRUCTURE: Final = re.compile(
    r"\b[0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}\b"
    r"|\b[0-9]{4}-[0-9]{2}-[0-9]{2}"
    r"(?:[Tt ][0-9]{2}:[0-9]{2}:[0-9]{2}(?:\.[0-9]+)?"
    r"(?:[Zz]|[+-][0-9]{2}:[0-9]{2})?)?"
)
_SSN: Final = re.compile(r"\b[0-9]{3}-[0-9]{2}-[0-9]{4}\b")
_PAN: Final = re.compile(r"\b[A-Z]{5}[0-9]{4}[A-Z]\b")
_CARD: Final = re.compile(
    r"(?<![\w.+-])(?:(?:[0-9]{4}[ -]?){3}[0-9]{4}|[0-9]{4}[ -]?[0-9]{6}[ -]?[0-9]{5})(?![\w.+-])"
)
_AADHAAR: Final = re.compile(r"(?<![\w.+-])[2-9][0-9]{3}(?:[ -]?[0-9]{4}){2}(?![\w.+-])")
_PHONE: Final = re.compile(
    r"(?<![\w.+-])"
    r"(?:\+?[0-9][0-9 ()\t.-]{5,30}[0-9]"
    r"|\([0-9]{2,4}\)[ \t.-]*[0-9][0-9 \t.-]{4,24}[0-9])"
    r"(?![\w.+-])"
)
_MOBILE: Final = re.compile(r"(?<![\w.+-])[6-9](?:[ \t.-]?[0-9]){9}(?![\w.+-])")


def _sensitive_key(key: str) -> bool:
    normalized = _KEY_SEPARATORS.sub("", key.casefold())
    if normalized in _TELEMETRY_KEYS:
        return False
    return normalized in _EXACT_SENSITIVE_KEYS or any(
        part in normalized for part in _SENSITIVE_KEYS
    )


def _redact_assignments(text: str) -> str:
    parts: list[str] = []
    end = 0
    # Scan headers independently so neutral assignments cannot conceal nested secrets.
    for match in _ASSIGNMENT.finditer(text):
        if match.start() < end or not _sensitive_key(match.group("name")):
            continue
        value = _ASSIGNMENT_VALUE.match(text, match.end())
        if value is not None:
            parts.extend((text[end : match.start()], match.group("name"), "=", _REDACTED))
            end = value.end()
    parts.append(text[end:])
    return "".join(parts)


def _redact_phone(match: re.Match[str]) -> str:
    candidate = match.group()
    digits = re.sub(r"[^0-9]", "", candidate)
    if len(digits) > 15:
        mobiles = _MOBILE.sub(_REDACTED, candidate)
        if mobiles != candidate:
            return mobiles
        return candidate if candidate.isascii() and candidate.isdigit() else _REDACTED
    if len(digits) < 7:
        return candidate
    if candidate.startswith("+"):
        return _REDACTED
    if candidate.isascii() and candidate.isdigit():
        return _REDACTED if len(digits) == 10 and digits[0] in "6789" else candidate
    # A single decimal point is a number, not a separated telephone number.
    if re.fullmatch(r"[0-9]+\.[0-9]+", candidate):
        return candidate
    return _REDACTED


def _redact_structured_segment(segment: str) -> str:
    segment = _SSN.sub(_REDACTED, segment)
    segment = _PAN.sub(_REDACTED, segment)
    segment = _CARD.sub(_REDACTED, segment)
    segment = _AADHAAR.sub(_REDACTED, segment)
    return _PHONE.sub(_redact_phone, segment)


def _redact_phones(text: str) -> str:
    parts: list[str] = []
    end = 0
    # Protect complete dates/UUIDs before PII/phone matches can consume their prefix.
    for match in _STRUCTURE.finditer(text):
        parts.extend((_redact_structured_segment(text[end : match.start()]), match.group()))
        end = match.end()
    parts.append(_redact_structured_segment(text[end:]))
    return "".join(parts)


def _redact_once(text: str) -> str:
    text = _redact_assignments(text)
    text = _PROVIDER_SECRET.sub(_REDACTED, text)
    text = _BEARER.sub(_REDACTED, text)
    text = _EMAIL.sub(_REDACTED, text)
    return _redact_phones(text)


def _redact(text: str) -> str:
    # Adjacent quoted/unquoted assignments can expose another match after replacement.
    for _ in range(_MAX_REDACTION_PASSES):
        clean = _redact_once(text)
        if clean == text:
            return clean
        text = clean
    return _REDACTED


def _text(value: str) -> str:
    clean = _redact(_SURROGATES.sub("\ufffd", value))
    if len(clean) <= MAX_TEXT_CHARACTERS:
        return clean
    prefix = clean[: MAX_TEXT_CHARACTERS - len(_TRUNCATED)]
    # Cutting a numeric sequence can create a new phone boundary.
    bounded = _redact(prefix + _TRUNCATED)
    return bounded if len(bounded) <= MAX_TEXT_CHARACTERS else _TRUNCATED


def _class_attribute(value_type: type, name: str) -> object:
    bases = type.__dict__["__mro__"].__get__(value_type)
    for base in bases:
        namespace = type.__dict__["__dict__"].__get__(base)
        if name in namespace:
            return namespace[name]
    return None


def _path_string(value: PurePath) -> str | None:
    # Check representation slots directly across Python 3.11+ layouts; a poisoned
    # Path must not dispatch hooks on injected parts or cached strings.
    try:
        for name in ("_raw_paths", "_parts", "_drv", "_root", "_tail_cached", "_str"):
            descriptor = _class_attribute(type(value), name)
            if type(descriptor) is not MemberDescriptorType:
                continue
            try:
                part = descriptor.__get__(value, type(value))
            except AttributeError:
                continue
            if type(part) is str:
                continue
            if type(part) not in (list, tuple) or len(part) > MAX_CONTAINER_ITEMS:
                return None
            if not all(type(item) is str for item in part):
                return None
        return str(value)
    except (AttributeError, TypeError, ValueError):
        return None


def _object_fields(value: object) -> dict[object, object] | None:
    try:
        descriptor = _class_attribute(type(value), "__dict__")
        if type(descriptor) is not GetSetDescriptorType or descriptor.__name__ != "__dict__":
            return None
        fields = descriptor.__get__(value, type(value))
        if type(fields) is not dict:
            return None
        bases = type.__dict__["__mro__"].__get__(type(value))
        if not any(base is BaseModel for base in bases):
            return fields
        declared = _class_attribute(type(value), "__pydantic_fields__")
        if type(declared) is not dict or len(declared) > MAX_CONTAINER_ITEMS:
            return None
        return {name: fields[name] for name in declared if type(name) is str and name in fields}
    except Exception:
        # C4's inspection boundary: hostile descriptors/metadata cannot leak diagnostics.
        # Never invoke serializers, properties, repr/str, or user iteration protocols.
        return None


def _mapping(
    entries: list[tuple[object, object]], depth: int, limit: int, budget: int, ancestors: set[int]
) -> JsonValue:
    prepared: dict[str, tuple[object, bool]] = {}
    for key, item in entries:
        raw_key = str.__str__(key) if issubclass(type(key), str) else _UNSUPPORTED
        clean_key = _text(raw_key)
        if clean_key in prepared:
            # Colliding sanitized identities collapse to a constant; no raw key survives.
            prepared[clean_key] = (_REDACTED, True)
        else:
            prepared[clean_key] = (item, _sensitive_key(raw_key) or _sensitive_key(clean_key))
    child_budget = (budget - 1) // max(len(prepared), 1)
    if prepared and child_budget < 1:
        return _TRUNCATED
    result: dict[str, JsonValue] = {}
    for key in sorted(prepared):
        item, sensitive = prepared[key]
        result[key] = (
            _REDACTED if sensitive else _walk(item, depth + 1, limit, child_budget, ancestors)
        )
    return result


def _sequence(
    items: list[object], depth: int, limit: int, budget: int, ancestors: set[int], *, ordered: bool
) -> JsonValue:
    child_budget = (budget - 1) // max(len(items), 1)
    if items and child_budget < 1:
        return _TRUNCATED
    result = [_walk(item, depth + 1, limit, child_budget, ancestors) for item in items]
    if not ordered:
        result.sort(key=_canonical_json)
    return result


def _canonical_json(value: JsonValue) -> str:
    return json.dumps(
        value, ensure_ascii=False, allow_nan=False, sort_keys=True, separators=(",", ":")
    )


def _walk(value: object, depth: int, limit: int, budget: int, ancestors: set[int]) -> JsonValue:
    value_type = type(value)
    if value is None or value_type is bool:
        return value
    if issubclass(value_type, str):
        return _text(str.__str__(value))
    if issubclass(value_type, int):
        integer = int.__int__(value)
        return integer if integer.bit_length() <= _MAX_INTEGER_BITS else _UNSUPPORTED
    if issubclass(value_type, float):
        number = float.__float__(value)
        return number if math.isfinite(number) else _UNSUPPORTED
    if value_type is datetime:
        if value.tzinfo is not None and not any(
            type(value.tzinfo) is zone for zone in (timezone, ZoneInfo)
        ):
            return _UNSUPPORTED
        try:
            normalized = value if value.tzinfo is None else value.astimezone(timezone.utc)
            return _text(normalized.isoformat().replace("+00:00", "Z"))
        except (OverflowError, ValueError):
            return _UNSUPPORTED
    if value_type is date:
        return _text(value.isoformat())
    if any(value_type is path_type for path_type in _PATH_TYPES):
        path = _path_string(value)
        return _UNSUPPORTED if path is None else _text(path)
    if issubclass(value_type, (bytes, bytearray, memoryview)):
        return _UNSUPPORTED
    if id(value) in ancestors:
        return _CIRCULAR
    if depth >= limit:
        return _MAX_DEPTH
    ancestors.add(id(value))
    try:
        if issubclass(value_type, dict):
            if dict.__len__(value) > MAX_CONTAINER_ITEMS:
                return _TRUNCATED
            return _mapping(list(dict.items(value)), depth, limit, budget, ancestors)
        if issubclass(value_type, (list, tuple, set, frozenset)):
            if issubclass(value_type, list):
                size, iterator = list.__len__(value), list.__iter__(value)
            elif issubclass(value_type, tuple):
                size, iterator = tuple.__len__(value), tuple.__iter__(value)
            elif issubclass(value_type, set):
                size, iterator = set.__len__(value), set.__iter__(value)
            else:
                size, iterator = frozenset.__len__(value), frozenset.__iter__(value)
            if size > MAX_CONTAINER_ITEMS:
                return _TRUNCATED
            return _sequence(
                list(iterator),
                depth,
                limit,
                budget,
                ancestors,
                ordered=issubclass(value_type, (list, tuple)),
            )
        fields = _object_fields(value)
        if fields is None:
            return _UNSUPPORTED
        if len(fields) > MAX_CONTAINER_ITEMS:
            return _TRUNCATED
        return _mapping(list(fields.items()), depth, limit, budget, ancestors)
    finally:
        ancestors.remove(id(value))


def scrub(value: object, *, max_depth: int = SCRUB_MAX_DEPTH) -> JsonValue:
    """Produce bounded JSON without executing user hooks or changing the input.

    Oversized containers become [TRUNCATED] in full. A 10,000-node budget is
    divided equally among siblings, keeping sets and reordered dictionaries
    deterministic. Depth may be reduced, but cannot exceed the C2 ceiling.
    Nonfinite numbers, integers above 4,096 bits, bytes and unsafe objects
    become [UNSUPPORTED]. Text is fully redacted before retaining a prefix.
    """
    if type(max_depth) is not int or not 0 <= max_depth <= SCRUB_MAX_DEPTH:
        raise ValueError("max_depth must be an integer between 0 and 12")
    return _walk(value, 0, max_depth, _MAX_OUTPUT_NODES, set())
