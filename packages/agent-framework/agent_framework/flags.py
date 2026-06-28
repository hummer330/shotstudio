from dataclasses import dataclass
import os


@dataclass(frozen=True)
class FeatureFlag:
    name: str
    enabled: bool
    description: str = ""


class FeatureFlagRegistry:
    def __init__(self, defaults: dict[str, bool] | None = None) -> None:
        self.defaults = defaults or {}

    def is_enabled(self, name: str) -> bool:
        env_name = f"FEATURE_{name.upper()}"
        raw_value = os.getenv(env_name)

        if raw_value is None:
            return self.defaults.get(name, False)

        return raw_value.lower() in {"1", "true", "yes", "on"}

    def describe(self, name: str, description: str = "") -> FeatureFlag:
        return FeatureFlag(name=name, enabled=self.is_enabled(name), description=description)

