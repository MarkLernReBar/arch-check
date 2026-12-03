"""AST import checker enforcing tier boundaries declared in ``arch_units.yaml``.

A unit is a named slice of the repository (``billing``, ``orders``, ``gateway``)
assigned to a tier (``domain``, ``service``, ``models``, ``control_plane``,
``api``). Each tier declares which tiers it may import. A Python file inside a
unit is parsed with :mod:`ast`; every import that resolves to a unit in a
forbidden tier is reported. Two escape hatches exist: an ``allowlists`` entry in
the config for a named exception, and the config's ``enforcement`` switch
(``warn`` or ``block``).
"""

from __future__ import annotations

import ast
import fnmatch
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterable

from ._common import (
    ConfigError,
    Finding,
    is_test_filename,
    load_mapping,
    python_files,
    resolve_enforcement,
)

DEFAULT_UNITS_PATH = "arch_units.yaml"
EXCLUDED_PATH_PARTS = (
    "/tests/",
    "/test_",
    "/fixtures/",
    "/migrations/",
    "/docs/",
    "/examples/",
)
EXCLUDED_DIR_NAMES = frozenset(
    {
        "tests",
        "fixtures",
        "migrations",
        "venv",
        "node_modules",
        "__pycache__",
        "site-packages",
        "build",
        "dist",
    }
)


@dataclass(frozen=True)
class Unit:
    name: str
    tier: str
    paths: tuple[str, ...]


@dataclass(frozen=True)
class BoundaryConfig:
    tiers: dict[str, frozenset[str]]
    units: dict[str, Unit]
    allowlists: dict[str, frozenset[str]]
    enforcement: str
    source: str
    module_prefixes: tuple[tuple[str, str], ...]


def load_boundary_config(path: str | Path = DEFAULT_UNITS_PATH) -> BoundaryConfig:
    """Parse and validate ``arch_units.yaml``. Structural problems raise ConfigError."""
    label = str(path)
    data = load_mapping(path, source=label)

    tiers = _parse_tiers(data.get("tiers"), label)
    units = _parse_units(data.get("units"), tiers, label)
    allowlists = _parse_allowlists(data.get("allowlists"), units, label)
    enforcement = resolve_enforcement(data, source=label)
    prefixes = _build_module_prefixes(units)
    return BoundaryConfig(
        tiers=tiers,
        units=units,
        allowlists=allowlists,
        enforcement=enforcement,
        source=label,
        module_prefixes=prefixes,
    )


def _parse_tiers(raw: Any, label: str) -> dict[str, frozenset[str]]:
    if not isinstance(raw, dict) or not raw:
        raise ConfigError(f"{label}: 'tiers' must be a non-empty mapping")
    tiers: dict[str, frozenset[str]] = {}
    for name, spec in raw.items():
        if isinstance(spec, dict):
            allowed = spec.get("allowed_import_tiers", [])
        elif isinstance(spec, list):
            allowed = spec
        else:
            raise ConfigError(
                f"{label}: tier {name!r} must be a mapping or a list of allowed tiers"
            )
        if not isinstance(allowed, list) or not all(isinstance(item, str) for item in allowed):
            raise ConfigError(f"{label}: tier {name!r} allowed_import_tiers must be a list of strings")
        tiers[str(name)] = frozenset(allowed)
    unknown = {
        tier
        for tier, allowed in tiers.items()
        for tier in allowed
        if tier not in tiers
    }
    if unknown:
        raise ConfigError(
            f"{label}: tiers reference unknown tiers: {', '.join(sorted(unknown))}"
        )
    return tiers


def _parse_units(
    raw: Any,
    tiers: dict[str, frozenset[str]],
    label: str,
) -> dict[str, Unit]:
    if not isinstance(raw, dict) or not raw:
        raise ConfigError(f"{label}: 'units' must be a non-empty mapping")
    units: dict[str, Unit] = {}
    for name, spec in raw.items():
        if not isinstance(spec, dict):
            raise ConfigError(f"{label}: unit {name!r} must be a mapping")
        tier = spec.get("tier")
        if tier not in tiers:
            raise ConfigError(
                f"{label}: unit {name!r} references unknown tier {tier!r}"
            )
        paths = spec.get("paths")
        if not isinstance(paths, list) or not paths or not all(isinstance(p, str) for p in paths):
            raise ConfigError(f"{label}: unit {name!r} 'paths' must be a non-empty list of strings")
        units[str(name)] = Unit(str(name), str(tier), tuple(str(p) for p in paths))
    return units


def _parse_allowlists(
    raw: Any,
    units: dict[str, Unit],
    label: str,
) -> dict[str, frozenset[str]]:
    if raw is None:
        return {}
    if not isinstance(raw, dict):
        raise ConfigError(f"{label}: 'allowlists' must be a mapping of unit -> module prefixes")
    allowlists: dict[str, frozenset[str]] = {}
    for unit_name, entries in raw.items():
        if unit_name not in units:
            raise ConfigError(f"{label}: allowlist references unknown unit {unit_name!r}")
        if not isinstance(entries, list) or not all(isinstance(e, str) for e in entries):
            raise ConfigError(
                f"{label}: allowlist for unit {unit_name!r} must be a list of module prefixes"
            )
        allowlists[str(unit_name)] = frozenset(str(e) for e in entries)
    return allowlists


def _build_module_prefixes(units: dict[str, Unit]) -> tuple[tuple[str, str], ...]:
    pairs: dict[str, str] = {}
    for unit in units.values():
        for pattern in unit.paths:
            prefix = pattern_to_module_prefix(pattern)
            if prefix:
                pairs.setdefault(prefix, unit.name)
    return tuple(sorted(pairs.items(), key=lambda item: (-len(item[0]), item[0])))


def pattern_to_module_prefix(pattern: str) -> str:
    """``app/services/billing/**`` -> ``app.services.billing``."""
    value = pattern.strip().lstrip("./")
    for suffix in ("/**", "/*", "/"):
        if value.endswith(suffix):
            value = value[: -len(suffix)]
            break
    if value.endswith(".py"):
        value = value[: -len(".py")]
    wildcard_positions = [value.find(ch) for ch in "*?[" if ch in value]
    if wildcard_positions:
        value = value[: min(wildcard_positions)]
    value = value.strip("/")
    return value.replace("/", ".")


def match_path(path: str, pattern: str) -> bool:
    """Match a repo-relative path against a config path pattern."""
    value = pattern.strip().lstrip("./")
    if value.endswith("/**"):
        base = value[:-3]
        return path == base or path.startswith(base + "/")
    if value.endswith("/"):
        base = value[:-1]
        return path.startswith(base + "/")
    if any(ch in value for ch in "*?["):
        return fnmatch.fnmatchcase(path, value)
    return path == value or path.startswith(value + "/")


def unit_for_path(path: str, config: BoundaryConfig) -> Unit | None:
    """The unit owning ``path``, choosing the most specific matching pattern."""
    normalized = path.replace("\\", "/")
    best: tuple[int, Unit] | None = None
    for unit in config.units.values():
        for pattern in unit.paths:
            if match_path(normalized, pattern):
                length = len(pattern)
                if best is None or length > best[0]:
                    best = (length, unit)
    return best[1] if best else None


def resolve_import(module: str, config: BoundaryConfig) -> str | None:
    """The unit a dotted module name belongs to, by longest module prefix."""
    for prefix, unit_name in config.module_prefixes:
        if module == prefix or module.startswith(prefix + "."):
            return unit_name
    return None


def imports_for_source(tree: ast.AST, relpath: str) -> set[str]:
    """Dotted module names imported by a parsed module, relative imports resolved."""
    modules: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            modules.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            module = _module_for_from(node, relpath)
            if module:
                modules.add(module)
    return modules


def _module_for_from(node: ast.ImportFrom, relpath: str) -> str:
    if node.level == 0:
        return node.module or ""
    parts = list(Path(relpath).with_suffix("").parts)
    package = parts[:-1]
    drop = node.level - 1
    if drop:
        package = package[: len(package) - drop] if drop < len(package) else []
    base = ".".join(package)
    if node.module:
        return f"{base}.{node.module}" if base else node.module
    return base


def check_boundaries(
    *,
    repo_root: str | Path = ".",
    config: BoundaryConfig,
    files: Iterable[str] | None = None,
) -> list[Finding]:
    """Report every cross-tier import that the config forbids and no allowlist excuses."""
    root = Path(repo_root)
    candidates = list(files) if files is not None else python_files(root, excluded_dirs=EXCLUDED_DIR_NAMES)
    findings: list[Finding] = []
    for relpath in sorted(candidates):
        normalized = relpath.replace("\\", "/")
        if not normalized.endswith(".py"):
            continue
        if any(part in f"/{normalized}" for part in EXCLUDED_PATH_PARTS):
            continue
        if is_test_filename(Path(normalized).name):
            continue
        source_unit = unit_for_path(normalized, config)
        if source_unit is None:
            continue
        text = _read_text(root / normalized)
        try:
            tree = ast.parse(text)
        except SyntaxError as exc:
            findings.append(
                Finding(
                    "boundary.unparseable_file",
                    f"{normalized}: cannot parse as Python, so its imports were not checked: {exc}",
                    normalized,
                )
            )
            continue
        for module in sorted(imports_for_source(tree, normalized)):
            target_name = resolve_import(module, config)
            if target_name is None or target_name == source_unit.name:
                continue
            if _allowed(source_unit, target_name, module, config):
                continue
            target = config.units[target_name]
            findings.append(
                Finding(
                    "boundary.tier_violation",
                    (
                        f"{normalized} (unit {source_unit.name!r}, tier {source_unit.tier!r}) "
                        f"imports {module!r} from unit {target_name!r} (tier {target.tier!r}); "
                        f"tier {source_unit.tier!r} may import "
                        f"{sorted(config.tiers[source_unit.tier])}. Route the call through a "
                        "public interface or add an allowlist entry with a reason."
                    ),
                    normalized,
                )
            )
    return _sort_findings(findings)


def _allowed(
    source_unit: Unit,
    target_name: str,
    module: str,
    config: BoundaryConfig,
) -> bool:
    target_tier = config.units[target_name].tier
    if target_tier in config.tiers[source_unit.tier]:
        return True
    for entry in config.allowlists.get(source_unit.name, frozenset()):
        if module == entry or module.startswith(entry + "."):
            return True
    return False


def _read_text(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        raise ConfigError(f"{path}: cannot read source file: {exc}") from exc


def _sort_findings(findings: list[Finding]) -> list[Finding]:
    return sorted(findings, key=lambda finding: (finding.path or "", finding.code, finding.message))
