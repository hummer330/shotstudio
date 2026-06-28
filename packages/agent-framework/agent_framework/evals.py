from collections.abc import Callable
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
import json
from pathlib import Path
from typing import Any
from uuid import uuid4

from agent_framework.assertions import AssertionResult


@dataclass(frozen=True)
class EvalCase:
    id: str
    description: str
    input: dict[str, Any]
    expectations: dict[str, Any] = field(default_factory=dict)

    @classmethod
    def from_file(cls, path: str | Path) -> "EvalCase":
        data = json.loads(Path(path).read_text(encoding="utf-8"))
        return cls(
            id=data["id"],
            description=data.get("description", ""),
            input=data["input"],
            expectations=data.get("expectations", {}),
        )


@dataclass(frozen=True)
class EvalSummary:
    assertion_count: int
    passed_count: int
    failed_count: int

    @property
    def passed(self) -> bool:
        return self.failed_count == 0


@dataclass(frozen=True)
class EvalReport:
    run_id: str
    case_id: str
    feature: str
    created_at: str
    summary: EvalSummary
    assertions: list[AssertionResult]
    artifacts: dict[str, Any] = field(default_factory=dict)
    llm_judges: list[dict[str, Any]] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return make_json_safe(asdict(self))

    def to_json(self) -> str:
        return json.dumps(self.to_dict(), indent=2, sort_keys=True)

    def write(self, output_dir: str | Path) -> Path:
        path = Path(output_dir)
        path.mkdir(parents=True, exist_ok=True)
        report_path = path / f"{self.created_at[:10]}-{self.case_id}-{self.run_id}.json"
        report_path.write_text(self.to_json() + "\n", encoding="utf-8")
        return report_path


class EvalRunner:
    def __init__(
        self,
        feature: str,
        evaluator: Callable[[EvalCase], tuple[list[AssertionResult], dict[str, Any]]],
    ) -> None:
        self.feature = feature
        self.evaluator = evaluator

    def run(self, case: EvalCase) -> EvalReport:
        assertions, artifacts = self.evaluator(case)
        passed_count = sum(1 for assertion in assertions if assertion.passed)
        failed_count = len(assertions) - passed_count
        created_at = datetime.now(timezone.utc).replace(microsecond=0).isoformat()

        return EvalReport(
            run_id=str(uuid4()),
            case_id=case.id,
            feature=self.feature,
            created_at=created_at,
            summary=EvalSummary(
                assertion_count=len(assertions),
                passed_count=passed_count,
                failed_count=failed_count,
            ),
            assertions=assertions,
            artifacts=artifacts,
        )


def make_json_safe(value: Any) -> Any:
    if isinstance(value, dict):
        return {str(key): make_json_safe(item) for key, item in value.items()}
    if isinstance(value, list):
        return [make_json_safe(item) for item in value]
    if isinstance(value, tuple):
        return [make_json_safe(item) for item in value]
    if isinstance(value, (str, int, float, bool)) or value is None:
        return value
    if hasattr(value, "model_dump"):
        return make_json_safe(value.model_dump())
    if hasattr(value, "value") and isinstance(value.value, (str, int, float, bool)):
        return value.value
    return str(value)
