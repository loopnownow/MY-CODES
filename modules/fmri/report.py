"""Minimal HTML reports for QC and group tables.

The reports are deliberately dependency-free (no plotting library): QC numbers,
inference statements and tables are rendered as escaped HTML so a report can be
opened without a notebook.  Figures can be added later by the report entry
point without changing the contract here.
"""

from __future__ import annotations

from html import escape
from pathlib import Path
from typing import Any, Mapping

import pandas as pd

_STYLE = """
body { font-family: -apple-system, Segoe UI, Arial, sans-serif; margin: 2rem auto; max-width: 980px; color: #1f2328; }
h1 { font-size: 1.5rem; border-bottom: 1px solid #d0d7de; padding-bottom: .4rem; }
h2 { font-size: 1.15rem; margin-top: 1.6rem; }
table { border-collapse: collapse; margin: .6rem 0; font-size: .9rem; }
th, td { border: 1px solid #d0d7de; padding: .3rem .5rem; text-align: left; }
th { background: #f6f8fa; }
code { background: #f6f8fa; padding: .1rem .25rem; }
.note { color: #57606a; }
"""


def _render_value(value: Any) -> str:
    if isinstance(value, Mapping):
        rows = "".join(
            f"<tr><th>{escape(str(k))}</th><td>{_render_value(v)}</td></tr>" for k, v in value.items()
        )
        return f"<table>{rows}</table>"
    if isinstance(value, (list, tuple)):
        items = "".join(f"<li>{_render_value(v)}</li>" for v in value)
        return f"<ul>{items}</ul>"
    if isinstance(value, float):
        return escape(f"{value:.4g}")
    return escape(str(value))


def render_qc_report(payload: Mapping[str, Any], title: str = "rs-fMRI QC") -> str:
    sections = "".join(
        f"<h2>{escape(str(section))}</h2>{_render_value(content)}" for section, content in payload.items()
    )
    return (
        "<!DOCTYPE html>\n<html lang=\"en\"><head><meta charset=\"utf-8\">"
        f"<title>{escape(title)}</title><style>{_STYLE}</style></head><body>"
        f"<h1>{escape(title)}</h1>{sections}"
        "<p class=\"note\">Motion is reported, not scrubbed. Smoothing applies to metric maps only.</p>"
        "</body></html>\n"
    )


def render_table_report(
    title: str,
    tables: Mapping[str, pd.DataFrame],
    inference: str = "",
    note: str = "",
) -> str:
    blocks = []
    for name, table in tables.items():
        blocks.append(f"<h2>{escape(str(name))}</h2>")
        blocks.append(table.to_html(index=False, border=0, escape=True, na_rep="NA"))
    header = f"<h1>{escape(title)}</h1>"
    inference_html = f"<p><strong>Inference:</strong> {escape(inference)}</p>" if inference else ""
    note_html = f"<p class=\"note\">{escape(note)}</p>" if note else ""
    return (
        "<!DOCTYPE html>\n<html lang=\"en\"><head><meta charset=\"utf-8\">"
        f"<title>{escape(title)}</title><style>{_STYLE}</style></head><body>"
        f"{header}{inference_html}{''.join(blocks)}{note_html}</body></html>\n"
    )


def write_report(html: str, path: str | Path) -> Path:
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(html, encoding="utf-8")
    return target
