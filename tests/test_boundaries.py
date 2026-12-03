"""AST boundary checker: violations, allowlists, resolution, and exclusions."""

from __future__ import annotations

import pytest

from arch_check._common import ConfigError
from arch_check.boundaries import (
    check_boundaries,
    load_boundary_config,
    match_path,
    pattern_to_module_prefix,
    resolve_import,
    unit_for_path,
)


def _config(repo, units_yaml):
    return load_boundary_config(repo / "arch_units.yaml")


def test_service_importing_models_is_a_violation(build_repo, units_yaml):
    repo = build_repo(
        {
            "arch_units.yaml": units_yaml,
            "app/services/billing/handler.py": "from app.models.invoice import Invoice\n",
            "app/models/invoice.py": "class Invoice: ...\n",
        }
    )
    findings = check_boundaries(repo_root=repo, config=_config(repo, units_yaml))
    assert [finding.code for finding in findings] == ["boundary.tier_violation"]
    assert findings[0].path == "app/services/billing/handler.py"
    assert "app.models.invoice" in findings[0].message


def test_service_importing_control_plane_is_a_violation(build_repo, units_yaml):
    repo = build_repo(
        {
            "arch_units.yaml": units_yaml,
            "app/services/billing/handler.py": "from app.control_plane.gateway.policy import can_write\n",
            "app/control_plane/gateway/policy.py": "def can_write(order): return True\n",
        }
    )
    findings = check_boundaries(repo_root=repo, config=_config(repo, units_yaml))
    assert len(findings) == 1
    assert "app.control_plane.gateway.policy" in findings[0].message


def test_domain_may_import_models(build_repo, units_yaml):
    repo = build_repo(
        {
            "arch_units.yaml": units_yaml,
            "app/domain/orders/pricing.py": "from app.models.invoice import Invoice\n",
            "app/models/invoice.py": "class Invoice: ...\n",
        }
    )
    assert check_boundaries(repo_root=repo, config=_config(repo, units_yaml)) == []


def test_control_plane_may_import_models(build_repo, units_yaml):
    repo = build_repo(
        {
            "arch_units.yaml": units_yaml,
            "app/control_plane/gateway/policy.py": "from app.models.order import Order\n",
            "app/models/order.py": "class Order: ...\n",
        }
    )
    assert check_boundaries(repo_root=repo, config=_config(repo, units_yaml)) == []


def test_allowlist_suppresses_a_known_exception(build_repo, units_yaml):
    config_text = units_yaml.replace(
        "allowlists: {}",
        "allowlists:\n  billing:\n    - app.models.invoice\n",
    )
    repo = build_repo(
        {
            "arch_units.yaml": config_text,
            "app/services/billing/handler.py": "from app.models.invoice import Invoice\n",
            "app/models/invoice.py": "class Invoice: ...\n",
        }
    )
    config = _config(repo, config_text)
    assert config.allowlists["billing"] == frozenset({"app.models.invoice"})
    assert check_boundaries(repo_root=repo, config=config) == []


def test_allowlist_only_covers_the_named_prefix(build_repo, units_yaml):
    config_text = units_yaml.replace(
        "allowlists: {}",
        "allowlists:\n  billing:\n    - app.models.invoice\n",
    )
    repo = build_repo(
        {
            "arch_units.yaml": config_text,
            "app/services/billing/handler.py": "from app.models.order import Order\n",
            "app/models/order.py": "class Order: ...\n",
        }
    )
    findings = check_boundaries(repo_root=repo, config=_config(repo, config_text))
    assert [finding.code for finding in findings] == ["boundary.tier_violation"]


def test_relative_import_is_resolved_against_the_package(build_repo, units_yaml):
    repo = build_repo(
        {
            "arch_units.yaml": units_yaml,
            "app/services/billing/handler.py": "from ...models.invoice import Invoice\n",
            "app/models/invoice.py": "class Invoice: ...\n",
        }
    )
    findings = check_boundaries(repo_root=repo, config=_config(repo, units_yaml))
    assert len(findings) == 1
    assert "app.models.invoice" in findings[0].message


def test_test_files_are_excluded(build_repo, units_yaml):
    repo = build_repo(
        {
            "arch_units.yaml": units_yaml,
            "app/services/billing/tests/test_handler.py": "from app.models.invoice import Invoice\n",
            "app/services/billing/test_handler.py": "from app.models.invoice import Invoice\n",
            "app/models/invoice.py": "class Invoice: ...\n",
        }
    )
    assert check_boundaries(repo_root=repo, config=_config(repo, units_yaml)) == []


def test_unparseable_file_in_scope_is_reported(build_repo, units_yaml):
    repo = build_repo(
        {
            "arch_units.yaml": units_yaml,
            "app/services/billing/broken.py": "def broken(:\n",
        }
    )
    findings = check_boundaries(repo_root=repo, config=_config(repo, units_yaml))
    assert [finding.code for finding in findings] == ["boundary.unparseable_file"]


def test_files_outside_any_unit_are_ignored(build_repo, units_yaml):
    repo = build_repo(
        {
            "arch_units.yaml": units_yaml,
            "scripts/tool.py": "from app.models.invoice import Invoice\n",
            "app/models/invoice.py": "class Invoice: ...\n",
        }
    )
    assert check_boundaries(repo_root=repo, config=_config(repo, units_yaml)) == []


def test_pattern_to_module_prefix():
    assert pattern_to_module_prefix("app/services/billing/**") == "app.services.billing"
    assert pattern_to_module_prefix("./app/models/**") == "app.models"
    assert pattern_to_module_prefix("app/services/billing.py") == "app.services.billing"


def test_match_path():
    assert match_path("app/models/invoice.py", "app/models/**")
    assert match_path("app/models", "app/models/**")
    assert not match_path("app/modeling/x.py", "app/models/**")
    assert match_path("app/models/invoice.py", "app/models/*.py")
    assert match_path("app/models", "app/models")


def test_unit_for_path_prefers_the_most_specific_pattern(build_repo, units_yaml):
    repo = build_repo({"arch_units.yaml": units_yaml})
    config = _config(repo, units_yaml)
    assert unit_for_path("app/services/billing/handler.py", config).name == "billing"
    assert unit_for_path("app/api/routes.py", config).name == "api"
    assert unit_for_path("readme.txt", config) is None


def test_resolve_import_uses_longest_prefix(build_repo, units_yaml):
    repo = build_repo({"arch_units.yaml": units_yaml})
    config = _config(repo, units_yaml)
    assert resolve_import("app.models.invoice", config) == "models"
    assert resolve_import("app.services.billing.handler", config) == "billing"
    assert resolve_import("third_party.thing", config) is None


def test_unknown_tier_is_a_config_error(build_repo, units_yaml):
    broken = units_yaml.replace("    tier: service\n", "    tier: nowhere\n")
    repo = build_repo({"arch_units.yaml": broken})
    with pytest.raises(ConfigError, match="unknown tier"):
        load_boundary_config(repo / "arch_units.yaml")


def test_allowlist_for_unknown_unit_is_a_config_error(build_repo, units_yaml):
    broken = units_yaml.replace(
        "allowlists: {}",
        "allowlists:\n  nope:\n    - app.models.invoice\n",
    )
    repo = build_repo({"arch_units.yaml": broken})
    with pytest.raises(ConfigError, match="unknown unit"):
        load_boundary_config(repo / "arch_units.yaml")
