"""Shared primitives: findings, enforcement modes, and config loading."""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterable

import yaml

ENFORCEMENT_MODES = ("warn", "block")
DEFAULT_ENFORCEMENT = "warn"


class ConfigError(ValueError):
    """Raised when an arch-check input file is missing or malformed."""


@dataclass(frozen=True)
class Finding:
    """One architecture-gate finding. Enforcement is applied later, by callers."""

    code: str
    message: str
    path: str | None = None

    def format(self) -> str:
        prefix = f"{self.path}: " if self.path else ""
        return f"{prefix}{self.code}: {self.message}"

    def to_dict(self) -> dict[str, Any]:
        return {"code": self.code, "message": self.message, "path": self.path}


def load_mapping(
    path: str | Path,
    *,
    source: str | None = None,
    required: bool = True,
) -> dict[str, Any]:
    """Load a YAML or JSON document whose top level must be a mapping.

    ``.json`` files are parsed with the strict JSON parser; everything else goes
    through ``yaml.safe_load`` (JSON is a YAML subset, so a ``.yaml`` file may
    contain either syntax). A missing file raises unless ``required=False``.
    """
    target = Path(path)
    label = source or str(target)
    if not target.exists():
        if required:
            raise ConfigError(f"{label}: file does not exist")
        return {}
    try:
        text = target.read_text(encoding="utf-8")
    except OSError as exc:  # pragma: no cover - unreadable file
        raise ConfigError(f"{label}: cannot read file: {exc}") from exc
    try:
        if target.suffix.lower() == ".json":
            data = json.loads(text)
        else:
            data = yaml.safe_load(text)
    except (json.JSONDecodeError, yaml.YAMLError) as exc:
        raise ConfigError(f"{label}: cannot parse as YAML/JSON: {exc}") from exc
    if data is None:
        data = {}
    if not isinstance(data, dict):
        raise ConfigError(f"{label}: top level must be a mapping")
    return data


def resolve_enforcement(
    data: dict[str, Any],
    *,
    source: str,
    default: str = DEFAULT_ENFORCEMENT,
) -> str:
    """Read the ``enforcement`` switch. An invalid value is a hard config error."""
    value = str(data.get("enforcement", default)).strip().lower()
    if value not in ENFORCEMENT_MODES:
        raise ConfigError(
            f"{source}: enforcement must be one of {', '.join(ENFORCEMENT_MODES)}; got {value!r}"
        )
    return value


def partition(
    findings: Iterable[Finding],
    enforcement: str,
) -> tuple[list[Finding], list[Finding]]:
    """Split findings into (blocking, warnings) for the given enforcement mode."""
    items = list(findings)
    if enforcement not in ENFORCEMENT_MODES:
        raise ConfigError(f"enforcement must be one of {', '.join(ENFORCEMENT_MODES)}")
    if enforcement == "block":
        return items, []
    return [], items


def is_safe_relative_path(value: Any) -> str | None:
    """Return an error string when ``value`` is not a safe repo-relative path."""
    if not isinstance(value, str) or not value.strip():
        return "must be a non-empty repo-relative path string"
    candidate = Path(value)
    if candidate.is_absolute() or ".." in candidate.parts:
        return "must be a repo-relative path without '..'"
    return None


def is_test_filename(name: str) -> bool:
    return name == "conftest.py" or name.startswith("test_") or name.endswith("_test.py")


def python_files(
    root: Path,
    *,
    excluded_dirs: frozenset[str] = frozenset(),
) -> list[str]:
    """Repo-relative POSIX paths of every ``*.py`` file, sorted and stable."""
    selected: list[str] = []
    for path in root.rglob("*.py"):
        rel = path.relative_to(root)
        if any(part in excluded_dirs or part.startswith(".") for part in rel.parts[:-1]):
            continue
        selected.append(rel.as_posix())
    return sorted(selected)
