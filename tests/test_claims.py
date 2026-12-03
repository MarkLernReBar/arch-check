"""Claim evidence verification, warn/block enforcement, and grandfathering."""

from __future__ import annotations

import json

import pytest

from arch_check._common import ConfigError, partition
from arch_check.claims import (
    check_claims,
    iter_claims,
    load_claim_baseline,
    run_claim_gate,
)

NORTH_STAR = """\
schema_version: 1
title: Sample
summary: Sample.
claims:
  - id: c.good
    statement: The handler exists.
    evidence:
      - path: app/services/billing/handler.py
  - id: c.tested
    statement: Pricing is covered.
    evidence:
      - test: tests/test_pricing.py
        name: test_pricing_uses_invoice_model
"""


def _repo(build_repo, north_star: str, extra: dict[str, str] | None = None):
    files = {
        "north_star.yaml": north_star,
        "app/services/billing/handler.py": "def create_invoice(): ...\n",
        "tests/test_pricing.py": (
            "def test_pricing_uses_invoice_model():\n    assert True\n"
        ),
    }
    if extra:
        files.update(extra)
    return build_repo(files)


def test_all_evidence_verifies(build_repo):
    repo = _repo(build_repo, NORTH_STAR)
    assert check_claims(repo_root=repo, north_star_path=repo / "north_star.yaml") == []


def test_missing_path_is_reported(build_repo):
    north_star = NORTH_STAR.replace(
        "app/services/billing/handler.py", "app/services/billing/gone.py"
    )
    repo = _repo(build_repo, north_star)
    findings = check_claims(repo_root=repo, north_star_path=repo / "north_star.yaml")
    assert [finding.code for finding in findings] == ["claim.path_missing"]
    assert "c.good" in findings[0].message


def test_missing_test_file_is_reported(build_repo):
    north_star = NORTH_STAR.replace("tests/test_pricing.py", "tests/test_absent.py")
    repo = _repo(build_repo, north_star)
    findings = check_claims(repo_root=repo, north_star_path=repo / "north_star.yaml")
    assert [finding.code for finding in findings] == ["claim.test_missing"]


def test_test_file_without_tests_is_reported(build_repo):
    repo = _repo(build_repo, NORTH_STAR)
    (repo / "tests/test_pricing.py").write_text("def helper():\n    return 1\n")
    findings = check_claims(repo_root=repo, north_star_path=repo / "north_star.yaml")
    assert [finding.code for finding in findings] == ["claim.test_name_missing"]


def test_named_test_must_exist(build_repo):
    north_star = NORTH_STAR.replace(
        "test_pricing_uses_invoice_model", "test_pricing_missing"
    )
    repo = _repo(build_repo, north_star)
    findings = check_claims(repo_root=repo, north_star_path=repo / "north_star.yaml")
    assert "claim.test_name_missing" in [finding.code for finding in findings]


def test_test_entry_without_name_needs_some_test(build_repo):
    north_star = """\
schema_version: 1
claims:
  - id: c.empty
    statement: Something.
    evidence:
      - test: tests/test_pricing.py
"""
    repo = _repo(build_repo, north_star)
    (repo / "tests/test_pricing.py").write_text("def helper():\n    return 1\n")
    findings = check_claims(repo_root=repo, north_star_path=repo / "north_star.yaml")
    assert [finding.code for finding in findings] == ["claim.test_empty"]


def test_entry_with_two_type_keys_is_invalid(build_repo):
    north_star = """\
schema_version: 1
claims:
  - id: c.both
    statement: Something.
    evidence:
      - path: app/services/billing/handler.py
        test: tests/test_pricing.py
"""
    repo = _repo(build_repo, north_star)
    findings = check_claims(repo_root=repo, north_star_path=repo / "north_star.yaml")
    assert [finding.code for finding in findings] == ["claim.evidence_invalid"]


def test_absolute_and_parent_paths_are_invalid(build_repo):
    north_star = """\
schema_version: 1
claims:
  - id: c.escape
    statement: Something.
    evidence:
      - path: ../outside.py
      - path: /etc/hosts
"""
    repo = _repo(build_repo, north_star)
    findings = check_claims(repo_root=repo, north_star_path=repo / "north_star.yaml")
    assert [finding.code for finding in findings] == [
        "claim.evidence_invalid",
        "claim.evidence_invalid",
    ]


def test_empty_evidence_list_is_invalid(build_repo):
    north_star = """\
schema_version: 1
claims:
  - id: c.empty
    statement: Something.
    evidence: []
"""
    repo = _repo(build_repo, north_star)
    findings = check_claims(repo_root=repo, north_star_path=repo / "north_star.yaml")
    assert [finding.code for finding in findings] == ["claim.evidence_invalid"]


def test_claims_without_evidence_are_not_checked(build_repo):
    north_star = """\
schema_version: 1
claims:
  - id: c.note
    statement: No evidence declared.
"""
    repo = _repo(build_repo, north_star)
    assert check_claims(repo_root=repo, north_star_path=repo / "north_star.yaml") == []


def test_iter_claims_walks_units_gaps_and_work_items():
    payload = {
        "claims": [{"id": "c", "evidence": [{"path": "a"}]}],
        "views": [
            {
                "sections": [
                    {"units": [{"id": "u", "evidence": [{"path": "b"}]}]},
                ]
            }
        ],
        "gaps": [{"id": "g", "evidence": [{"path": "c"}]}],
        "work_items": [{"id": "w", "evidence": [{"path": "d"}]}],
    }
    ids = [claim.id for claim in iter_claims(payload)]
    assert ids == ["c", "u", "g", "w"]


def test_baseline_grandfathers_a_broken_claim(build_repo):
    north_star = NORTH_STAR.replace(
        "app/services/billing/handler.py", "app/services/billing/gone.py"
    )
    repo = _repo(
        build_repo,
        north_star,
        {"arch_claim_baseline.yaml": "enforcement: block\nbaselined_claims:\n  - c.good\n"},
    )
    blocking, warnings, enforcement = run_claim_gate(
        repo_root=repo,
        north_star_path=repo / "north_star.yaml",
        baseline_path=repo / "arch_claim_baseline.yaml",
    )
    assert enforcement == "block"
    assert blocking == [] and warnings == []


def test_warn_mode_reports_without_blocking(build_repo):
    north_star = NORTH_STAR.replace(
        "app/services/billing/handler.py", "app/services/billing/gone.py"
    )
    repo = _repo(
        build_repo,
        north_star,
        {"arch_claim_baseline.yaml": "enforcement: warn\nbaselined_claims: []\n"},
    )
    blocking, warnings, enforcement = run_claim_gate(
        repo_root=repo,
        north_star_path=repo / "north_star.yaml",
        baseline_path=repo / "arch_claim_baseline.yaml",
    )
    assert enforcement == "warn"
    assert blocking == []
    assert [finding.code for finding in warnings] == ["claim.path_missing"]


def test_block_mode_fails(build_repo):
    north_star = NORTH_STAR.replace(
        "app/services/billing/handler.py", "app/services/billing/gone.py"
    )
    repo = _repo(
        build_repo,
        north_star,
        {"arch_claim_baseline.yaml": "enforcement: block\nbaselined_claims: []\n"},
    )
    blocking, warnings, enforcement = run_claim_gate(
        repo_root=repo,
        north_star_path=repo / "north_star.yaml",
        baseline_path=repo / "arch_claim_baseline.yaml",
    )
    assert enforcement == "block"
    assert [finding.code for finding in blocking] == ["claim.path_missing"]
    assert warnings == []


def test_json_baseline_is_supported(build_repo):
    north_star = NORTH_STAR.replace(
        "app/services/billing/handler.py", "app/services/billing/gone.py"
    )
    repo = _repo(build_repo, north_star)
    baseline = repo / "baseline.json"
    baseline.write_text(
        json.dumps({"enforcement": "block", "baselined_claims": ["c.good"]}),
        encoding="utf-8",
    )
    loaded = load_claim_baseline(baseline)
    assert loaded.baselined_claims == frozenset({"c.good"})
    assert loaded.enforcement == "block"


def test_missing_baseline_defaults_to_warn(build_repo):
    repo = _repo(build_repo, NORTH_STAR)
    baseline = load_claim_baseline(repo / "does-not-exist.yaml")
    assert baseline.enforcement == "warn"
    assert baseline.baselined_claims == frozenset()


def test_invalid_enforcement_raises(build_repo):
    repo = _repo(
        build_repo,
        NORTH_STAR,
        {"arch_claim_baseline.yaml": "enforcement: maybe\nbaselined_claims: []\n"},
    )
    with pytest.raises(ConfigError, match="enforcement"):
        load_claim_baseline(repo / "arch_claim_baseline.yaml")


def test_partition_moves_findings_by_mode():
    from arch_check._common import Finding

    finding = Finding("c", "m", "p")
    assert partition([finding], "block") == ([finding], [])
    assert partition([finding], "warn") == ([], [finding])
