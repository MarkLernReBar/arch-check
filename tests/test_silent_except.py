"""Silent-exception detection and the per-file count ratchet."""

from __future__ import annotations

from arch_check.silent_except import (
    check_silent_except,
    load_baseline,
    scan_repo,
    silent_handler_lines,
    write_baseline,
)


def test_bare_except_is_silent():
    assert silent_handler_lines("try:\n    pass\nexcept:\n    pass\n") == [3]


def test_pass_only_body_is_silent():
    assert silent_handler_lines("try:\n    pass\nexcept Exception:\n    pass\n") == [3]


def test_swallowed_continue_return_and_ellipsis_are_silent():
    source = (
        "try:\n    a()\nexcept Exception:\n    continue\n"  # invalid outside a loop but parses
        "try:\n    b()\nexcept Exception:\n    return\n"
        "try:\n    c()\nexcept Exception:\n    return None\n"
        "try:\n    d()\nexcept Exception:\n    ...\n"
    )
    assert silent_handler_lines(source) == [3, 7, 11, 15]


def test_handler_that_logs_is_not_silent():
    source = (
        "import logging\n"
        "log = logging.getLogger(__name__)\n"
        "try:\n    a()\nexcept Exception as exc:\n    log.warning('failed: %s', exc)\n"
    )
    assert silent_handler_lines(source) == []


def test_handler_that_reraises_is_not_silent():
    assert silent_handler_lines("try:\n    a()\nexcept Exception:\n    raise\n") == []


def test_multiline_body_is_not_silent():
    source = "try:\n    a()\nexcept Exception:\n    pass\n    return\n"
    assert silent_handler_lines(source) == []


def test_scan_repo_skips_tests_and_caches(build_repo):
    repo = build_repo(
        {
            "app/services/billing/handler.py": "try:\n    a()\nexcept Exception:\n    pass\n",
            "app/services/billing/tests/test_handler.py": "try:\n    a()\nexcept:\n    pass\n",
            "app/services/billing/conftest.py": "try:\n    a()\nexcept:\n    pass\n",
        }
    )
    found = scan_repo(repo)
    assert list(found) == ["app/services/billing/handler.py"]
    assert found["app/services/billing/handler.py"] == [3]


def test_scan_repo_respects_scan_roots(build_repo):
    repo = build_repo(
        {
            "app/one.py": "try:\n    a()\nexcept Exception:\n    pass\n",
            "lib/two.py": "try:\n    a()\nexcept Exception:\n    pass\n",
        }
    )
    assert list(scan_repo(repo, scan_roots=("app",))) == ["app/one.py"]


def test_unbaselined_file_is_a_finding(build_repo):
    repo = build_repo(
        {"app/one.py": "try:\n    a()\nexcept Exception:\n    pass\n"}
    )
    findings = check_silent_except(repo_root=repo)
    assert [finding.code for finding in findings] == ["policy.silent_exception"]
    assert findings[0].path == "app/one.py"


def test_count_increase_is_a_finding(build_repo):
    repo = build_repo(
        {
            "app/one.py": (
                "try:\n    a()\nexcept Exception:\n    pass\n"
                "try:\n    b()\nexcept Exception:\n    pass\n"
            )
        }
    )
    baseline = load_baseline(repo / "missing.yaml")
    baseline = type(baseline)("block", {"app/one.py": 1}, None, "inline")
    findings = check_silent_except(repo_root=repo, baseline=baseline)
    assert len(findings) == 1
    assert "rose from 1 to 2" in findings[0].message


def test_count_at_or_below_baseline_is_clean(build_repo):
    repo = build_repo(
        {"app/one.py": "try:\n    a()\nexcept Exception:\n    pass\n"}
    )
    baseline = type(load_baseline(repo / "missing.yaml"))(
        "block", {"app/one.py": 5}, None, "inline"
    )
    assert check_silent_except(repo_root=repo, baseline=baseline) == []


def test_write_baseline_then_check_is_clean(build_repo):
    repo = build_repo(
        {"app/one.py": "try:\n    a()\nexcept Exception:\n    pass\n"}
    )
    path = repo / "silent_except_baseline.yaml"
    payload = write_baseline(path, repo_root=repo, scan_roots=("app",))
    assert payload["files"]["app/one.py"]["count"] == 1
    baseline = load_baseline(path)
    assert baseline.counts == {"app/one.py": 1}
    assert baseline.scan_roots == ("app",)
    assert check_silent_except(repo_root=repo, baseline=baseline) == []


def test_missing_baseline_defaults_to_warn(build_repo):
    repo = build_repo({"app/one.py": "pass\n"})
    baseline = load_baseline(repo / "absent.yaml")
    assert baseline.enforcement == "warn"
    assert baseline.counts == {}
