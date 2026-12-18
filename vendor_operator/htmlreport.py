"""Render the statement markdown as one self-contained HTML page.

Handles the small subset the statements use: headings, paragraphs, bullet
lists, pipe tables, **bold** and `code`. Every line is HTML-escaped before any
markup is added, so SKU names or cities from a brand's files cannot inject HTML.
"""

from __future__ import annotations

import html
import re

CSS = """
:root{--ink:#16181d;--muted:#5b6170;--line:#e3e5ea;--bg:#fafaf7;--accent:#0f6b4f;--warn:#9a3b00}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--ink);
font:15px/1.55 -apple-system,BlinkMacSystemFont,"Segoe UI",Roboto,sans-serif}
main{max-width:1040px;margin:0 auto;padding:40px 24px 64px}
h1{font-size:28px;margin:0 0 16px}h2{font-size:18px;margin:32px 0 8px;padding-top:16px;border-top:1px solid var(--line)}
p{margin:8px 0}strong{color:var(--accent)}code{font:12px ui-monospace,Menlo,monospace;background:#eef0f3;
padding:1px 4px;border-radius:4px;word-break:break-all}
table{border-collapse:collapse;width:100%;margin:8px 0;background:#fff;border:1px solid var(--line)}
th,td{padding:8px 10px;border-bottom:1px solid var(--line);text-align:left;vertical-align:top}
th{font-size:12px;text-transform:uppercase;letter-spacing:.04em;color:var(--muted);background:#f4f5f7}
td.num,th.num{text-align:right;font-variant-numeric:tabular-nums;white-space:nowrap}
ul{padding-left:20px;color:var(--muted)}footer{margin-top:40px;color:var(--muted);font-size:13px}
"""


def _inline(text: str) -> str:
    out = html.escape(text, quote=False)
    out = re.sub(r"\*\*(.+?)\*\*", r"<strong>\1</strong>", out)
    return re.sub(r"`([^`]+)`", r"<code>\1</code>", out)


def _cells(line: str) -> list[str]:
    return [c.strip() for c in line.strip().strip("|").split("|")]


def _table(rows: list[str]) -> str:
    header, align, body = _cells(rows[0]), _cells(rows[1]) if len(rows) > 1 else [], rows[2:]
    num = [a.endswith(":") for a in align] + [False] * len(header)
    cls = lambda i: ' class="num"' if num[i] else ""
    out = ["<table><thead><tr>"] + [f"<th{cls(i)}>{_inline(h)}</th>" for i, h in enumerate(header)]
    out.append("</tr></thead><tbody>")
    for r in body:
        out.append("<tr>" + "".join(f"<td{cls(i)}>{_inline(c)}</td>" for i, c in enumerate(_cells(r))) + "</tr>")
    return "".join(out) + "</tbody></table>"


def to_html(markdown: str, title: str) -> str:
    blocks: list[str] = []
    lines = markdown.splitlines()
    i = 0
    while i < len(lines):
        line = lines[i]
        if line.startswith("|"):
            j = i
            while j < len(lines) and lines[j].startswith("|"):
                j += 1
            blocks.append(_table(lines[i:j]))
            i = j
            continue
        if line.startswith("- "):
            j = i
            while j < len(lines) and lines[j].startswith("- "):
                j += 1
            blocks.append("<ul>" + "".join(f"<li>{_inline(l[2:])}</li>" for l in lines[i:j]) + "</ul>")
            i = j
            continue
        if line.startswith("## "):
            blocks.append(f"<h2>{_inline(line[3:])}</h2>")
        elif line.startswith("# "):
            blocks.append(f"<h1>{_inline(line[2:])}</h1>")
        elif line.strip():
            blocks.append(f"<p>{_inline(line)}</p>")
        i += 1
    return ("<!doctype html><html lang=\"en\"><head><meta charset=\"utf-8\">"
            "<meta name=\"viewport\" content=\"width=device-width,initial-scale=1\">"
            f"<title>{html.escape(title)}</title><style>{CSS}</style></head><body><main>"
            + "\n".join(blocks)
            + "<footer>Q-Comm Shelf Guard</footer></main></body></html>")
