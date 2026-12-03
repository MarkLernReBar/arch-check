"""Shared fixtures for the arch-check test suite."""

from __future__ import annotations

import textwrap
from pathlib import Path
from typing import Callable

import pytest

UNITS_YAML = """\
schema_version: 1
enforcement: block
tiers:
  models:
    allowed_import_tiers: [models]
  domain:
    allowed_import_tiers: [domain, models]
  service:
    allowed_import_tiers: [service, domain]
  control_plane:
    allowed_import_tiers: [control_plane, service, domain, models]
  api:
    allowed_import_tiers: [api, control_plane, service, domain, models]
units:
  billing:
    tier: service
    paths:
      - "app/services/billing/**"
  orders:
    tier: domain
    paths:
      - "app/domain/orders/**"
  gateway:
    tier: control_plane
    paths:
      - "app/control_plane/gateway/**"
  models:
    tier: models
    paths:
      - "app/models/**"
  api:
    tier: api
    paths:
      - "app/api/**"
allowlists: {}
"""


@pytest.fixture
def units_yaml() -> str:
    return UNITS_YAML


@pytest.fixture
def build_repo(tmp_path: Path) -> Callable[[dict[str, str]], Path]:
    """Write a set of repo-relative files under a fresh temp repo and return its root."""

    def _build(files: dict[str, str]) -> Path:
        root = tmp_path / "repo"
        for relative, content in files.items():
            target = root / relative
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(textwrap.dedent(content), encoding="utf-8")
        return root

    return _build
