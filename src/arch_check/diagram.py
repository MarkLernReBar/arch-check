"""Compile ``north_star.yaml`` plus live repository metrics into one HTML file.

The projection is a pure function of the parsed YAML, the metrics mapping, and
the CSS/JS assets: ``render_html`` is deterministic, so ``--check`` can assert
byte-for-byte parity between the committed HTML and a fresh render and fail with
a diff when the two drift.

The output is self-contained: CSS and JS are inlined, nothing is fetched at
runtime, and the page renders the same from ``file://``. Live metrics are
derived only from repository state (git HEAD, file counts, units), never from
wall-clock time, so two renders of the same tree are identical.
"""

from __future__ import annotations

import difflib
import hashlib
import html
import json
import subprocess
from pathlib import Path
from typing import Any

from ._common import ConfigError, is_test_filename, python_files
from .boundaries import (
    DEFAULT_UNITS_PATH,
    load_boundary_config,
    unit_for_path,
)
from .claims import DEFAULT_NORTH_STAR

DEFAULT_OUTPUT_PATH = "architecture.html"
# Metrics count the whole tree, so tests are included; the caches and vendor
# directories are not.
METRIC_EXCLUDED_DIRS = frozenset(
    {
        "venv",
        "node_modules",
        "__pycache__",
        "site-packages",
        "build",
        "dist",
        "fixtures",
        "migrations",
    }
)
STATUS_CLASSES = ("ok", "partial", "missing", "built", "neutral")
STATUS_LABELS = {
    "ok": "In place",
    "partial": "Partial",
    "missing": "Missing",
    "built": "Built, not enforced",
    "neutral": "Context",
}

DEFAULT_CSS = """
:root{
  --ink:#0f172a; --muted:#475569; --surface:#ffffff; --surface-alt:#f8fafc;
  --border:#e2e8f0; --accent:#0f766e; --accent-soft:#f0fdfa;
  --ok:#047857; --ok-soft:#ecfdf5; --partial:#b45309; --partial-soft:#fffbeb;
  --missing:#be123c; --missing-soft:#fff1f2; --built:#1d4ed8; --built-soft:#eff6ff;
}
*{box-sizing:border-box;margin:0;padding:0}
body{font-family:system-ui,-apple-system,"Segoe UI",sans-serif;background:var(--surface-alt);
  color:var(--ink);font-size:14px;line-height:1.5;padding:24px}
.wrap{max-width:1180px;margin:0 auto}
header.page{background:linear-gradient(135deg,var(--accent) 0%,#115e59 100%);color:#fff;
  border-radius:12px;padding:26px 30px;margin-bottom:16px}
header.page h1{font-size:22px;font-weight:600;margin-bottom:6px}
header.page p{color:#ccfbf1;font-size:13.5px;max-width:900px}
.meta{margin-top:10px;font-size:12px;color:#99f6e4;word-break:break-word}
.stats{display:flex;gap:8px;flex-wrap:wrap;margin-top:14px}
.stat{background:rgba(255,255,255,.14);border:1px solid rgba(255,255,255,.25);
  border-radius:9999px;padding:4px 12px;font-size:12px;font-weight:600}
.legend{display:flex;gap:10px;flex-wrap:wrap;align-items:center;background:var(--surface);
  border:1px solid var(--border);border-radius:10px;padding:12px 16px;margin-bottom:16px}
.chip{display:inline-flex;align-items:center;gap:6px;font-size:12px;font-weight:600;
  padding:4px 10px;border-radius:9999px;border:1.5px solid}
.chip .dot{width:8px;height:8px;border-radius:50%}
.chip.ok{background:var(--ok-soft);border-color:var(--ok);color:var(--ok)}
.chip.ok .dot{background:var(--ok)}
.chip.partial{background:var(--partial-soft);border-color:var(--partial);color:var(--partial)}
.chip.partial .dot{background:var(--partial)}
.chip.missing{background:var(--missing-soft);border-color:var(--missing);color:var(--missing);
  border-style:dashed}
.chip.missing .dot{background:var(--missing)}
.chip.built{background:var(--built-soft);border-color:var(--built);color:var(--built)}
.chip.built .dot{background:var(--built)}
.legend .hint{font-size:12px;color:var(--muted);margin-left:auto}
.tabs{display:flex;gap:8px;margin-bottom:16px;flex-wrap:wrap}
.tab{appearance:none;border:1px solid var(--border);background:var(--surface);color:var(--muted);
  font-weight:600;font-size:13px;padding:10px 18px;border-radius:9999px;cursor:pointer}
.tab.active{background:var(--accent);border-color:var(--accent);color:#fff}
.tab:hover:not(.active){border-color:var(--accent);color:var(--accent)}
.view{display:none}.view.active{display:block}
.band{background:var(--surface);border:1px solid var(--border);border-radius:12px;
  padding:14px 16px;margin-bottom:12px}
.band-head{display:flex;align-items:baseline;gap:10px;margin-bottom:10px}
.band-head h2{font-size:13px;font-weight:600;letter-spacing:.04em;text-transform:uppercase;
  color:var(--accent)}
.band-head .sub{font-size:12px;color:var(--muted)}
.boxes{display:grid;grid-template-columns:repeat(auto-fill,minmax(190px,1fr));gap:8px}
.box{position:relative;border-radius:8px;border:1.5px solid;padding:9px 11px 9px 22px;
  font-size:12.5px;font-weight:600;line-height:1.35;min-height:46px;cursor:help}
.box small{display:block;font-weight:500;color:var(--muted);font-size:11px;margin-top:2px}
.box::before{content:"";position:absolute;left:9px;top:14px;width:7px;height:7px;border-radius:50%}
.box.ok{background:var(--ok-soft);border-color:#a7f3d0;color:#064e3b}
.box.ok::before{background:var(--ok)}
.box.partial{background:var(--partial-soft);border-color:#fde68a;color:#78350f}
.box.partial::before{background:var(--partial)}
.box.missing{background:var(--missing-soft);border-color:#fecdd3;border-style:dashed;color:#881337}
.box.missing::before{background:var(--missing)}
.box.built{background:var(--built-soft);border-color:#bfdbfe;color:#1e3a8a}
.box.built::before{background:var(--built)}
.box.neutral{background:var(--surface-alt);border-color:var(--border);color:var(--ink);cursor:default}
.box.neutral::before{background:#94a3b8}
.tip{display:none}
#tipbox{position:fixed;z-index:90;max-width:400px;background:#0f172a;color:#e2e8f0;
  border-radius:10px;padding:13px 15px;font-size:12px;line-height:1.55;
  box-shadow:0 14px 34px rgba(2,6,23,.4);pointer-events:none;opacity:0;
  transition:opacity .1s;border:1px solid #1e293b}
#tipbox.show{opacity:1}
#tipbox .t-title{font-weight:600;font-size:12.5px;color:#fff;margin-bottom:8px;
  padding-bottom:7px;border-bottom:1px solid #334155}
#tipbox p{margin-bottom:8px}#tipbox p:last-child{margin-bottom:0}
#tipbox .t-lab{display:inline-block;font-size:9px;letter-spacing:.08em;text-transform:uppercase;
  font-weight:700;padding:1.5px 7px;border-radius:9999px;margin-right:6px;color:#fff}
#tipbox .l-tier{background:#475569}#tipbox .l-why{background:#0369a1}#tipbox .l-ev{background:#047857}
#tipbox code{background:#1e293b;border-radius:4px;padding:0 4px;font-size:11px;color:#99f6e4}
table{width:100%;border-collapse:collapse;background:var(--surface);border:1px solid var(--border);
  border-radius:12px;overflow:hidden;font-size:13px}
th{background:var(--accent);color:#fff;text-align:left;padding:10px 14px;font-size:12px;
  letter-spacing:.03em}
td{padding:10px 14px;border-top:1px solid var(--border);vertical-align:top}
tr:nth-child(even) td{background:var(--surface-alt)}
td code{background:rgba(15,23,42,.06);border-radius:4px;padding:0 4px;font-size:12px}
footer{margin-top:18px;font-size:11.5px;color:var(--muted);border-top:1px solid var(--border);
  padding-top:12px}
footer code{background:#fff;border:1px solid var(--border);border-radius:4px;padding:0 4px}
@media print{.tabs{display:none}.view{display:block!important;page-break-after:always}body{padding:8px}}
""".strip()

DEFAULT_JS = """
(function(){
  var tabs=document.querySelectorAll('.tab');
  var views={};
  document.querySelectorAll('.view').forEach(function(v){views[v.id]=v;});
  tabs.forEach(function(t){
    t.addEventListener('click',function(){
      tabs.forEach(function(x){x.classList.remove('active');});
      t.classList.add('active');
      Object.keys(views).forEach(function(k){views[k].classList.remove('active');});
      var target=views[t.getAttribute('data-view')];
      if(target){target.classList.add('active');}
      forceHide();
    });
  });
  var tipbox=document.getElementById('tipbox');
  var pinned=null;
  function showTip(host){
    var tpl=host.querySelector(':scope > .tip');
    if(!tpl){return;}
    tipbox.innerHTML=tpl.innerHTML;
    tipbox.style.visibility='hidden';
    tipbox.classList.add('show');
    var r=host.getBoundingClientRect();
    tipbox.style.maxWidth=Math.min(400,window.innerWidth-24)+'px';
    var th=tipbox.offsetHeight,w=tipbox.offsetWidth;
    var x=Math.max(12,Math.min(r.left,window.innerWidth-w-12));
    var y=(r.bottom+10+th<=window.innerHeight-8)?r.bottom+10:Math.max(8,r.top-th-10);
    tipbox.style.left=x+'px';
    tipbox.style.top=y+'px';
    tipbox.style.visibility='visible';
  }
  function hideTip(){if(!pinned){tipbox.classList.remove('show');}}
  function forceHide(){pinned=null;tipbox.classList.remove('show');}
  document.querySelectorAll('.box').forEach(function(el){
    if(!el.querySelector(':scope > .tip')){el.style.cursor='default';return;}
    el.addEventListener('mouseenter',function(){if(!pinned){showTip(el);}});
    el.addEventListener('mouseleave',hideTip);
    el.addEventListener('click',function(e){
      e.stopPropagation();
      if(pinned===el){forceHide();}else{pinned=el;showTip(el);}
    });
  });
  document.addEventListener('click',forceHide);
  window.addEventListener('scroll',forceHide,{passive:true});
  window.addEventListener('resize',forceHide);
})();
""".strip()


def load_north_star(path: str | Path = DEFAULT_NORTH_STAR) -> dict[str, Any]:
    from ._common import load_mapping

    return load_mapping(path, source=str(path))


def collect_live_metrics(repo_root: str | Path = ".") -> dict[str, Any]:
    """Metrics derived only from repository state, so renders are reproducible."""
    root = Path(repo_root)
    sources = python_files(root, excluded_dirs=METRIC_EXCLUDED_DIRS)
    tests = [path for path in sources if is_test_filename(Path(path).name)]
    units: dict[str, int] = {}
    units_path = root / DEFAULT_UNITS_PATH
    if units_path.exists():
        try:
            config = load_boundary_config(units_path)
        except ConfigError:
            config = None
        if config is not None:
            counts = dict.fromkeys(config.units, 0)
            for path in sources:
                unit = unit_for_path(path, config)
                if unit is not None:
                    counts[unit.name] += 1
            units = {name: counts[name] for name in sorted(counts)}
    return {
        "git_head": _git_head(root),
        "python_files": len(sources),
        "test_files": len(tests),
        "units": units,
    }


def _git_head(root: Path) -> str:
    try:
        return subprocess.check_output(
            ["git", "rev-parse", "HEAD"],
            cwd=root,
            stderr=subprocess.DEVNULL,
            text=True,
        ).strip()[:12]
    except (subprocess.CalledProcessError, FileNotFoundError, OSError):
        return "unknown"


def projection_fingerprint(payload: dict[str, Any], metrics: dict[str, Any]) -> str:
    canonical = json.dumps(
        {"north_star": payload, "metrics": metrics},
        sort_keys=True,
        separators=(",", ":"),
        default=str,
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:16]


def render_html(
    payload: dict[str, Any],
    metrics: dict[str, Any],
    *,
    css: str = DEFAULT_CSS,
    js: str = DEFAULT_JS,
) -> str:
    """Pure projection from YAML + metrics + assets to a self-contained HTML page."""
    title = str(payload.get("title") or "Architecture")
    summary = str(payload.get("summary") or "")
    fingerprint = projection_fingerprint(payload, metrics)
    views = [view for view in payload.get("views") or [] if isinstance(view, dict)]
    gaps = [gap for gap in payload.get("gaps") or [] if isinstance(gap, dict)]
    work_items = [item for item in payload.get("work_items") or [] if isinstance(item, dict)]

    tabs: list[dict[str, str]] = []
    for index, view in enumerate(views):
        view_id = str(view.get("id") or f"view{index}")
        tabs.append({"id": _slug(view_id), "label": str(view.get("label") or view_id)})
    if gaps:
        tabs.append({"id": "gaps", "label": str(payload.get("gaps_label") or "Gaps")})

    parts: list[str] = []
    parts.append("<!DOCTYPE html>")
    parts.append('<html lang="en">')
    parts.append("<head>")
    parts.append('<meta charset="UTF-8">')
    parts.append('<meta name="viewport" content="width=device-width, initial-scale=1.0">')
    parts.append(f"<title>{_esc(title)}</title>")
    parts.append("<style>")
    parts.append(css)
    parts.append("</style>")
    parts.append("</head>")
    parts.append("<body>")
    parts.append('<div class="wrap">')
    parts.append('<header class="page">')
    parts.append(f"  <h1>{_esc(title)}</h1>")
    if summary:
        parts.append(f"  <p>{_esc(summary)}</p>")
    parts.append(
        "  <div class=\"meta\">git "
        f"{_esc(metrics.get('git_head', 'unknown'))} &middot; source fingerprint "
        f"{_esc(fingerprint)}</div>"
    )
    parts.append('  <div class="stats">')
    for key, value in sorted(metrics.items()):
        if key == "units":
            continue
        parts.append(f'    <span class="stat">{_esc(key)}: {_esc(value)}</span>')
    for name, count in sorted((metrics.get("units") or {}).items()):
        parts.append(f'    <span class="stat">{_esc(name)}: {_esc(count)} files</span>')
    parts.append("  </div>")
    parts.append("</header>")
    parts.append(_render_legend())
    parts.append('<div class="tabs">')
    for index, tab in enumerate(tabs):
        active = " active" if index == 0 else ""
        parts.append(
            f'  <button class="tab{active}" data-view="{_esc(tab["id"])}">{_esc(tab["label"])}</button>'
        )
    parts.append("</div>")
    parts.append("<main>")
    for index, view in enumerate(views):
        view_id = _slug(str(view.get("id") or f"view{index}"))
        active = " active" if index == 0 else ""
        parts.append(f'<section class="view{active}" id="{_esc(view_id)}">')
        for section in view.get("sections") or []:
            if isinstance(section, dict):
                parts.append(_render_section(section))
        parts.append("</section>")
    if gaps:
        active = " active" if not views else ""
        parts.append(f'<section class="view{active}" id="gaps">')
        parts.append(_render_gaps(gaps))
        parts.append(_render_work_items(work_items))
        parts.append("</section>")
    parts.append("</main>")
    parts.append(
        "<footer>Generated by <code>arch-check diagram</code> from "
        f"<code>{_esc(DEFAULT_NORTH_STAR)}</code> and live repository metrics. "
        "Edit the YAML, not this HTML. Verify with <code>arch-check diagram --check</code>.</footer>"
    )
    parts.append("</div>")
    parts.append('<div id="tipbox" role="tooltip"></div>')
    parts.append("<script>")
    parts.append(js)
    parts.append("</script>")
    parts.append("</body>")
    parts.append("</html>")
    return "\n".join(parts) + "\n"


def _render_legend() -> str:
    rows = [
        ("ok", "In place and enforced"),
        ("built", "Built, not yet enforced"),
        ("partial", "Partial, needs work"),
        ("missing", "Missing, needs addition"),
    ]
    parts = ['<div class="legend">']
    for status, label in rows:
        parts.append(
            f'  <span class="chip {status}"><span class="dot"></span>{_esc(label)}</span>'
        )
    parts.append('  <span class="hint">Hover or tap a card: tier, current state, and why.</span>')
    parts.append("</div>")
    return "\n".join(parts)


def _render_section(section: dict[str, Any]) -> str:
    parts = ['  <div class="band">']
    parts.append('    <div class="band-head">')
    title = _esc(section.get("title", ""))
    subtitle = section.get("subtitle", "")
    parts.append(f"      <h2>{title}</h2>")
    if subtitle:
        parts.append(f'      <span class="sub">{_esc(subtitle)}</span>')
    parts.append("    </div>")
    parts.append('    <div class="boxes">')
    for unit in section.get("units") or []:
        if isinstance(unit, dict):
            parts.append(_render_unit(unit))
    parts.append("    </div>")
    parts.append("  </div>")
    return "\n".join(parts)


def _render_unit(unit: dict[str, Any]) -> str:
    status = _status_class(unit.get("status"))
    title = str(unit.get("title") or unit.get("id") or "")
    subtitle = str(unit.get("subtitle") or "")
    tip_lines: list[str] = []
    tier = unit.get("tier")
    if tier:
        tip_lines.append(f'<p><span class="t-lab l-tier">tier</span>{_esc(tier)}</p>')
    detail = unit.get("detail")
    if detail:
        tip_lines.append(f"<p>{_esc(detail)}</p>")
    why = unit.get("why")
    if why:
        tip_lines.append(
            f'<p><span class="t-lab l-why">why</span>{_esc(why)}</p>'
        )
    for entry in unit.get("evidence") or []:
        if isinstance(entry, dict):
            kind, value = _evidence_label(entry)
            tip_lines.append(
                f'<p><span class="t-lab l-ev">evidence</span>'
                f"<code>{_esc(kind)}: {_esc(value)}</code></p>"
            )
    tip = ""
    if tip_lines:
        tip = (
            '      <div class="tip">'
            f'<div class="t-title">{_esc(title)}</div>'
            + "".join(tip_lines)
            + "</div>"
        )
    body = [f'      <div class="box {status}">']
    body.append(f"        {_esc(title)}")
    if subtitle:
        body.append(f"        <small>{_esc(subtitle)}</small>")
    if tip:
        body.append(tip)
    body.append("      </div>")
    return "\n".join(body)


def _render_gaps(gaps: list[dict[str, Any]]) -> str:
    parts = ["  <table>"]
    parts.append(
        "    <thead><tr><th>#</th><th>Gap</th><th>Status</th><th>Problem</th>"
        "<th>Fix</th></tr></thead>"
    )
    parts.append("    <tbody>")
    for gap in gaps:
        status = _status_class(gap.get("status"))
        parts.append(
            "      <tr>"
            f"<td><code>{_esc(gap.get('id', ''))}</code></td>"
            f"<td>{_esc(gap.get('title', ''))}</td>"
            f'<td><span class="chip {status}"><span class="dot"></span>'
            f"{_esc(STATUS_LABELS.get(status, status))}</span></td>"
            f"<td>{_esc(gap.get('problem', ''))}</td>"
            f"<td>{_esc(gap.get('fix', ''))}</td>"
            "</tr>"
        )
    parts.append("    </tbody>")
    parts.append("  </table>")
    return "\n".join(parts)


def _render_work_items(items: list[dict[str, Any]]) -> str:
    if not items:
        return ""
    parts = ["  <table>"]
    parts.append(
        "    <thead><tr><th>#</th><th>Work item</th><th>Status</th><th>Evidence</th></tr></thead>"
    )
    parts.append("    <tbody>")
    for item in items:
        status = _status_class(item.get("status"))
        evidence = item.get("evidence") or []
        rendered: list[str] = []
        for entry in evidence:
            if isinstance(entry, dict):
                kind, value = _evidence_label(entry)
                rendered.append(f"<code>{_esc(kind)}: {_esc(value)}</code>")
        parts.append(
            "      <tr>"
            f"<td><code>{_esc(item.get('id', ''))}</code></td>"
            f"<td>{_esc(item.get('title', ''))}</td>"
            f'<td><span class="chip {status}"><span class="dot"></span>'
            f"{_esc(STATUS_LABELS.get(status, status))}</span></td>"
            f"<td>{'<br>'.join(rendered)}</td>"
            "</tr>"
        )
    parts.append("    </tbody>")
    parts.append("  </table>")
    return "\n".join(parts)


def write_diagram(
    *,
    repo_root: str | Path = ".",
    north_star_path: str | Path = DEFAULT_NORTH_STAR,
    output_path: str | Path = DEFAULT_OUTPUT_PATH,
    metrics: dict[str, Any] | None = None,
    css_path: str | Path | None = None,
    js_path: str | Path | None = None,
) -> Path:
    root = Path(repo_root)
    payload = load_north_star(north_star_path)
    resolved_metrics = metrics if metrics is not None else collect_live_metrics(root)
    target = _resolve(root, output_path)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(
        render_html(payload, resolved_metrics, **_asset_kwargs(css_path, js_path)),
        encoding="utf-8",
    )
    return target


def check_diagram(
    *,
    repo_root: str | Path = ".",
    north_star_path: str | Path = DEFAULT_NORTH_STAR,
    output_path: str | Path = DEFAULT_OUTPUT_PATH,
    metrics: dict[str, Any] | None = None,
    css_path: str | Path | None = None,
    js_path: str | Path | None = None,
) -> tuple[int, str]:
    """Return (exit_code, report). ``0`` means the committed HTML is the exact projection."""
    root = Path(repo_root)
    payload = load_north_star(north_star_path)
    resolved_metrics = metrics if metrics is not None else collect_live_metrics(root)
    target = _resolve(root, output_path)
    actual = target.read_text(encoding="utf-8") if target.exists() else ""
    expected = render_html(payload, resolved_metrics, **_asset_kwargs(css_path, js_path))
    if actual == expected:
        return 0, f"ok: {output_path} matches the current projection"
    diff = list(
        difflib.unified_diff(
            actual.splitlines(),
            expected.splitlines(),
            fromfile=str(output_path),
            tofile=f"{output_path} (generated)",
            lineterm="",
        )
    )[:40]
    report = "\n".join(
        ["stale: the committed diagram is not the projection of north_star.yaml + metrics"]
        + diff
        + ["Run `arch-check diagram` to regenerate."]
    )
    return 1, report


def _read_asset(path: str | Path | None) -> str:
    if path is None:
        return ""
    target = Path(path)
    return target.read_text(encoding="utf-8") if target.exists() else ""


def _asset_kwargs(
    css_path: str | Path | None,
    js_path: str | Path | None,
) -> dict[str, str]:
    kwargs: dict[str, str] = {}
    if css_path is not None:
        kwargs["css"] = _read_asset(css_path)
    if js_path is not None:
        kwargs["js"] = _read_asset(js_path)
    return kwargs


def _evidence_label(entry: dict[str, Any]) -> tuple[str, Any]:
    for key in ("path", "test"):
        if key in entry:
            return key, entry[key]
    kind = next(iter(entry), "evidence")
    return kind, entry[kind]


def _resolve(root: Path, value: str | Path) -> Path:
    candidate = Path(value)
    return candidate if candidate.is_absolute() else root / candidate


def _status_class(value: Any) -> str:
    text = str(value or "neutral").strip().lower()
    return text if text in STATUS_CLASSES else "neutral"


def _slug(value: str) -> str:
    cleaned = "".join(ch if ch.isalnum() else "-" for ch in value.lower())
    while "--" in cleaned:
        cleaned = cleaned.replace("--", "-")
    return cleaned.strip("-") or "view"


def _esc(value: Any) -> str:
    return html.escape(str(value), quote=True)
