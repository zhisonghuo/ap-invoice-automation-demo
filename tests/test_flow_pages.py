import html
import re

import pytest

from flows import approval, intake, posting, query, recheck, validation
from tools import make_flow_pages as pages


@pytest.mark.parametrize("name", pages.PAGES)
def test_the_html_page_is_up_to_date(name):
    """Change docs/<name>.md, then run python tools/make_flow_pages.py."""
    assert (pages.DOCS / f"{name}.html").read_text(encoding="utf-8") == pages.build(name)


@pytest.mark.parametrize("name", pages.PAGES)
def test_every_diagram_and_link_survives(name):
    source, page = (pages.DOCS / f"{name}.md").read_text(encoding="utf-8"), pages.build(name)
    shown = [html.unescape(d) for d in re.findall(r'<pre class="mermaid">\n(.*?)</pre>', page, re.S)]
    assert shown == pages.diagrams(source) and shown
    assert "~~~" not in page  # the empty corner for GitHub's buttons would spoil the layout here
    assert "DIAGRAM-HERE" not in page and "{{" not in page
    for target in re.findall(r"\]\(([^)#]+)", source):
        assert (pages.DOCS / target).resolve().exists(), target


def test_the_technical_page_names_every_flow():
    text = (pages.DOCS / "technical-flow.md").read_text(encoding="utf-8")
    assert all(f"⚙️ {flow.NAME}<br/>" in text for flow in (intake, validation, approval, query, posting, recheck))
