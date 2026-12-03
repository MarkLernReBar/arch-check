"""``arch-check`` command line entry point.

Subcommands:
  boundaries     AST import gate over tier boundaries
  claims         verify north-star claim evidence against the repository
  silent-except  bare/swallowed exception-handler ratchet
  diagram        compile or verify the HTML architecture projection
  all            run every applicable gate (for CI)
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

from ._common import ENFORCEMENT_MODES, ConfigError, Finding, load_mapping, partition
from .boundaries import DEFAULT_UNITS_PATH, check_boundaries, load_boundary_config
from .claims import (
    DEFAULT_CLAIM_BASELINE,
    DEFAULT_NORTH_STAR,
    check_claims,
    load_claim_baseline,
)
from .diagram import (
    DEFAULT_OUTPUT_PATH,
    check_diagram,
    write_diagram,
)
from .silent_except import DEFAULT_BASELINE as DEFAULT_SILENT_BASELINE
from .silent_except import check_silent_except, load_baseline, write_baseline


def build_parser() -> argparse.ArgumentParser:
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--repo-root", type=Path, default=Path.cwd(), help="Repository root.")
    common.add_argument("--json", action="store_true", help="Emit machine-readable JSON.")
    common.add_argument(
        "--enforcement",
        choices=ENFORCEMENT_MODES,
        help="Override the config enforcement switch for this run.",
    )

    parser = argparse.ArgumentParser(
        prog="arch-check",
        description="Keep architecture docs and tier boundaries honest in a live repository.",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    boundaries = sub.add_parser(
        "boundaries", parents=[common], help="Enforce tier import boundaries with an AST scan."
    )
    boundaries.add_argument("--units", default=DEFAULT_UNITS_PATH, help="Path to arch_units.yaml.")

    claims = sub.add_parser(
        "claims", parents=[common], help="Verify claim evidence against the repository."
    )
    claims.add_argument("--north-star", default=DEFAULT_NORTH_STAR, help="Path to north_star.yaml.")
    claims.add_argument(
        "--baseline", default=DEFAULT_CLAIM_BASELINE, help="Claim grandfathering baseline."
    )

    silent = sub.add_parser(
        "silent-except", parents=[common], help="Ratchet bare/swallowed exception handlers."
    )
    silent.add_argument("--baseline", default=DEFAULT_SILENT_BASELINE, help="Baseline YAML path.")
    silent.add_argument(
        "--scan-root",
        action="append",
        default=[],
        help="Restrict the scan to this directory (repeatable).",
    )
    silent.add_argument(
        "--write-baseline",
        action="store_true",
        help="Regenerate the baseline from the current tree and exit.",
    )

    diagram = sub.add_parser(
        "diagram", parents=[common], help="Compile or verify the HTML architecture projection."
    )
    diagram.add_argument("--north-star", default=DEFAULT_NORTH_STAR, help="Path to north_star.yaml.")
    diagram.add_argument("--out", default=DEFAULT_OUTPUT_PATH, help="Output HTML path.")
    diagram.add_argument("--metrics", type=Path, help="Optional metrics JSON override.")
    diagram.add_argument(
        "--check", action="store_true", help="Assert the committed HTML is the current projection."
    )
    diagram.add_argument("--css", type=Path, help="Optional CSS override (inlined).")
    diagram.add_argument("--js", type=Path, help="Optional JS override (inlined).")

    run_all = sub.add_parser(
        "all", parents=[common], help="Run every applicable gate; exits non-zero on blockers."
    )
    run_all.add_argument("--units", default=DEFAULT_UNITS_PATH, help="Path to arch_units.yaml.")
    run_all.add_argument("--north-star", default=DEFAULT_NORTH_STAR, help="Path to north_star.yaml.")
    run_all.add_argument("--out", default=DEFAULT_OUTPUT_PATH, help="Output HTML path.")
    run_all.add_argument("--baseline", default=DEFAULT_SILENT_BASELINE, help="Silent-except baseline.")
    run_all.add_argument(
        "--claim-baseline", default=DEFAULT_CLAIM_BASELINE, help="Claim grandfathering baseline."
    )
    run_all.add_argument(
        "--skip-diagram", action="store_true", help="Do not run the diagram parity check."
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    repo_root = args.repo_root.expanduser().resolve()
    try:
        handler = {
            "boundaries": _cmd_boundaries,
            "claims": _cmd_claims,
            "silent-except": _cmd_silent_except,
            "diagram": _cmd_diagram,
            "all": _cmd_all,
        }[args.command]
        return handler(args, repo_root)
    except ConfigError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2


def _resolve(root: Path, value: str | Path) -> Path:
    candidate = Path(value)
    return candidate if candidate.is_absolute() else root / candidate


def _cmd_boundaries(args: argparse.Namespace, repo_root: Path) -> int:
    config = load_boundary_config(_resolve(repo_root, args.units))
    findings = check_boundaries(repo_root=repo_root, config=config)
    enforcement = args.enforcement or config.enforcement
    blocking, warnings = partition(findings, enforcement)
    return _report("boundaries", blocking, warnings, enforcement=enforcement, as_json=args.json)


def _cmd_claims(args: argparse.Namespace, repo_root: Path) -> int:
    baseline_path = _resolve(repo_root, args.baseline)
    baseline = load_claim_baseline(baseline_path)
    findings = check_claims(
        repo_root=repo_root,
        north_star_path=_resolve(repo_root, args.north_star),
        baselined_claims=baseline.baselined_claims,
    )
    enforcement = args.enforcement or baseline.enforcement
    blocking, warnings = partition(findings, enforcement)
    return _report("claims", blocking, warnings, enforcement=enforcement, as_json=args.json)


def _cmd_silent_except(args: argparse.Namespace, repo_root: Path) -> int:
    baseline_path = _resolve(repo_root, args.baseline)
    baseline = load_baseline(baseline_path)
    if args.write_baseline:
        roots = tuple(args.scan_root) or baseline.scan_roots
        payload = write_baseline(
            baseline_path,
            repo_root=repo_root,
            scan_roots=roots,
            enforcement=args.enforcement or baseline.enforcement,
        )
        total = sum(entry["count"] for entry in payload["files"].values())
        print(f"wrote {baseline_path}: {total} silent handler(s) across {len(payload['files'])} file(s)")
        return 0
    findings = check_silent_except(repo_root=repo_root, baseline=baseline)
    enforcement = args.enforcement or baseline.enforcement
    blocking, warnings = partition(findings, enforcement)
    return _report("silent-except", blocking, warnings, enforcement=enforcement, as_json=args.json)


def _cmd_diagram(args: argparse.Namespace, repo_root: Path) -> int:
    north_star = _resolve(repo_root, args.north_star)
    if not north_star.exists():
        raise ConfigError(f"{north_star}: north-star file does not exist")
    metrics = _load_metrics(args.metrics) if args.metrics else None
    out = _resolve(repo_root, args.out)
    if args.check:
        code, report = check_diagram(
            repo_root=repo_root,
            north_star_path=north_star,
            output_path=out,
            metrics=metrics,
            css_path=args.css,
            js_path=args.js,
        )
        return _report_diagram(code, report, as_json=args.json)
    written = write_diagram(
        repo_root=repo_root,
        north_star_path=north_star,
        output_path=out,
        metrics=metrics,
        css_path=args.css,
        js_path=args.js,
    )
    if args.json:
        print(json.dumps({"check": "diagram", "written": str(written)}, sort_keys=True))
    else:
        print(f"wrote {_display(repo_root, written)}")
    return 0


def _cmd_all(args: argparse.Namespace, repo_root: Path) -> int:
    results: list[dict[str, Any]] = []
    blocking_total = 0

    units_path = _resolve(repo_root, args.units)
    if units_path.exists():
        config = load_boundary_config(units_path)
        enforcement = args.enforcement or config.enforcement
        blocking, warnings = partition(
            check_boundaries(repo_root=repo_root, config=config), enforcement
        )
        blocking_total += len(blocking)
        results.append(_collect("boundaries", blocking, warnings, enforcement))

    north_star = _resolve(repo_root, args.north_star)
    if north_star.exists():
        baseline = load_claim_baseline(_resolve(repo_root, args.claim_baseline))
        enforcement = args.enforcement or baseline.enforcement
        blocking, warnings = partition(
            check_claims(
                repo_root=repo_root,
                north_star_path=north_star,
                baselined_claims=baseline.baselined_claims,
            ),
            enforcement,
        )
        blocking_total += len(blocking)
        results.append(_collect("claims", blocking, warnings, enforcement))

    silent_baseline = load_baseline(_resolve(repo_root, args.baseline))
    silent_enforcement = args.enforcement or silent_baseline.enforcement
    silent_blocking, silent_warnings = partition(
        check_silent_except(repo_root=repo_root, baseline=silent_baseline),
        silent_enforcement,
    )
    blocking_total += len(silent_blocking)
    results.append(_collect("silent-except", silent_blocking, silent_warnings, silent_enforcement))

    if north_star.exists() and not args.skip_diagram:
        code, report = check_diagram(
            repo_root=repo_root,
            north_star_path=north_star,
            output_path=_resolve(repo_root, args.out),
        )
        diagram_blocking = [] if code == 0 else [Finding("diagram.stale", report, str(args.out))]
        blocking_total += len(diagram_blocking)
        results.append(_collect("diagram", diagram_blocking, [], "block"))

    if args.json:
        print(
            json.dumps(
                {"command": "all", "checks": results, "blocking_total": blocking_total},
                sort_keys=True,
            )
        )
    else:
        for result in results:
            _print_findings(result)
        print(f"all: {blocking_total} blocking finding(s) across {len(results)} check(s)")
    return 1 if blocking_total else 0


def _load_metrics(path: Path) -> dict[str, Any]:
    data = load_mapping(path, source=str(path))
    return data


def _collect(
    name: str,
    blocking: list[Finding],
    warnings: list[Finding],
    enforcement: str,
) -> dict[str, Any]:
    return {
        "check": name,
        "enforcement": enforcement,
        "blocking": [finding.to_dict() for finding in blocking],
        "warnings": [finding.to_dict() for finding in warnings],
    }


def _print_findings(result: dict[str, Any]) -> None:
    for finding in result["warnings"]:
        print(f"warning: {_format_dict(finding)}")
    for finding in result["blocking"]:
        print(f"error: {_format_dict(finding)}")
    print(
        f"{result['check']} (enforcement: {result['enforcement']}): "
        f"{len(result['blocking'])} blocking, {len(result['warnings'])} warning(s)"
    )


def _format_dict(finding: dict[str, Any]) -> str:
    prefix = f"{finding['path']}: " if finding.get("path") else ""
    return f"{prefix}{finding['code']}: {finding['message']}"


def _report(
    name: str,
    blocking: list[Finding],
    warnings: list[Finding],
    *,
    enforcement: str,
    as_json: bool,
) -> int:
    result = _collect(name, blocking, warnings, enforcement)
    if as_json:
        print(json.dumps(result, sort_keys=True))
    else:
        _print_findings(result)
    return 1 if blocking else 0


def _report_diagram(code: int, report: str, *, as_json: bool) -> int:
    if as_json:
        print(
            json.dumps(
                {"check": "diagram", "exit_code": code, "report": report},
                sort_keys=True,
            )
        )
    elif code == 0:
        print(report)
    else:
        print(report, file=sys.stderr)
    return code


def _display(root: Path, path: Path) -> str:
    try:
        return path.relative_to(root).as_posix()
    except ValueError:
        return str(path)


if __name__ == "__main__":
    raise SystemExit(main())
