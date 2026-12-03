# Configuration reference

`arch-check` reads four kinds of file from the repository root. Every path is
relative to `--repo-root` (default: the current directory) unless absolute.

| File | Used by | Purpose |
| --- | --- | --- |
| `arch_units.yaml` | `boundaries`, `diagram` metrics | Tiers, units, path patterns, allowlists. |
| `north_star.yaml` | `claims`, `diagram` | Architecture description and claim evidence. |
| `arch_claim_baseline.yaml` / `.json` | `claims` | Grandfathered claims and the enforcement switch. |
| `silent_except_baseline.yaml` | `silent-except` | Per-file count ratchet and the enforcement switch. |

Each `--` flag lets you point at a different file for one run, for example
`arch-check boundaries --units config/arch_units.yaml`.

---

## `arch_units.yaml`

This file names the units of the repository, assigns each to a tier, and
declares which tiers may import which. It is the only input the import gate
needs.

```yaml
schema_version: 1
enforcement: block            # warn | block (default: warn)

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
      - "app/services/billing.py"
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

allowlists:
  billing:
    - app.models.invoice      # narrow, reviewable exception with a reason
```

### Tiers

`tiers` maps a tier name to `allowed_import_tiers`, the set of tiers code in
that tier may import. Each tier implicitly allows imports from its own tier and
its units. Every tier name referenced in an `allowed_import_tiers` list must
exist, or the config is rejected (exit code 2).

### Units

A unit is a named slice of the tree. Every unit needs a `tier` and a non-empty
`paths` list. Patterns are matched against repo-relative POSIX paths:

| Pattern | Matches |
| --- | --- |
| `app/models/**` | everything under `app/models/`, and the directory itself |
| `app/services/billing.py` | that exact file |
| `app/models/*.py` | Python files directly in `app/models/` |
| `app/models` | that exact path or a prefix directory |

If two units match the same file, the unit with the most specific (longest)
pattern wins.

### How imports are resolved

Each unit path pattern is converted to a dotted module prefix
(`app/services/billing/**` → `app.services.billing`). An import statement
resolves to a unit when the imported module equals that prefix or starts with
it followed by a dot; the longest matching prefix wins. Both absolute imports
and relative imports are understood — `from ...models.invoice import Invoice`
inside `app/services/billing/handler.py` resolves to `app.models.invoice`. A
relative import is resolved against the importing module's package, exactly as
the interpreter would.

Imports that resolve to no unit (standard library, third-party packages, or
trees outside every unit) are ignored.

### Allowlists

`allowlists` maps a unit to a list of module prefixes that unit may import even
when the tier rule forbids it. Use the narrowest prefix that works and leave a
comment saying why. An `allowlists` entry for an unknown unit is a config error.

### What is skipped

The import gate never reports on:

- test files (`test_*.py`, `*_test.py`, `conftest.py`);
- paths containing `/tests/`, `/test_`, `/fixtures/`, `/migrations/`,
  `/docs/`, or `/examples/`;
- Python files in any directory outside every unit.

### Boundary findings

| Code | Meaning |
| --- | --- |
| `boundary.tier_violation` | A file imports a unit in a tier its own tier may not import. |
| `boundary.unparseable_file` | A file in a unit cannot be parsed, so its imports were not checked. |

### `enforcement`

`warn` reports findings as warnings and exits `0`; `block` makes them fail with
exit `1`. Default is `warn`. Override for one run with
`arch-check boundaries --enforcement block`.

---

## `north_star.yaml`

This file is both the architecture description and the diagram source. The
diagram renders `views`, `gaps`, and `work_items`; the claim gate walks the same
objects for `evidence`.

```yaml
schema_version: 1
title: Sample billing platform
summary: api -> control_plane -> service -> domain -> models

views:
  - id: system
    label: "1 - System"
    sections:
      - id: layers
        title: Tiered layers
        subtitle: A short line under the section heading
        units:
          - id: unit.billing
            title: billing
            tier: service
            status: partial          # ok | partial | missing | built | neutral
            subtitle: Service orchestration
            detail: Longer text shown in the hover card.
            why: Why the boundary matters.

gaps:
  - id: gap.gateway_policy
    title: Gateway policy enforcement
    status: missing
    problem: Policy checks live in the API layer.
    fix: Move them into the control plane.
    evidence:
      - path: app/control_plane/gateway/policy.py

work_items:
  - id: wi.billing_via_domain
    title: Route billing reads through the domain
    status: partial
    evidence:
      - path: app/services/billing/handler.py
```

### Rendering

- Each `views[]` entry becomes a tab. `label` is the tab text; `id` is the
  element id.
- Each `sections[]` entry becomes a card band with a title and optional
  subtitle, containing one card per `units[]` entry.
- `status` selects the card colour: `ok` (green), `built` (blue), `partial`
  (amber), `missing` (red), `neutral` (grey). Unknown values render as
  `neutral`.
- `detail` and `why` are shown in the hover tooltip. `tier` and any `evidence`
  entries are shown there too.
- A non-empty `gaps` list adds a final tab with a table of gaps, and `work_items`
  renders a second table with their evidence.
- `summary` appears under the title in the page header.

### Metrics

The header shows live metrics computed from the tree at render time: git HEAD
(short), total Python files, test files, and a per-unit file count when
`arch_units.yaml` exists. Metrics never include a timestamp, so a render is a
pure function of the tree and the YAML.

---

## Claim evidence schema

A **claim** is any object in `north_star.yaml` that carries an `evidence` key:
a top-level `claims[]` entry, a `views[].sections[].units[]` card, a `gaps[]`
entry, or a `work_items[]` entry. A claim with no `evidence` key is not checked.

```yaml
claims:
  - id: claim.orders_pricing_tested
    statement: Order pricing has a unit test.
    evidence:
      - test: tests/test_pricing.py
        name: test_pricing_uses_invoice_model
  - id: claim.models_owned_by_domain
    statement: Invoice models are read only through the domain.
    evidence:
      - path: app/models/invoice.py
```

### Evidence entries

Each entry must be a mapping that declares **exactly one** of:

| Key | Meaning | Extra fields |
| --- | --- | --- |
| `path` | The file or directory must exist in the tree. | none |
| `test` | The Python file must exist, parse, and define at least one `test_`-prefixed function. | optional `name` — the exact test function that must be defined |

Validation rules:

- `path` and `test` values must be repo-relative and must not be absolute or
  contain `..`;
- a `test` value must end in `.py`;
- a claim with an `evidence` key must give a non-empty list;
- an entry declaring two type keys, or none, is invalid.

Findings use these codes:

| Code | Meaning |
| --- | --- |
| `claim.path_missing` | Cited path no longer exists. |
| `claim.test_missing` | Cited test file no longer exists. |
| `claim.test_name_missing` | The named test function is not defined. |
| `claim.test_empty` | The test file defines no `test_` functions. |
| `claim.test_invalid` | The test file does not parse or is not a `.py` file. |
| `claim.evidence_invalid` | Malformed entry or unsafe path. |

---

## Warn-first grandfathering baselines

Both gates that can fail on an existing tree ship with a baseline file. A
baseline has two jobs: it lists known findings to grandfather, and it carries
the escalation switch.

### Claim baseline (`arch_claim_baseline.yaml` or `.json`)

```yaml
schema_version: 1
enforcement: warn        # warn | block
baselined_claims:
  - claim.legacy_path
```

Claim ids in `baselined_claims` are skipped entirely. The list should only
shrink; removing an id once the underlying evidence is fixed is the desired
end state. A missing baseline file means `enforcement: warn` and nothing
baselined.

### Silent-except baseline (`silent_except_baseline.yaml`)

```yaml
schema_version: 1
enforcement: block
scan_roots:
  - app
files:
  app/services/billing/handler.py:
    count: 2
    lines: [11, 42]      # informational only
```

This is a per-file **count ratchet**:

- a file with silent handlers that is not listed is a finding;
- a listed file whose count is higher than `count` is a finding;
- a listed file at or below `count` is clean.

Line numbers are informational; line drift never fails the gate. Regenerate the
baseline from the current tree with:

```sh
arch-check silent-except --write-baseline
```

`scan_roots`, when present, restricts the scan to those directories. Otherwise
the whole repository is scanned, skipping tests, fixtures, migrations, caches,
and virtual environments.

### The enforcement switch

Every gate defaults to `warn`. In `warn` mode findings print as
`warning: ...` and the command exits `0`; in `block` mode they print as
`error: ...` and the command exits `1`. Override for a single run with
`--enforcement warn|block`.

A suggested rollout for an existing tree:

1. Configure `arch_units.yaml` and commit the empty baselines.
2. Leave `enforcement: warn` and run `arch-check all` in CI. Watch the warnings.
3. Fix real violations; grandfather only what is genuinely not yet fixable.
4. Flip `enforcement` to `block` once the warning stream has stayed clean.

The diagram parity check has no warn mode: it is always blocking inside
`arch-check all`, because a stale projection is a build error, not a judgment
call.

---

## Diagram projection and `--check`

```sh
# Regenerate the committed HTML.
arch-check diagram --out docs/architecture.html

# Assert it is the exact current projection (CI).
arch-check diagram --out docs/architecture.html --check
```

`render_html` is a pure function of the parsed YAML, the metrics mapping, and
the inlined CSS/JS, so `--check` can compare byte-for-byte and print a unified
diff (up to 40 lines) when the file is stale. Change `north_star.yaml`, a unit's
file count, or the git HEAD and the check fails until you regenerate.

Options:

- `--metrics FILE` — supply a metrics mapping as YAML/JSON instead of computing
  it live. Useful for hermetic tests.
- `--css FILE`, `--js FILE` — inline your own styling or interaction script.
- `--check` — verify instead of writing.

---

## CI integration

```yaml
name: architecture
on: [push, pull_request]
jobs:
  arch-check:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4
      - uses: actions/setup-python@v5
        with:
          python-version: "3.12"
      - run: python -m pip install -e ".[dev]"
      - run: ruff check src tests examples
      - run: pytest -q
      - run: arch-check all
```

`arch-check all` runs the import gate, the claim gate, the silent-except
ratchet, and the diagram parity check; it skips any check whose config file is
absent and exits non-zero if any applicable check blocks.

```sh
# Machine-readable for a dashboard or a bot comment.
arch-check all --json
# {"blocking_total": 0, "checks": [{"blocking": [], "check": "boundaries", ...}], ...}
```
