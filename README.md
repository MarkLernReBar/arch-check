# arch-check

Keep architecture docs and tier boundaries honest in a live repository.

`arch-check` is a small, zero-LLM architecture gate for codebases where the
architecture lives in documents and the code drifts from it. It runs three
independent checks plus one projection, all from files you keep in the repo:

- **`boundaries`** — parses Python with `ast` and fails any import that crosses a
  tier boundary (for example a `service` unit importing `models` or the
  `control_plane` directly). Tiers, units, and path patterns come from
  `arch_units.yaml`; narrow, reviewable exceptions go in an `allowlists` block.
- **`claims`** — treats claims in `north_star.yaml` as first-class and verifies
  their typed `evidence` against the working tree: a `path` must exist, a `test`
  must exist and define the named test function. Unverifiable claims are
  grandfathered by id in a baseline instead of being ignored.
- **`silent-except`** — flags bare `except:` and swallowed handler bodies
  (`pass`, `continue`, `break`, `return`, `return None`, `...`) and ratchets the
  per-file count so the backlog can only shrink.
- **`diagram`** — compiles `north_star.yaml` plus live repository metrics into a
  single self-contained interactive HTML file. `--check` asserts the committed
  file is the *exact* projection and prints a diff when it is not.


## Demo Video

[![Watch arch-check demo](assets/demo-poster.png)](assets/demo.mp4)

*[Watch the 15-second interactive product demo (MP4)](assets/demo.mp4)*

## The problem

In a fast-moving or AI-assisted repository, the architecture document and the
codebase are edited by different people at different times. The document says
"services talk to the domain, only the domain reads models"; a generated pull
request imports a model into a service and every reviewer nods. Six months
later the document describes a system that no longer exists, and nobody can tell
which parts still hold.

Static descriptions rot because nothing in CI reads them. `arch-check` makes
the description executable: tier rules become an import check, prose claims
become paths and tests that must resolve, and the diagram becomes a build output
that fails when it disagrees with its source.

```mermaid
flowchart LR
  U[arch_units.yaml] --> B[boundaries: AST import check]
  N[north_star.yaml] --> C[claims: path + test verification]
  N --> D[diagram: HTML projection --check]
  S[Python files] --> B
  S --> SE[silent-except: AST ratchet]
  BL[Baselines] --> C
  BL --> SE
```

## Install

```sh
pip install "git+https://github.com/MarkLernReBar/arch-check.git"
# or, from a checkout with dev tooling:
python -m pip install -e ".[dev]"
```

Requires Python 3.11+ and `pyyaml`.

## Quickstart

```sh
# 1. Describe your tiers and units.
cp examples/templates/arch_units.yaml .

# 2. Describe the target architecture and attach evidence to claims.
cp examples/templates/north_star.yaml .

# 3. Add warn-first baselines (empty to start).
cp examples/templates/arch_claim_baseline.yaml .
cp examples/templates/silent_except_baseline.yaml .

# 4. Run everything.
arch-check all
```

Run the bundled end-to-end demo, which builds a throwaway multi-tier repository
and drives the real CLI against it:

```sh
PYTHONPATH=src python3 examples/demo.py
```

## Commands

| Command | What it does |
| --- | --- |
| `arch-check boundaries` | AST import gate over tier boundaries. |
| `arch-check claims` | Verify claim evidence against the repository. |
| `arch-check silent-except` | Bare/swallowed exception-handler ratchet. |
| `arch-check diagram` | Write the HTML projection. |
| `arch-check diagram --check` | Assert the committed HTML is the current projection. |
| `arch-check all` | Every applicable gate, for CI. |

Common options (after the subcommand): `--repo-root PATH`, `--json`, and
`--enforcement warn|block` to override the configured mode for one run.

Exit codes:

- `0` — no blocking findings;
- `1` — at least one blocking finding;
- `2` — a configuration or input error (missing file, malformed YAML).

Example output:

```text
$ arch-check boundaries
error: app/services/billing/handler.py: boundary.tier_violation: app/services/billing/handler.py (unit 'billing', tier 'service') imports 'app.models.invoice' from unit 'models' (tier 'models'); tier 'service' may import ['domain', 'service']. Route the call through a public interface or add an allowlist entry with a reason.
boundaries (enforcement: block): 1 blocking, 0 warning(s)
```

## Configuration

Full reference: [`docs/configuration.md`](docs/configuration.md).

- `arch_units.yaml` — tiers, units, path patterns, allowlists, `enforcement`.
- `north_star.yaml` — the architecture description, views for the diagram, and
  claims with `evidence`.
- `arch_claim_baseline.yaml` (or `.json`) — `enforcement` plus `baselined_claims`.
- `silent_except_baseline.yaml` — `enforcement`, optional `scan_roots`, and the
  per-file count ratchet.

## CI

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
ratchet, and the diagram parity check, and exits non-zero if any of them blocks.

## Design notes

- **Deterministic projection.** `render_html` is a pure function of the parsed
  YAML, a metrics mapping, and the inlined CSS/JS. Metrics are derived only from
  repository state (git HEAD, file counts per unit, test count) — never from the
  clock — so two renders of the same tree are byte-identical and `--check` can
  diff them.
- **Self-contained output.** CSS and JS are inlined; the page renders from
  `file://` with no network access.
- **Warn first.** Every gate defaults to `enforcement: warn`, so a new gate can
  be adopted without a pile of failures. Tighten to `block` once the check has
  proven false-positive-free on your tree. Baselines are append-only-by-hand and
  should only shrink.
- **No magic.** All checks are AST and filesystem reads. There is no model call
  anywhere in the tool.

## Development

```sh
ruff check src tests examples
pytest -v
PYTHONPATH=src python3 examples/demo.py
```

## License

MIT. See [`LICENSE`](LICENSE).
