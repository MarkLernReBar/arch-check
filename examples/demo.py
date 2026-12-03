#!/usr/bin/env python3
"""End-to-end runnable proof for arch-check.

The demo builds a throwaway multi-tier repository from ``examples/templates``,
then drives the real ``arch-check`` command line against it to show:

1. a clean tree passing every gate;
2. a tier violation caught by the AST boundary checker, then removed;
3. a broken claim path caught by the claims gate, then grandfathered;
4. a silent exception handler caught by the ratchet, then baselined;
5. the diagram projection writing and verifying byte-identically, and drifting
   when the source changes;
6. ``arch-check all`` passing on the repaired tree.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
SRC = HERE.parent / "src"
TEMPLATES = HERE / "templates"

TEMPLATE_NAMES = (
    "arch_units.yaml",
    "north_star.yaml",
    "arch_claim_baseline.yaml",
    "silent_except_baseline.yaml",
)

SOURCE_FILES: dict[str, str] = {
    "app/__init__.py": "",
    "app/models/__init__.py": "",
    "app/models/invoice.py": (
        "class Invoice:\n"
        "    def __init__(self, order_id: str, amount_cents: int) -> None:\n"
        "        self.order_id = order_id\n"
        "        self.amount_cents = amount_cents\n"
    ),
    "app/models/order.py": (
        "from app.models.invoice import Invoice\n"
        "\n"
        "\n"
        "class Order:\n"
        "    def __init__(self, order_id: str) -> None:\n"
        "        self.order_id = order_id\n"
        "        self.invoice: Invoice | None = None\n"
    ),
    "app/domain/__init__.py": "",
    "app/domain/orders/__init__.py": (
        "from app.domain.orders.pricing import price_invoice\n"
        "\n"
        '__all__ = ["price_invoice"]\n'
    ),
    "app/domain/orders/pricing.py": (
        "from app.models.invoice import Invoice\n"
        "\n"
        "\n"
        "def price_invoice(order_id: str, amount_cents: int) -> Invoice:\n"
        "    return Invoice(order_id, amount_cents)\n"
    ),
    "app/services/__init__.py": "",
    "app/services/billing/__init__.py": (
        "from app.services.billing.handler import create_invoice\n"
        "\n"
        '__all__ = ["create_invoice"]\n'
    ),
    "app/services/billing/handler.py": (
        "from app.domain.orders.pricing import price_invoice\n"
        "\n"
        "\n"
        "def create_invoice(order_id: str, amount_cents: int):\n"
        "    return price_invoice(order_id, amount_cents)\n"
    ),
    "app/control_plane/__init__.py": "",
    "app/control_plane/gateway/__init__.py": "",
    "app/control_plane/gateway/policy.py": (
        "from app.models.order import Order\n"
        "\n"
        "\n"
        "def can_write(order: Order) -> bool:\n"
        "    return order.invoice is None\n"
    ),
    "app/api/__init__.py": "",
    "app/api/routes.py": (
        "from app.control_plane.gateway.policy import can_write\n"
        "from app.services.billing import create_invoice as create_invoice_service\n"
        "\n"
        "\n"
        "def create_invoice(order) -> object:\n"
        "    if not can_write(order):\n"
        '        raise ValueError("invoice already exists")\n'
        "    return create_invoice_service(order.order_id, 1000)\n"
    ),
    "tests/__init__.py": "",
    "tests/test_pricing.py": (
        "from app.domain.orders.pricing import price_invoice\n"
        "from app.models.invoice import Invoice\n"
        "\n"
        "\n"
        "def test_pricing_uses_invoice_model() -> None:\n"
        '    invoice = price_invoice("order-1", 2500)\n'
        "    assert isinstance(invoice, Invoice)\n"
        "    assert invoice.amount_cents == 2500\n"
    ),
}


def _env() -> dict[str, str]:
    env = os.environ.copy()
    existing = env.get("PYTHONPATH", "")
    env["PYTHONPATH"] = str(SRC) + (os.pathsep + existing if existing else "")
    return env


def _materialize(root: Path) -> None:
    for name in TEMPLATE_NAMES:
        shutil.copyfile(TEMPLATES / name, root / name)
    for relative, content in SOURCE_FILES.items():
        target = root / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")


def main() -> int:
    print("arch-check demo: building a throwaway repository and driving the real CLI\n")
    with tempfile.TemporaryDirectory(prefix="arch-check-demo-") as tmp:
        root = Path(tmp)
        _materialize(root)

        def run(args: list[str], expect: int, *, label: str | None = None) -> str:
            # Common options live on each subcommand, so --repo-root follows it.
            proc = subprocess.run(
                [sys.executable, "-m", "arch_check", *args, "--repo-root", str(root)],
                capture_output=True,
                text=True,
                env=_env(),
            )
            output = (proc.stdout + proc.stderr).strip()
            shown = label or " ".join(args)
            print(f"$ arch-check {shown}   -> exit {proc.returncode} (expected {expect})")
            for line in output.splitlines():
                print(f"    {line}")
            print()
            if proc.returncode != expect:
                raise AssertionError(
                    f"arch-check {shown} exited {proc.returncode}, expected {expect}"
                )
            return output

        # 1. Clean tree.
        run(["boundaries"], 0)
        run(["claims"], 0)
        run(["silent-except"], 0)

        # 2. A service reaching straight into models is a tier violation.
        handler = root / "app/services/billing/handler.py"
        original_handler = handler.read_text(encoding="utf-8")
        handler.write_text(
            original_handler + "\nfrom app.models.invoice import Invoice  # direct model read\n",
            encoding="utf-8",
        )
        output = run(["boundaries"], 1)
        assert "boundary.tier_violation" in output, "expected a tier violation finding"
        print("   caught: a service may not import models directly.\n")

        # The same finding is a warning, not a failure, under --enforcement warn.
        run(["boundaries", "--enforcement", "warn"], 0)
        handler.write_text(original_handler, encoding="utf-8")
        run(["boundaries"], 0)

        # 3. A claim that points at a file that does not exist.
        north_star = root / "north_star.yaml"
        original_north_star = north_star.read_text(encoding="utf-8")
        north_star.write_text(
            original_north_star
            + "\n  - id: claim.ghost_path\n"
            + "    statement: Billing writes invoices through a dedicated writer module.\n"
            + "    evidence:\n"
            + "      - path: app/services/billing/ghost.py\n",
            encoding="utf-8",
        )
        output = run(["claims"], 1)
        assert "claim.path_missing" in output, "expected a broken claim path finding"
        run(["claims", "--enforcement", "warn"], 0)

        # Grandfathering the claim id in the baseline makes the gate pass.
        baseline = root / "arch_claim_baseline.yaml"
        baseline.write_text(
            "schema_version: 1\n"
            "enforcement: block\n"
            "baselined_claims:\n"
            "  - claim.ghost_path\n",
            encoding="utf-8",
        )
        run(["claims"], 0)
        print("   grandfathered: the claim id is baselined instead of failing the gate.\n")

        # 4. A swallowed exception handler, then the baseline ratchet.
        handler.write_text(
            original_handler
            + "\n\ndef load_invoice(order_id: str):\n"
            + "    try:\n"
            + "        return price_invoice(order_id, 0)\n"
            + "    except Exception:\n"
            + "        pass\n",
            encoding="utf-8",
        )
        output = run(["silent-except"], 1)
        assert "policy.silent_exception" in output, "expected a silent-exception finding"
        run(["silent-except", "--write-baseline"], 0)
        run(["silent-except"], 0)
        handler.write_text(original_handler, encoding="utf-8")
        print("   baselined: the ratchet owns the count from here.\n")

        # 5. Diagram projection: write, verify byte-identically, detect drift.
        run(["diagram", "--out", "docs/architecture.html"], 0)
        run(["diagram", "--out", "docs/architecture.html", "--check"], 0)
        print("   projection verified: the committed HTML is an exact projection.\n")
        north_star.write_text(
            original_north_star.replace(
                "title: Sample billing platform", "title: Sample billing platform (edited)"
            ),
            encoding="utf-8",
        )
        run(["diagram", "--out", "docs/architecture.html", "--check"], 1)
        north_star.write_text(original_north_star, encoding="utf-8")
        run(["diagram", "--out", "docs/architecture.html"], 0)
        run(["diagram", "--out", "docs/architecture.html", "--check"], 0)

        # 6. Everything together, on the repaired tree.
        run(["all", "--out", "docs/architecture.html"], 0)

        html = (root / "docs/architecture.html").read_text(encoding="utf-8")
        assert html.startswith("<!DOCTYPE html>"), "diagram should be a full HTML document"
        assert "<style>" in html and "<script>" in html, "diagram must be self-contained"
        assert 'src="http' not in html, "diagram must not fetch remote assets"

        print("PASS: tier violation caught, claim path caught, projection verified.")
        print("PASS: warn/block enforcement and baseline grandfathering both demonstrated.")
        print("PASS: the generated diagram is a single self-contained HTML file.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
