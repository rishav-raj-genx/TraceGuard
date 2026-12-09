from __future__ import annotations

import copy
import json
import os
import random
import subprocess
import sys
from datetime import date, datetime, timedelta, timezone, tzinfo
from enum import StrEnum
from pathlib import Path, PurePosixPath, PureWindowsPath

import pytest
from pydantic import BaseModel, TypeAdapter, computed_field, model_serializer

from traceguard.config import MAX_CONTAINER_ITEMS, MAX_TEXT_CHARACTERS, SCRUB_MAX_DEPTH
from traceguard.models import JsonValue
from traceguard.scrubber import scrub


def assert_safe(value: object, *, max_depth: int = SCRUB_MAX_DEPTH) -> JsonValue:
    result = scrub(value, max_depth=max_depth)
    assert scrub(result, max_depth=max_depth) == result
    assert TypeAdapter(JsonValue).validate_python(result) == result
    encoded = json.dumps(result, ensure_ascii=False, allow_nan=False, sort_keys=True)
    encoded.encode("utf-8")
    assert json.loads(encoded) == result
    return result


@pytest.mark.parametrize(
    "secret",
    [
        "AIza" + "aB12_-" * 6,
        "aIzA" + "aB12_-" * 6,
        "sk-" + "abcd1234" * 4,
        "SK-" + "abcd1234" * 4,
        "sk-proj-" + "abcd1234_-" * 6,
        "sk-svcacct-" + "abcd1234_-" * 6,
        "gsk_" + "aB12" * 12,
        "GSK_" + "aB12" * 12,
        *[prefix + "aB12_" * 8 for prefix in ("ghp_", "gho_", "ghu_", "ghs_", "ghr_")],
        "github_pat_" + "aB12_" * 16,
        "GITHUB_PAT_" + "aB12_" * 16,
    ],
)
def test_provider_secret_families_are_redacted(secret: str) -> None:
    assert assert_safe(f"before {secret} after") == "before [REDACTED] after"
    assert assert_safe("x" * 100 + secret) == "x" * 100 + "[REDACTED]"


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("Bearer abc.def_123+/==", "[REDACTED]"),
        ("bEaReR\tcredentials", "[REDACTED]"),
        ("Authorization: Bearer opaque", "Authorization: [REDACTED]"),
        ('Authorization: "Bearer opaque"', 'Authorization: "[REDACTED]"'),
        ("GEMINI_API_KEY=anything", "GEMINI_API_KEY=[REDACTED]"),
        ("export Groq_Api_Key = 'one two'", "export Groq_Api_Key=[REDACTED]"),
        ('PASSWORD="one two" trailing', "PASSWORD=[REDACTED] trailing"),
        ("PASSWD=one; SAFE=two", "PASSWD=[REDACTED]; SAFE=two"),
        ("PRIVATE_KEY=opaque", "PRIVATE_KEY=[REDACTED]"),
        ("session.cookie=value", "session.cookie=[REDACTED]"),
        ("SERVICE_CREDENTIAL=value", "SERVICE_CREDENTIAL=[REDACTED]"),
        ('PASSWORD="escaped\\" secret" tail', "PASSWORD=[REDACTED] tail"),
        ('PASSWORD="unterminated secret', "PASSWORD=[REDACTED]"),
        ("SECRET='unterminated secret\nnext line", "SECRET=[REDACTED]"),
        ('PRIVATE_KEY="line one\nline two"\nSAFE=ok', "PRIVATE_KEY=[REDACTED]\nSAFE=ok"),
        ('PASSWORD="one two\\', "PASSWORD=[REDACTED]"),
        ("TOKEN=one,two; SAFE=ok", "TOKEN=[REDACTED]; SAFE=ok"),
        ("TOKEN=one\nSAFE=ok", "TOKEN=[REDACTED]\nSAFE=ok"),
        ("TOKEN=first TOKEN=second", "TOKEN=[REDACTED] TOKEN=[REDACTED]"),
        ("person+tag@example.co.in", "[REDACTED]"),
        ("Contact (first.last@example.org).", "Contact ([REDACTED])."),
        ("+91 98765 43210", "[REDACTED]"),
        ("+919876543210", "[REDACTED]"),
        ("9876543210", "[REDACTED]"),
        ("6123456789", "[REDACTED]"),
        ("+1 (415) 555-2671", "[REDACTED]"),
        ("+44 20 7946 0958", "[REDACTED]"),
        ("(020) 7946 0958", "[REDACTED]"),
        ("020-7946-0958", "[REDACTED]"),
        ("415.555.2671", "[REDACTED]"),
        ("555-2671", "[REDACTED]"),
        ("call +61 2 9374 4000 now", "call [REDACTED] now"),
    ],
)
def test_text_redaction_and_assignment_boundaries(text: str, expected: str) -> None:
    assert assert_safe(text) == expected


@pytest.mark.parametrize(
    "text",
    [
        "NORMAL=PASSWORD=leak-canary",
        'metadata="PASSWORD=leak-canary"',
        "metadata='TOKEN=leak-canary'",
        "NORMAL=NORMAL=PRIVATE_KEY=leak-canary",
        "input_tokens=SERVICE_CREDENTIAL=leak-canary",
        "SAFE=\"nested TOKEN='leak-canary' tail\"",
        pytest.param("NORMAL=" * 10_000 + "PASSWORD=leak-canary", id="deep-neutral-wrappers"),
    ],
)
def test_neutral_assignments_do_not_hide_sensitive_assignments(text: str) -> None:
    result = assert_safe(text)
    assert isinstance(result, str)
    assert "leak-canary" not in result
    assert len(result) <= MAX_TEXT_CHARACTERS


@pytest.mark.parametrize(
    "text",
    [
        "9876543210 9123456789",
        "98765 43210 91234 56789",
        "987-654-3210 912-345-6789",
        "987.654.3210 912.345.6789",
    ],
)
def test_adjacent_mobile_numbers_cannot_hide_in_an_overlong_phone_match(text: str) -> None:
    assert assert_safe(text) == "[REDACTED] [REDACTED]"


@pytest.mark.parametrize(
    "text",
    [
        "020-7946-0958 415-555-2671",
        "+44 20 7946 0958 020 7946 0958",
        "020 7946 0958 415 555 2671",
    ],
)
def test_adjacent_generic_phones_do_not_escape_overlong_matches(text: str) -> None:
    assert assert_safe(text) == "[REDACTED]"


@pytest.mark.parametrize(
    "structure",
    [
        "2026-12-06",
        "2026-12-06T14:12:25.123456+05:30",
        "12345678-1234-1234-1234-123456789012",
    ],
)
def test_phone_redaction_preserves_adjacent_dates_and_uuids(structure: str) -> None:
    text = f"020-7946-0958 {structure} 415-555-2671"
    assert assert_safe(text) == f"[REDACTED] {structure} [REDACTED]"


@pytest.mark.parametrize(
    "text",
    [
        "2026-12-06",
        "2026-12-06T14:12:25Z",
        "2026-12-06T14:12:25.123456+05:30",
        "12345678-1234-4234-8234-123456789abc",
        "12345678-1234-1234-1234-123456789012",
        "0123456789abcdef0123456789abcdef",
        "a" * 64,
        "123",
        "123456",
        "1700000000",
        "12345678901234567890",
        "12.3456789",
        "-9876543210",
        "v9876543210x",
        "sk-short",
        "ghp_short",
        "AIza-short",
        "bearer",
        "bearer\nnot-a-credential",
        "bearercat abc",
        "notbearer abc",
        "SAFE=value; NORMAL=123",
        "input_tokens=987654321",
        "not-an-email@localhost",
        "雪 ❄️ hello",
        "[REDACTED]",
        "[CIRCULAR]",
        "[MAX_DEPTH]",
        "[TRUNCATED]",
        "[UNSUPPORTED]",
        "PASSWORD=[REDACTED]",
        "Bearer [REDACTED]",
    ],
)
def test_negative_text_fixtures_and_existing_markers(text: str) -> None:
    assert assert_safe(text) == text


@pytest.mark.parametrize(
    "key",
    [
        "PASSWORD",
        "user-password",
        "user.passwd",
        "client.SECRET.value",
        "access-token",
        "API_KEY",
        "aPi--KeY",
        "api.key",
        "api key",
        "xApiKeyValue",
        "Authorization",
        "SERVICE_CREDENTIALS",
        "set-cookie",
        "PRIVATE_KEY",
        "private key",
        "authToken",
        "tokens",
        "input_tokens_backup",
        "output_tokens_total",
        "my_token_count",
    ],
)
@pytest.mark.parametrize("value", ["plain", 123, None, ["one"], {"nested": "value"}])
def test_sensitive_key_normalization_redacts_entire_value(key: str, value: object) -> None:
    assert assert_safe({key: value}) == {key: "[REDACTED]"}


@pytest.mark.parametrize(
    "key",
    [
        "input_tokens",
        "output_tokens",
        "total_tokens",
        "token_count",
        "INPUT-TOKENS",
        "Output.Tokens",
        "total tokens",
        "ToKeN___CoUnT",
    ],
)
def test_exact_normalized_telemetry_allowlist_still_scrubs_values(key: str) -> None:
    assert assert_safe({key: 9876543210}) == {key: 9876543210}
    assert assert_safe({key: "9876543210"}) == {key: "[REDACTED]"}
    assert assert_safe({key: ["person@example.com", {"secret": "hidden"}]}) == {
        key: ["[REDACTED]", {"secret": "[REDACTED]"}]
    }


@pytest.mark.parametrize("primitive", [None, True, False, 0, -5, 9876543210, 3.5, -0.0, ""])
def test_json_primitives_and_numeric_telemetry_are_preserved(primitive: JsonValue) -> None:
    assert assert_safe(primitive) == primitive


@pytest.mark.parametrize(
    "value",
    [
        float("nan"),
        float("inf"),
        -float("inf"),
        b"sk-supersecret123",
        bytearray(b"private"),
        memoryview(b"private"),
        1 << 100_000,
        object(),
    ],
    ids=[
        "nan",
        "infinity",
        "negative-infinity",
        "bytes",
        "bytearray",
        "memoryview",
        "huge-integer",
        "unknown",
    ],
)
def test_non_json_or_unserializable_values_use_constant_marker(value: object) -> None:
    assert assert_safe(value) == "[UNSUPPORTED]"


def test_nested_objects_are_scrubbed_without_mutation() -> None:
    value = {
        "name": "normal",
        "items": [{"email": "user@example.com", "password": [1, 2]}],
        "counts": (7, 8),
        "tags": {"safe", "+91 98765 43210"},
    }
    original = copy.deepcopy(value)
    assert assert_safe(value) == {
        "name": "normal",
        "items": [{"email": "[REDACTED]", "password": "[REDACTED]"}],
        "counts": [7, 8],
        "tags": ["[REDACTED]", "safe"],
    }
    assert value == original


def test_sanitized_keys_collide_without_retaining_originals() -> None:
    value = {"alice@example.com": {"secret": "one"}, "bob@example.com": "two"}
    assert assert_safe(value) == {"[REDACTED]": "[REDACTED]"}
    assert scrub(dict(reversed(list(value.items())))) == scrub(value)
    assert assert_safe({"alice@example.com": "one", "[REDACTED]": "two"}) == {
        "[REDACTED]": "[REDACTED]"
    }
    malformed = {"a" + chr(0xD800): "one", "a" + chr(0xDFFF): "two"}
    assert assert_safe(malformed) == {"a�": "[REDACTED]"}


def test_nonstring_keys_never_invoke_string_conversion() -> None:
    class BadKey:
        def __str__(self) -> str:
            raise AssertionError("str hook executed")

        def __repr__(self) -> str:
            raise AssertionError("repr hook executed")

    assert assert_safe({BadKey(): "safe"}) == {"[UNSUPPORTED]": "safe"}
    assert assert_safe({1: "one", 2: "two"}) == {"[UNSUPPORTED]": "[REDACTED]"}


def test_sensitive_keys_are_checked_before_text_truncation() -> None:
    key = "x" * MAX_TEXT_CHARACTERS + "password"
    result = assert_safe({key: "hidden"})
    assert isinstance(result, dict)
    assert len(next(iter(result))) <= MAX_TEXT_CHARACTERS
    assert list(result.values()) == ["[REDACTED]"]
    assert key not in json.dumps(result)


def test_redaction_precedes_truncation_and_new_boundaries_are_rescrubbed() -> None:
    prefix = "x" * (MAX_TEXT_CHARACTERS - 25) + " "
    result = assert_safe(prefix + "sk-proj-" + "a" * 100_000)
    assert result == prefix + "[REDACTED]"
    assert assert_safe("hello " * 10_000) == (
        ("hello " * 10_000)[: MAX_TEXT_CHARACTERS - len("[TRUNCATED]")] + "[TRUNCATED]"
    )
    # The full 30-digit number is not a phone; truncation must not expose ten digits.
    prefix = "x" * (MAX_TEXT_CHARACTERS - len("[TRUNCATED]") - 11) + " "
    result = assert_safe(prefix + "987654321098765432109876543210")
    assert isinstance(result, str)
    assert "987654321" not in result
    assert len(result) <= MAX_TEXT_CHARACTERS


@pytest.mark.parametrize("text", ["\ud800", "a\udfffb", "\ud800\udfff", "雪\ud800@example.com"])
def test_surrogates_are_replaced_before_serialization(text: str) -> None:
    result = assert_safe(text)
    assert isinstance(result, str)
    assert not any(0xD800 <= ord(char) <= 0xDFFF for char in result)


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        (date(2026, 12, 6), "2026-12-06"),
        (datetime(2026, 12, 6, 12, 30), "2026-12-06T12:30:00"),
        (datetime(2026, 12, 6, 12, 30, tzinfo=timezone.utc), "2026-12-06T12:30:00Z"),
        (
            datetime(2026, 12, 6, 12, 30, tzinfo=timezone(timedelta(hours=5, minutes=30))),
            "2026-12-06T07:00:00Z",
        ),
        (PurePosixPath("/safe/file.txt"), "/safe/file.txt"),
        (PurePosixPath("relative/file.txt"), "relative/file.txt"),
        (Path("relative/file.txt"), os.path.join("relative", "file.txt")),
        (PureWindowsPath(r"C:\safe\file.txt"), r"C:\safe\file.txt"),
        # '/' is a legal email local-part character, so the prefix is conservatively redacted.
        (PurePosixPath("/private/person@example.com/report.txt"), "[REDACTED]/report.txt"),
        (
            PureWindowsPath(r"C:\private\person@example.com\report.txt"),
            r"C:\private\[REDACTED]\report.txt",
        ),
    ],
)
def test_dates_and_paths_are_normalized_and_scrubbed(value: object, expected: str) -> None:
    assert assert_safe(value) == expected


def test_custom_timezone_and_datetime_overflow_cannot_execute_hooks_or_escape() -> None:
    class BadZone(tzinfo):
        def utcoffset(self, dt: datetime | None) -> timedelta | None:
            raise AssertionError("timezone hook executed")

    assert assert_safe(datetime(2026, 1, 1, tzinfo=BadZone())) == "[UNSUPPORTED]"
    assert assert_safe(datetime(1, 1, 1, tzinfo=timezone(timedelta(hours=23)))) == "[UNSUPPORTED]"


@pytest.mark.parametrize("poison", ["object", "text", "cached", "uninitialized"])
def test_malformed_paths_cannot_escape_or_execute_injected_hooks(poison: str) -> None:
    calls: list[str] = []

    class HostileText(str):
        def replace(self, old: str, new: str, count: int = -1) -> str:
            calls.append("replace")
            raise AssertionError("path text hook executed")

        def __str__(self) -> str:
            calls.append("str")
            raise AssertionError("path str hook executed")

    path = Path("safe")
    if poison == "uninitialized":
        path = object.__new__(type(path))
    elif poison == "cached":
        object.__setattr__(path, "_str", HostileText("private"))
    else:
        slot = "_raw_paths" if hasattr(path, "_raw_paths") else "_parts"
        part = object() if poison == "object" else HostileText("private")
        object.__setattr__(path, slot, [part])
    assert assert_safe(path) == "[UNSUPPORTED]"
    assert calls == []


def test_models_use_declared_fields_and_never_serializers_or_computed_properties() -> None:
    class BrokenModel(BaseModel):
        message: str
        api_key: str

        @computed_field
        @property
        def computed(self) -> str:
            raise AssertionError("computed property executed")

        @model_serializer
        def serialize(self) -> dict[str, str]:
            raise AssertionError("serializer executed")

    value = BrokenModel(message="person@example.com", api_key="plain")
    value.__dict__["untrusted_extra"] = "must not persist"
    assert assert_safe(value) == {"message": "[REDACTED]", "api_key": "[REDACTED]"}
    assert value.message == "person@example.com"


def test_custom_instance_dictionary_ignores_properties_and_attribute_hooks() -> None:
    class Hostile:
        def __init__(self) -> None:
            object.__setattr__(self, "message", "hello")
            object.__setattr__(self, "password", "private")

        def __getattribute__(self, name: str) -> object:
            raise AssertionError("attribute hook executed")

        def __str__(self) -> str:
            raise AssertionError("str hook executed")

        def __repr__(self) -> str:
            raise AssertionError("repr hook executed")

        @property
        def trouble(self) -> str:
            raise AssertionError("property executed")

        @property
        def __class__(self) -> type:
            raise AssertionError("class property executed")

    assert assert_safe(Hostile()) == {"message": "hello", "password": "[REDACTED]"}


def test_shadowed_dictionary_and_slots_only_instances_are_unsupported() -> None:
    class Shadowed:
        @property
        def __dict__(self) -> dict[str, object]:
            raise AssertionError("dict property executed")

    class Slotted:
        __slots__ = ("password",)

        def __init__(self) -> None:
            self.password = "private"

    assert assert_safe(Shadowed()) == "[UNSUPPORTED]"
    assert assert_safe(Slotted()) == "[UNSUPPORTED]"


def test_broken_inspection_descriptor_uses_constant_marker() -> None:
    class Other:
        pass

    class Broken:
        __dict__ = Other.__dict__["__dict__"]

    assert assert_safe(Broken()) == "[UNSUPPORTED]"


def test_metaclass_properties_are_never_executed() -> None:
    calls: list[str] = []

    class HostileMeta(type):
        @property
        def __mro__(cls) -> tuple[type, ...]:
            calls.append("mro")
            raise AssertionError("metaclass property executed")

    class Hostile(metaclass=HostileMeta):
        def __init__(self) -> None:
            self.message = "safe"

    assert assert_safe(Hostile()) == {"message": "safe"}
    assert calls == []


def test_metaclass_attribute_hooks_are_never_executed() -> None:
    calls: list[str] = []

    class HostileMeta(type):
        def __getattribute__(cls, name: str) -> object:
            calls.append(name)
            raise AssertionError("metaclass attribute hook executed")

    class Hostile(metaclass=HostileMeta):
        def __init__(self) -> None:
            self.message = "safe"
            self.password = "private"

    value = Hostile()
    assert assert_safe(value) == {"message": "safe", "password": "[REDACTED]"}
    assert calls == []


@pytest.mark.parametrize(
    "value",
    [
        "PRIVATE_KEY = 'Bearer PRIVATE_KEY = '[TRUNCATED];abc",
        'PASSWORD="quoted"unquoted',
        'PASSWORD="one""two""three""four""five"',
        "PASSWORD=[REDACTED]rawsuffix",
    ],
)
def test_adjacent_assignments_cannot_leak_suffixes_on_repeated_scrubbing(value: str) -> None:
    result = assert_safe(value)
    assert isinstance(result, str)
    assert not any(secret in result for secret in ("unquoted", "rawsuffix", '"two"', '"five"'))


def test_cycles_use_ancestors_without_mislabeling_shared_references() -> None:
    cyclic: list[object] = []
    cyclic.append(cyclic)
    assert assert_safe(cyclic) == ["[CIRCULAR]"]
    mapping: dict[str, object] = {}
    mapping["child"] = [mapping]
    assert assert_safe(mapping) == {"child": ["[CIRCULAR]"]}
    shared = {"email": "person@example.com"}
    assert assert_safe([shared, shared]) == [
        {"email": "[REDACTED]"},
        {"email": "[REDACTED]"},
    ]

    class Node:
        def __init__(self) -> None:
            self.child = self

    assert assert_safe(Node()) == {"child": "[CIRCULAR]"}


@pytest.mark.parametrize("limit", [0, 1, 3, 12])
def test_depth_limits_produce_canonical_json_without_recursing_deeper(limit: int) -> None:
    deep: object = "leaf"
    for _ in range(10_000):
        deep = [deep]
    result = assert_safe(deep, max_depth=limit)
    expected: JsonValue = "[MAX_DEPTH]"
    for _ in range(limit):
        expected = [expected]
    assert result == expected
    assert assert_safe("leaf", max_depth=limit) == "leaf"


@pytest.mark.parametrize("limit", [-1, 13, 10_000, True, 1.0, "2", None])
def test_invalid_depth_is_rejected_explicitly(limit: object) -> None:
    # Exercise runtime input validation without weakening the public typed signature.
    with pytest.raises(ValueError, match="max_depth must be an integer"):
        scrub("safe", **{"max_depth": limit})


@pytest.mark.parametrize("container", ["list", "tuple", "set", "frozenset", "dict"])
def test_width_limits_are_explicit_and_do_not_read_child_objects(container: str) -> None:
    values: dict[str, object] = {
        "list": [object()] * (MAX_CONTAINER_ITEMS + 1),
        "tuple": tuple(range(MAX_CONTAINER_ITEMS + 1)),
        "set": set(range(MAX_CONTAINER_ITEMS + 1)),
        "frozenset": frozenset(range(MAX_CONTAINER_ITEMS + 1)),
        "dict": {str(index): object() for index in range(MAX_CONTAINER_ITEMS + 1)},
    }
    assert assert_safe(values[container]) == "[TRUNCATED]"
    assert assert_safe([0] * MAX_CONTAINER_ITEMS) == [0] * MAX_CONTAINER_ITEMS


def test_total_node_budget_bounds_shared_branch_expansion() -> None:
    branch: object = "leaf"
    for _ in range(12):
        branch = [branch] * 10
    result = assert_safe(branch)
    encoded = json.dumps(result)
    assert len(encoded) < 200_000
    assert "[TRUNCATED]" in encoded


def test_sets_and_dictionary_serialization_are_deterministic() -> None:
    value = {"z": frozenset({(3, "safe"), (1, "person@example.com")}), "a": {4, 1, 3}}
    result = assert_safe(value)
    assert result == {"a": [1, 3, 4], "z": [[1, "[REDACTED]"], [3, "safe"]]}
    assert json.dumps(scrub(dict(reversed(list(value.items()))))) == json.dumps(result)


def test_set_output_is_stable_across_python_hash_seeds() -> None:
    script = (
        "import json; from traceguard.scrubber import scrub; "
        "print(json.dumps(scrub({'zeta','person@example.com','alpha',('x','y')})))"
    )
    results: list[str] = []
    for seed in ("1", "2", "42"):
        result = subprocess.run(
            [sys.executable, "-B", "-c", script],
            env={**os.environ, "PYTHONHASHSEED": seed},
            capture_output=True,
            text=True,
            check=True,
            timeout=15,
        )
        assert not result.stderr
        results.append(result.stdout)
    assert len(set(results)) == 1


def test_builtin_subclasses_do_not_execute_overridden_protocols() -> None:
    class BadList(list[object]):
        def __iter__(self) -> object:
            raise AssertionError("iteration hook executed")

        def __len__(self) -> int:
            raise AssertionError("length hook executed")

    class BadDict(dict[str, object]):
        def items(self) -> object:
            raise AssertionError("items hook executed")

    class BadText(str):
        def __str__(self) -> str:
            raise AssertionError("str hook executed")

    class BadInt(int):
        def __int__(self) -> int:
            raise AssertionError("int hook executed")

    class BadFloat(float):
        def __float__(self) -> float:
            raise AssertionError("float hook executed")

    class Status(StrEnum):
        OK = "ok"

    assert assert_safe(BadList(["person@example.com"])) == ["[REDACTED]"]
    assert assert_safe(BadDict({"password": "plain"})) == {"password": "[REDACTED]"}
    assert assert_safe(BadText("person@example.com")) == "[REDACTED]"
    assert assert_safe(BadInt(9876543210)) == 9876543210
    assert assert_safe(BadFloat(3.5)) == 3.5
    assert assert_safe(Status.OK) == "ok"


def test_seeded_adversarial_structures_are_idempotent_and_immutable() -> None:
    rng = random.Random(12)
    leaves: list[JsonValue] = [
        None,
        True,
        9876543210,
        3.5,
        "password=private",
        "person@example.com",
        "[REDACTED]",
        "[TRUNCATED]",
        "9876543210",
        "sk-proj-" + "a" * 60,
    ]

    def build(depth: int) -> object:
        if depth == 0 or rng.randrange(3) == 0:
            return rng.choice(leaves)
        if rng.randrange(2) == 0:
            return [build(depth - 1) for _ in range(rng.randrange(6))]
        keys = ["safe", "API_KEY", "input_tokens", "person@example.com", "[REDACTED]"]
        return {rng.choice(keys): build(depth - 1) for _ in range(rng.randrange(6))}

    for _ in range(100):
        value = build(5)
        snapshot = copy.deepcopy(value)
        assert_safe(value)
        assert value == snapshot


def test_composed_text_redactions_are_idempotent() -> None:
    rng = random.Random(177)
    parts = [
        "PASSWORD=",
        "secret=",
        "input_tokens=",
        " ",
        "\n",
        ";",
        ",",
        "'",
        '"',
        "[REDACTED]",
        "[TRUNCATED]",
        "Bearer ",
        "abc",
        "9876543210",
        "sk-abcd12345",
        "a@example.com",
        "\ud800",
        "PRIVATE_KEY = ",
        "NORMAL=",
        'metadata="',
        "+91 98765 43210",
        "98765 43210 91234 56789",
        "=",
        "2026-12-06",
    ]
    for _ in range(2_000):
        text = "".join(rng.choices(parts, k=rng.randrange(1, 16)))
        result = scrub(text)
        assert scrub(result) == result


def test_wide_instance_dictionaries_and_shared_mapping_expansion_are_bounded() -> None:
    class Wide:
        def __init__(self) -> None:
            self.__dict__.update({str(index): "safe" for index in range(MAX_CONTAINER_ITEMS + 1)})

    assert assert_safe(Wide()) == "[TRUNCATED]"
    branch: object = {"safe": "leaf"}
    for _ in range(12):
        branch = {str(index): branch for index in range(10)}
    result = assert_safe(branch)
    encoded = json.dumps(result)
    assert len(encoded) < 200_000 and "[TRUNCATED]" in encoded


@pytest.mark.parametrize("metadata", [None, {str(index): None for index in range(1001)}])
def test_broken_or_oversized_model_metadata_is_unsupported(
    monkeypatch: pytest.MonkeyPatch, metadata: object
) -> None:
    class Model(BaseModel):
        message: str

    value = Model(message="private-model-canary")
    monkeypatch.setattr(Model, "__pydantic_fields__", metadata)
    assert assert_safe(value) == "[UNSUPPORTED]"


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("SSN 123-45-6789 end", "SSN [REDACTED] end"),
        ("PAN ABCDE1234F end", "PAN [REDACTED] end"),
        ("Aadhaar 2345 6789 0123 end", "Aadhaar [REDACTED] end"),
        ("Aadhaar 2345-6789-0123 end", "Aadhaar [REDACTED] end"),
        ("Card 4111-1111-1111-1111 end", "Card [REDACTED] end"),
        ("Card 3782 822463 10005 end", "Card [REDACTED] end"),
    ],
)
def test_ssn_pan_aadhaar_and_card_text_forms_are_redacted(text: str, expected: str) -> None:
    assert assert_safe(text) == expected


@pytest.mark.parametrize(
    "key",
    ["ssn", "SSN", "pan", "pan_number", "aadhaar", "aadhaar_number", "credit_card", "card_number"],
)
def test_exact_pii_keys_redact_values(key: str) -> None:
    assert assert_safe({key: "secret-canary"}) == {key: "[REDACTED]"}


@pytest.mark.parametrize(
    ("key", "value"),
    [
        ("company", "Acme Corp"),
        ("company_name", "Harbor Books"),
        ("panel", "left"),
        ("span_id", "2" * 32),
        ("input_tokens", 123),
        ("output_tokens", 456),
        ("date", "2026-12-06"),
        ("uuid", "12345678-2345-6789-0123-123456789012"),
    ],
)
def test_company_telemetry_dates_and_uuids_are_not_false_positives(key: str, value: object) -> None:
    assert assert_safe({key: value}) == {key: value}
