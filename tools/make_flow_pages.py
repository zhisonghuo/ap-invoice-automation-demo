"""Build the interactive flow pages (zoom, pan, full screen) from docs/business-flow.md and docs/technical-flow.md.

  python tools/make_flow_pages.py

The Markdown pages are the source: GitHub shows them with their diagrams. The HTML pages are for a browser or a website.
"""
from __future__ import annotations

import html
import re
from pathlib import Path

import markdown

ROOT = Path(__file__).resolve().parent.parent
DOCS = ROOT / "docs"
PAGES = ("business-flow", "technical-flow")
REPO = "https://github.com/zhisonghuo/ap-invoice-automation-demo/blob/main/"
DIAGRAM = re.compile(r"```mermaid\n(.*?)```", re.S)
GITHUB_ONLY = re.compile(r"%% empty corner.*?class Z space\n", re.S)  # room for GitHub's own zoom buttons
LEGEND = {"people": "People", "auto": "Automation and Teams", "ai": "AI", "rules": "Rules", "store": "Storage and log",
          "ext": "Xero", "email": "Email", "alert": "Reminder or alert", "done": "End", "decision": "Decision"}
BUTTONS = "".join(f'<button class="{name}{" wide" if len(text) == 3 and text.isascii() else ""}" title="{title}">{text}</button>' for name, title, text in (
    ("zoomIn", "Zoom in", "+"), ("zoomOut", "Zoom out", "−"), ("zoomFit", "Fit", "FIT"), ("zoomReset", "Reset", "1:1"), ("zoomFull", "Full screen", "⛶")))


def diagrams(text: str) -> list[str]:
    return [GITHUB_ONLY.sub("", d) for d in DIAGRAM.findall(text)]


def panel(source: str) -> str:
    colours = re.findall(r"classDef (\w+) .*?stroke:(#\w+)", source)
    legend = "".join(f'<span><i class="dot" style="background:{colour}"></i> {LEGEND[name]}</span>' for name, colour in colours if name in LEGEND)
    return (f'<div class="legend">{legend}</div>\n<div class="diagram"><div class="zoom-ctrl">{BUTTONS}</div>'
            f'<div class="zoom-hint">Scroll to zoom &middot; drag to pan</div>\n<pre class="mermaid">\n{html.escape(source, quote=False)}</pre></div>')


def link(match: re.Match) -> str:
    """The two flow pages link to each other; everything else lives in the repo."""
    target = match[1]
    if target.startswith("http"):
        return match[0]
    if target.removesuffix(".md") in PAGES:
        return f'href="{target.removesuffix(".md")}.html"'
    return f'href="{REPO}{target[3:] if target.startswith("../") else "docs/" + target}"'


def build(name: str) -> str:
    text = (DOCS / f"{name}.md").read_text(encoding="utf-8")
    title, rest = text.split("\n", 1)
    lead, rest = rest.split("\n## ", 1)
    parts = [panel(d) for d in diagrams(rest)]
    to_html = lambda t: re.sub(r'href="([^"]+)"', link, markdown.markdown(t, extensions=["tables", "sane_lists"]))  # noqa: E731
    content = to_html(DIAGRAM.sub("DIAGRAM-HERE\n", "## " + rest))
    for part in parts:
        content = content.replace("<p>DIAGRAM-HERE</p>", part, 1)
    page = (ROOT / "tools" / "flow_page_template.html").read_text(encoding="utf-8")
    for key, value in {"title": title.lstrip("# "), "source": f"{name}.md", "lead": to_html(lead.strip()), "content": content}.items():
        page = page.replace("{{" + key + "}}", value)
    return page


if __name__ == "__main__":
    for page_name in PAGES:
        (DOCS / f"{page_name}.html").write_text(build(page_name), encoding="utf-8", newline="\n")
        print(f"wrote docs/{page_name}.html")
