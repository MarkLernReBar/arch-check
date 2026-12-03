"""CLI surface: exit codes, JSON output, and aggregate behaviour."""

from __future__ import annotations

import json
from pathlib import Path

from arch_check.cli import main

NORTH_STAR = """\
schema_version: 1
title: Sample
summary: Sample.
views:
  - id: system
    label: System
    sections:
      - id: layers
        title: Layers
        units:
          - id: unit.billing
            title: billing
            tier: service
            status: partial
claims:
  - id: c.handler
    statement: Handler exists.
    evidence:
      - path: app/services/billing/handler.py
  - id: c.tested
    statement: Pricing is covered.
    evidence:
      - test: tests/test_pricing.py
        name: test_pricing_uses_invoice_model
"""

CLEAN_HANDLER = "from app.domain.orders.pricing import price_invoice\n"
VIOLATION = "from app.models.invoice import Invoice\n"

SOURCES = {
    "app/domain/orders/pricing.py": "from app.models.invoice import Invoice\n",
    "app/models/invoice.py": "class Invoice: ...\n",
    "tests/test_pricing.py": "def test_pricing_uses_invoice_model():\n    assert True\n",
}


def _repo(build_repo, units_yaml, handler: str = CLEAN_HANDLER) -> Path:
    files = {
        "arch_units.yaml": units_yaml,
        "north_star.yaml": NORTH_STAR,
        "arch_claim_baseline.yaml": "schema_version: 1\nenforcement: block\nbaselined_claims: []\n",
        "silent_except_baseline.yaml": (
            "schema_version: 1\nenforcement: block\nscan_roots:\n  - app\nfiles: {}\n"
        ),
        "app/services/billing/handler.py": handler,
        **SOURCES,
    }
    return build_repo(files)


def test_boundaries_clean_exits_zero(build_repo, units_yaml, capsys):
    repo = _repo(build_repo, units_yaml)
    assert main(["boundaries", "--repo-root", str(repo)]) == 0
    assert "0 blocking" in capsys.readouterr().out


def test_boundaries_block_violation_exits_one(build_repo, units_yaml, capsys):
    repo = _repo(build_repo, units_yaml, handler=VIOLATION)
    assert main(["boundaries", "--repo-root", str(repo)]) == 1
    out = capsys.readouterr().out
    assert "boundary.tier_violation" in out
    assert "error:" in out


def test_boundaries_warn_override_exits_zero(build_repo, units_yaml, capsys):
    repo = _repo(build_repo, units_yaml, handler=VIOLATION)
    assert main(["boundaries", "--repo-root", str(repo), "--enforcement", "warn"]) == 0
    out = capsys.readouterr().out
    assert "warning:" in out
    assert "1 warning(s)" in out


def test_boundaries_json_output(build_repo, units_yaml, capsys):
    repo = _repo(build_repo, units_yaml, handler=VIOLATION)
    assert main(["boundaries", "--repo-root", str(repo), "--json"]) == 1
    payload = json.loads(capsys.readouterr().out)
    assert payload["check"] == "boundaries"
    assert payload["enforcement"] == "block"
    assert len(payload["blocking"]) == 1
    assert payload["blocking"][0]["code"] == "boundary.tier_violation"


def test_missing_config_exits_two(build_repo, tmp_path, capsys):
    empty = tmp_path / "empty"
    empty.mkdir()
    assert main(["boundaries", "--repo-root", str(empty)]) == 2
    assert "error:" in capsys.readouterr().err


def test_claims_clean_and_broken(build_repo, units_yaml, capsys):
    repo = _repo(build_repo, units_yaml)
    assert main(["claims", "--repo-root", str(repo)]) == 0
    north_star = repo / "north_star.yaml"
    north_star.write_text(
        NORTH_STAR.replace("app/services/billing/handler.py", "app/services/billing/gone.py")
    )
    assert main(["claims", "--repo-root", str(repo)]) == 1
    assert "claim.path_missing" in capsys.readouterr().out


def test_silent_except_write_baseline_then_clean(build_repo, units_yaml, capsys):
    repo = _repo(
        build_repo,
        units_yaml,
        handler=CLEAN_HANDLER + "try:\n    price_invoice('x', 0)\nexcept Exception:\n    pass\n",
    )
    assert main(["silent-except", "--repo-root", str(repo)]) == 1
    capsys.readouterr()
    assert main(["silent-except", "--repo-root", str(repo), "--write-baseline"]) == 0
    assert "wrote" in capsys.readouterr().out
    assert main(["silent-except", "--repo-root", str(repo)]) == 0


def test_diagram_write_and_check(build_repo, units_yaml, capsys):
    repo = _repo(build_repo, units_yaml)
    assert main(["diagram", "--repo-root", str(repo)]) == 0
    capsys.readouterr()
    assert (repo / "architecture.html").exists()
    assert main(["diagram", "--repo-root", str(repo), "--check"]) == 0
    capsys.readouterr()
    (repo / "north_star.yaml").write_text(NORTH_STAR.replace("Sample", "Edited"))
    assert main(["diagram", "--repo-root", str(repo), "--check"]) == 1
    assert "stale" in capsys.readouterr().err


def test_diagram_missing_north_star_exits_two(build_repo, units_yaml, capsys):
    repo = _repo(build_repo, units_yaml)
    (repo / "north_star.yaml").unlink()
    assert main(["diagram", "--repo-root", str(repo)]) == 2
    assert "does not exist" in capsys.readouterr().err


def test_all_is_green_on_a_clean_tree(build_repo, units_yaml, capsys):
    repo = _repo(build_repo, units_yaml)
    assert main(["diagram", "--repo-root", str(repo)]) == 0
    capsys.readouterr()
    assert main(["all", "--repo-root", str(repo)]) == 0
    out = capsys.readouterr().out
    assert "0 blocking finding(s)" in out


def test_all_blocks_on_a_violation(build_repo, units_yaml, capsys):
    repo = _repo(build_repo, units_yaml, handler=VIOLATION)
    assert main(["diagram", "--repo-root", str(repo)]) == 0
    capsys.readouterr()
    assert main(["all", "--repo-root", str(repo)]) == 1
    out = capsys.readouterr().out
    assert "boundary.tier_violation" in out


def test_all_json_aggregates_checks(build_repo, units_yaml, capsys):
    repo = _repo(build_repo, units_yaml)
    assert main(["diagram", "--repo-root", str(repo)]) == 0
    capsys.readouterr()
    assert main(["all", "--repo-root", str(repo), "--json"]) == 0
    payload = json.loads(capsys.readouterr().out)
    names = [check["check"] for check in payload["checks"]]
    assert names == ["boundaries", "claims", "silent-except", "diagram"]
    assert payload["blocking_total"] == 0
