"""Diagram projection: determinism, self-containment, and drift detection."""

from __future__ import annotations

from arch_check.diagram import (
    check_diagram,
    collect_live_metrics,
    projection_fingerprint,
    render_html,
    write_diagram,
)

NORTH_STAR = """\
schema_version: 1
title: Sample platform
summary: A small projection used by the tests.
views:
  - id: system
    label: "1 - System"
    sections:
      - id: layers
        title: Layers
        units:
          - id: unit.api
            title: api
            tier: api
            status: built
            subtitle: Edge
            detail: Request translation.
            why: Keeps transport out of the domain.
          - id: unit.billing
            title: billing
            tier: service
            status: partial
            subtitle: Service
          - id: unit.models
            title: models
            tier: models
            status: ok
            subtitle: Models
gaps:
  - id: gap.policy
    title: Policy gap
    status: missing
    problem: Policy lives in the edge.
    fix: Move it to the control plane.
    evidence:
      - path: app/models/invoice.py
work_items:
  - id: wi.one
    title: Do the thing
    status: built
    evidence:
      - path: app/models/invoice.py
"""


UNITS_YAML = """\
schema_version: 1
enforcement: warn
tiers:
  models:
    allowed_import_tiers: [models]
  service:
    allowed_import_tiers: [service, models]
units:
  billing:
    tier: service
    paths: ["app/services/billing/**"]
  models:
    tier: models
    paths: ["app/models/**"]
"""


def _repo(build_repo):
    return build_repo(
        {
            "arch_units.yaml": UNITS_YAML,
            "north_star.yaml": NORTH_STAR,
            "app/models/invoice.py": "class Invoice: ...\n",
            "app/services/billing/handler.py": "def create():\n    return None\n",
            "tests/test_one.py": "def test_one():\n    assert True\n",
        }
    )


def test_render_is_deterministic():
    payload = {"title": "T", "summary": "S", "views": []}
    metrics = {"git_head": "unknown", "python_files": 3, "test_files": 1, "units": {"b": 2}}
    first = render_html(payload, metrics)
    second = render_html(payload, metrics)
    assert first == second
    assert first.endswith("\n")


def test_render_is_self_contained():
    payload = {"title": "T", "views": []}
    html = render_html(payload, {})
    assert html.startswith("<!DOCTYPE html>")
    assert "<style>" in html and "</style>" in html
    assert "<script>" in html and "</script>" in html
    assert "<link" not in html
    assert 'src="http' not in html
    assert "@import" not in html


def test_projection_fingerprint_tracks_inputs():
    metrics = {"git_head": "abc"}
    assert projection_fingerprint({"title": "A"}, metrics) == projection_fingerprint(
        {"title": "A"}, metrics
    )
    assert projection_fingerprint({"title": "A"}, metrics) != projection_fingerprint(
        {"title": "B"}, metrics
    )
    assert projection_fingerprint({"title": "A"}, metrics) != projection_fingerprint(
        {"title": "A"}, {"git_head": "def"}
    )


def test_collect_live_metrics_counts_files_and_tests(build_repo):
    repo = _repo(build_repo)
    metrics = collect_live_metrics(repo)
    assert metrics["python_files"] == 3
    assert metrics["test_files"] == 1
    assert metrics["units"] == {"billing": 1, "models": 1}
    assert metrics["git_head"] == "unknown"


def test_write_then_check_parity(build_repo):
    repo = _repo(build_repo)
    out = repo / "docs/architecture.html"
    written = write_diagram(
        repo_root=repo, north_star_path=repo / "north_star.yaml", output_path=out
    )
    assert written == out
    code, report = check_diagram(
        repo_root=repo, north_star_path=repo / "north_star.yaml", output_path=out
    )
    assert code == 0
    assert "matches" in report


def test_check_reports_drift_when_the_source_changes(build_repo):
    repo = _repo(build_repo)
    north_star = repo / "north_star.yaml"
    out = repo / "architecture.html"
    write_diagram(repo_root=repo, north_star_path=north_star, output_path=out)
    north_star.write_text(NORTH_STAR.replace("Sample platform", "Sample platform v2"))
    code, report = check_diagram(repo_root=repo, north_star_path=north_star, output_path=out)
    assert code == 1
    assert "stale" in report
    assert "-" in report and "+" in report


def test_check_reports_drift_when_the_file_is_absent(build_repo):
    repo = _repo(build_repo)
    code, report = check_diagram(
        repo_root=repo,
        north_star_path=repo / "north_star.yaml",
        output_path=repo / "architecture.html",
    )
    assert code == 1
    assert "stale" in report


def test_metrics_override_is_honoured(build_repo):
    repo = _repo(build_repo)
    out = repo / "architecture.html"
    metrics = {"git_head": "fixed", "python_files": 1, "test_files": 0, "units": {}}
    write_diagram(
        repo_root=repo,
        north_star_path=repo / "north_star.yaml",
        output_path=out,
        metrics=metrics,
    )
    html = out.read_text(encoding="utf-8")
    assert "git fixed" in html
    code, _ = check_diagram(
        repo_root=repo,
        north_star_path=repo / "north_star.yaml",
        output_path=out,
        metrics=metrics,
    )
    assert code == 0


def test_gaps_and_work_items_are_rendered(build_repo):
    repo = _repo(build_repo)
    out = repo / "architecture.html"
    write_diagram(
        repo_root=repo,
        north_star_path=repo / "north_star.yaml",
        output_path=out,
    )
    html = out.read_text(encoding="utf-8")
    assert "Policy gap" in html
    assert "Do the thing" in html
    assert 'class="tab' in html
