"""Verify architecture-claim evidence against the live repository.

Any claim object in ``north_star.yaml`` (a top-level ``claims`` entry, a unit
card, a gap, or a work item) may carry typed evidence::

    evidence:
      - path: app/services/billing/handler.py
      - test: tests/test_pricing.py
        name: test_pricing_uses_invoice_model

``path`` evidence asserts a file or directory still exists. ``test`` evidence
asserts the file exists, parses, and defines at least one ``test_``-prefixed
function (or the exact function named by ``name``). Claims with no ``evidence``
key are not checked.

Claims that cannot be verified yet are grandfathered by id in a baseline file
(YAML or JSON). The baseline also carries the ``enforcement`` switch: in
``warn`` mode findings are reported without failing the command; flip it to
``block`` to make them fail.
"""

from __future__ import annotations

import ast
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterator

from ._common import (
    ConfigError,
    Finding,
    is_safe_relative_path,
    load_mapping,
    partition,
    resolve_enforcement,
)

DEFAULT_NORTH_STAR = "north_star.yaml"
DEFAULT_CLAIM_BASELINE = "arch_claim_baseline.yaml"
EVIDENCE_TYPE_KEYS = ("path", "test")


@dataclass(frozen=True)
class Claim:
    """A claim with evidence, plus where it was found for error messages."""

    id: str
    statement: str
    evidence: Any
    where: str


@dataclass(frozen=True)
class ClaimBaseline:
    enforcement: str
    baselined_claims: frozenset[str]
    source: str


def load_claim_baseline(path: str | Path = DEFAULT_CLAIM_BASELINE) -> ClaimBaseline:
    """Load the grandfathering baseline. A missing file means warn-mode, nothing baselined."""
    target = Path(path)
    label = str(target)
    data = load_mapping(target, source=label, required=False)
    enforcement = resolve_enforcement(data, source=label)
    raw_claims = data.get("baselined_claims", [])
    if raw_claims is None:
        raw_claims = []
    if not isinstance(raw_claims, list) or not all(isinstance(item, str) for item in raw_claims):
        raise ConfigError(f"{label}: 'baselined_claims' must be a list of claim ids")
    return ClaimBaseline(enforcement, frozenset(raw_claims), label)


def _claim_from(item: dict[str, Any], where: str) -> Claim:
    claim_id = str(item.get("id") or where)
    statement = str(item.get("statement") or item.get("title") or "")
    return Claim(claim_id, statement, item.get("evidence"), where)


def iter_claims(payload: dict[str, Any]) -> Iterator[Claim]:
    """Yield every claim object that declares evidence, in document order."""
    for index, item in enumerate(payload.get("claims") or []):
        if isinstance(item, dict) and "evidence" in item:
            yield _claim_from(item, f"claims[{index}]")
    for view_index, view in enumerate(payload.get("views") or []):
        if not isinstance(view, dict):
            continue
        for section_index, section in enumerate(view.get("sections") or []):
            if not isinstance(section, dict):
                continue
            for unit_index, unit in enumerate(section.get("units") or []):
                if isinstance(unit, dict) and "evidence" in unit:
                    yield _claim_from(
                        unit,
                        f"views[{view_index}].sections[{section_index}].units[{unit_index}]",
                    )
    for gap_index, gap in enumerate(payload.get("gaps") or []):
        if isinstance(gap, dict) and "evidence" in gap:
            yield _claim_from(gap, f"gaps[{gap_index}]")
    for item_index, item in enumerate(payload.get("work_items") or []):
        if isinstance(item, dict) and "evidence" in item:
            yield _claim_from(item, f"work_items[{item_index}]")


def check_claims(
    *,
    repo_root: str | Path = ".",
    north_star_path: str | Path = DEFAULT_NORTH_STAR,
    baselined_claims: set[str] | frozenset[str] | None = None,
) -> list[Finding]:
    """Cross-check claim evidence against the tree. Returns findings; callers partition."""
    root = Path(repo_root)
    payload = load_mapping(north_star_path, source=str(north_star_path))
    source = _display_path(root, north_star_path)
    skipped = set(baselined_claims or ())
    findings: list[Finding] = []
    for claim in iter_claims(payload):
        if claim.id in skipped:
            continue
        evidence = claim.evidence
        if not isinstance(evidence, list) or not evidence:
            findings.append(
                Finding(
                    "claim.evidence_invalid",
                    f"claim {claim.id!r} ({claim.where}): evidence must be a non-empty list of "
                    "typed entries",
                    source,
                )
            )
            continue
        for entry in evidence:
            findings.extend(_check_evidence_entry(claim, entry, root=root, source=source))
    return _sort_findings(findings)


def _check_evidence_entry(
    claim: Claim,
    entry: Any,
    *,
    root: Path,
    source: str,
) -> list[Finding]:
    if not isinstance(entry, dict):
        return [
            Finding(
                "claim.evidence_invalid",
                f"claim {claim.id!r}: evidence entries must be mappings, "
                f"got {type(entry).__name__}",
                source,
            )
        ]
    type_keys = [key for key in EVIDENCE_TYPE_KEYS if key in entry]
    if len(type_keys) != 1:
        return [
            Finding(
                "claim.evidence_invalid",
                f"claim {claim.id!r}: evidence entry must declare exactly one of "
                f"{', '.join(EVIDENCE_TYPE_KEYS)}; got {sorted(entry)}",
                source,
            )
        ]
    kind = type_keys[0]
    value = entry[kind]
    problem = is_safe_relative_path(value)
    if problem:
        return [
            Finding(
                "claim.evidence_invalid",
                f"claim {claim.id!r}: {kind} evidence {problem}",
                source,
            )
        ]
    if kind == "path":
        if not (root / value).exists():
            return [
                Finding(
                    "claim.path_missing",
                    f"claim {claim.id!r} cites path {value!r} which no longer exists; "
                    "update the claim or baselined_claims",
                    source,
                )
            ]
        return []
    return _check_test_entry(claim, value, entry, root=root, source=source)


def _check_test_entry(
    claim: Claim,
    value: str,
    entry: dict[str, Any],
    *,
    root: Path,
    source: str,
) -> list[Finding]:
    target = root / value
    if not target.exists():
        return [
            Finding(
                "claim.test_missing",
                f"claim {claim.id!r} cites test {value!r} which no longer exists; "
                "update the claim or baselined_claims",
                source,
            )
        ]
    if not value.endswith(".py"):
        return [
            Finding(
                "claim.test_invalid",
                f"claim {claim.id!r}: test evidence {value!r} must be a Python file",
                source,
            )
        ]
    try:
        tree = ast.parse(target.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, SyntaxError) as exc:
        return [
            Finding(
                "claim.test_invalid",
                f"claim {claim.id!r}: cannot parse test {value!r}: {exc}",
                source,
            )
        ]
    names = {
        node.name
        for node in ast.walk(tree)
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
        and node.name.startswith("test_")
    }
    required = entry.get("name")
    if required is not None:
        if not isinstance(required, str) or not required.strip():
            return [
                Finding(
                    "claim.evidence_invalid",
                    f"claim {claim.id!r}: test evidence 'name' must be a non-empty string",
                    source,
                )
            ]
        if required not in names:
            return [
                Finding(
                    "claim.test_name_missing",
                    f"claim {claim.id!r} cites test {value!r}::{required} which is not defined "
                    "in that module",
                    source,
                )
            ]
        return []
    if not names:
        return [
            Finding(
                "claim.test_empty",
                f"claim {claim.id!r} cites test {value!r} which defines no test_ functions",
                source,
            )
        ]
    return []


def partition_claim_findings(
    findings: list[Finding],
    enforcement: str,
) -> tuple[list[Finding], list[Finding]]:
    return partition(findings, enforcement)


def run_claim_gate(
    *,
    repo_root: str | Path = ".",
    north_star_path: str | Path = DEFAULT_NORTH_STAR,
    baseline_path: str | Path = DEFAULT_CLAIM_BASELINE,
) -> tuple[list[Finding], list[Finding], str]:
    """Load the baseline, run the gate, and return (blocking, warnings, enforcement)."""
    baseline = load_claim_baseline(baseline_path)
    findings = check_claims(
        repo_root=repo_root,
        north_star_path=north_star_path,
        baselined_claims=baseline.baselined_claims,
    )
    blocking, warnings = partition_claim_findings(findings, baseline.enforcement)
    return blocking, warnings, baseline.enforcement


def _display_path(root: Path, path: str | Path) -> str:
    try:
        return Path(path).resolve().relative_to(root.resolve()).as_posix()
    except ValueError:
        return str(path)


def _sort_findings(findings: list[Finding]) -> list[Finding]:
    return sorted(findings, key=lambda finding: (finding.path or "", finding.code, finding.message))
