from dataclasses import dataclass, field
from typing import Any


@dataclass(frozen=True)
class AssertionResult:
    name: str
    passed: bool
    expected: Any = None
    actual: Any = None
    details: dict[str, Any] = field(default_factory=dict)


def assert_equal(name: str, actual: Any, expected: Any) -> AssertionResult:
    return AssertionResult(name=name, passed=actual == expected, expected=expected, actual=actual)


def assert_truthy(name: str, actual: Any) -> AssertionResult:
    return AssertionResult(name=name, passed=bool(actual), expected=True, actual=actual)


def assert_min_count(name: str, actual_count: int, minimum: int) -> AssertionResult:
    return AssertionResult(
        name=name,
        passed=actual_count >= minimum,
        expected={">=": minimum},
        actual=actual_count,
    )

