"""AST detector for bare and swallowed exception handlers.

A handler is *silent* when it can absorb an error without leaving a trace:

* a bare ``except:``, or
* a handler whose body is exactly one of ``pass``, ``continue``, ``break``,
  ``return``, ``return None``, or ``...``.

A handler that logs, re-raises, or calls anything is not flagged. Findings are
ratcheted per file against a baseline (a file that is not baselined is a
finding; a count above the baselined count is a finding). The baseline carries
the ``enforcement`` switch and may restrict the scan with ``scan_roots``.
"""

from __future__ import annotations

import ast
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml

from ._common import (
    ConfigError,
    Finding,
    is_test_filename,
    load_mapping,
    resolve_enforcement,
)

DEFAULT_BASELINE = "silent_except_baseline.yaml"
REFRESH_COMMAND = "arch-check silent-except --write-baseline"
EXCLUDED_DIR_NAMES = frozenset(
    {
        "tests",
        "test",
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
class SilentExceptBaseline:
    enforcement: str
    counts: dict[str, int]
    scan_roots: tuple[str, ...] | None
    source: str


def load_baseline(path: str | Path = DEFAULT_BASELINE) -> SilentExceptBaseline:
    """Load the per-file count ratchet. Missing file means warn-mode, empty ratchet."""
    target = Path(path)
    label = str(target)
    data = load_mapping(target, source=label, required=False)
    enforcement = resolve_enforcement(data, source=label)
    counts: dict[str, int] = {}
    files = data.get("files") or {}
    if isinstance(files, dict):
        for file_path, meta in files.items():
            if isinstance(meta, dict) and isinstance(meta.get("count"), int):
                counts[str(file_path)] = int(meta["count"])
    scan_roots: tuple[str, ...] | None = None
    raw_roots = data.get("scan_roots")
    if isinstance(raw_roots, list) and raw_roots:
        scan_roots = tuple(str(root) for root in raw_roots)
    return SilentExceptBaseline(enforcement, counts, scan_roots, label)


def handler_is_silent(handler: ast.ExceptHandler) -> bool:
    return handler.type is None or _body_is_swallowed(handler.body)


def _body_is_swallowed(body: list[ast.stmt]) -> bool:
    if len(body) != 1:
        return False
    statement = body[0]
    if isinstance(statement, (ast.Pass, ast.Continue, ast.Break)):
        return True
    if isinstance(statement, ast.Return):
        return statement.value is None or (
            isinstance(statement.value, ast.Constant) and statement.value.value is None
        )
    if isinstance(statement, ast.Expr) and isinstance(statement.value, ast.Constant):
        return statement.value.value is Ellipsis
    return False


def silent_handler_lines(text: str) -> list[int]:
    """Line numbers of silent handlers in one module. Unparseable text yields []."""
    try:
        tree = ast.parse(text)
    except SyntaxError:
        return []
    return sorted(
        node.lineno
        for node in ast.walk(tree)
        if isinstance(node, ast.ExceptHandler) and handler_is_silent(node)
    )


def scan_repo(
    repo_root: str | Path = ".",
    *,
    scan_roots: tuple[str, ...] | None = None,
) -> dict[str, list[int]]:
    """Map in-scope file -> silent handler line numbers. Clean files are omitted."""
    root = Path(repo_root)
    bases = [root / name for name in scan_roots] if scan_roots else [root]
    violations: dict[str, list[int]] = {}
    for base in bases:
        if not base.is_dir():
            continue
        for path in base.rglob("*.py"):
            relative = path.relative_to(root)
            if any(
                part in EXCLUDED_DIR_NAMES or part.startswith(".")
                for part in relative.parts[:-1]
            ):
                continue
            if is_test_filename(relative.parts[-1]):
                continue
            text = _read_text(path)
            lines = silent_handler_lines(text)
            if lines:
                violations[relative.as_posix()] = lines
    return {path: violations[path] for path in sorted(violations)}


def check_silent_except(
    *,
    repo_root: str | Path = ".",
    baseline: SilentExceptBaseline | None = None,
    violations: dict[str, list[int]] | None = None,
) -> list[Finding]:
    """Per-file count ratchet: unbaselined files and count increases are findings."""
    baseline = baseline or SilentExceptBaseline("warn", {}, None, DEFAULT_BASELINE)
    current = (
        violations
        if violations is not None
        else scan_repo(repo_root, scan_roots=baseline.scan_roots)
    )
    findings: list[Finding] = []
    for file_path in sorted(current):
        lines = current[file_path]
        count = len(lines)
        allowed = baseline.counts.get(file_path)
        shown = ", ".join(str(line) for line in lines[:8]) + ("..." if len(lines) > 8 else "")
        if allowed is None:
            findings.append(
                Finding(
                    "policy.silent_exception",
                    (
                        f"{count} silent exception handler(s) (bare `except:` or a swallowed body) "
                        f"at line(s) {shown} in a file that is not baselined; log, re-raise, or "
                        f"handle the exception, then refresh with `{REFRESH_COMMAND}`."
                    ),
                    file_path,
                )
            )
        elif count > allowed:
            findings.append(
                Finding(
                    "policy.silent_exception",
                    (
                        f"silent exception handler count rose from {allowed} to {count} "
                        f"(line(s) {shown}); new silent handlers are blocked. Log or handle the "
                        f"exception, then refresh with `{REFRESH_COMMAND}`."
                    ),
                    file_path,
                )
            )
    return findings


def write_baseline(
    path: str | Path = DEFAULT_BASELINE,
    *,
    repo_root: str | Path = ".",
    violations: dict[str, list[int]] | None = None,
    scan_roots: tuple[str, ...] | None = None,
    enforcement: str = "warn",
) -> dict[str, Any]:
    """Regenerate the baseline from the current tree, so it can only shrink from here."""
    current = (
        violations
        if violations is not None
        else scan_repo(repo_root, scan_roots=scan_roots)
    )
    payload: dict[str, Any] = {
        "schema_version": 1,
        "purpose": (
            "Per-file count ratchet for silent exception handlers (bare `except:` or a "
            "swallowed body) in product code. New silent handlers are blocked; this baseline "
            "should only shrink. Line numbers are informational only."
        ),
        "generated_by": REFRESH_COMMAND,
        "enforcement": enforcement,
        "files": {
            file_path: {"count": len(lines), "lines": lines}
            for file_path, lines in sorted(current.items())
        },
    }
    if scan_roots:
        payload["scan_roots"] = list(scan_roots)
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(
        yaml.safe_dump(payload, sort_keys=True, default_flow_style=False),
        encoding="utf-8",
    )
    return payload


def _read_text(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        raise ConfigError(f"{path}: cannot read source file: {exc}") from exc
