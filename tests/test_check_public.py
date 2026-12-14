"""Tests for tools/check_public.py — the gate that runs before every push to the public repo."""
from pathlib import Path

import pytest

from tools.check_public import main


@pytest.fixture
def tree(tmp_path: Path):
    """A fake repo folder plus an empty private deny-list outside it."""
    repo = tmp_path / "repo"
    repo.mkdir()
    deny = tmp_path / "denylist.txt"
    deny.write_text("", encoding="utf-8")

    def run(files: dict[str, str], deny_terms: list[str] | None = None) -> int:
        for name, text in files.items():
            p = repo / name
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(text, encoding="utf-8")
        if deny_terms:
            deny.write_text("\n".join(deny_terms), encoding="utf-8")
        return main(["--path", str(repo), "--denylist", str(deny)])

    return run


def test_flags_tenant_upn(tree, capsys):
    assert tree({"notes.md": "Approver: someone@contoso.onmicrosoft.com\n"}) == 1  # public-check: ignore
    assert "notes.md:1" in capsys.readouterr().out


def test_flags_dataverse_url(tree):
    assert tree({"flow.json": '{"url": "https://myorg.crm5.dynamics.com/api/data"}'}) == 1  # public-check: ignore


def test_flags_sharepoint_host(tree):
    assert tree({"a.json": '"site": "https://contoso.sharepoint.com/sites/AP"'}) == 1  # public-check: ignore


def test_flags_function_key(tree):
    assert tree({"call.http": "POST https://x.azurewebsites.net/api/validate?code=AbCdEf0123456789_-AbCdEf0123==\n"}) == 1  # public-check: ignore


def test_flags_client_secret_value(tree):
    assert tree({"cfg.py": 'client_secret = "s3cr3tValueThatIsLong1234"\n'}) == 1  # public-check: ignore


def test_flags_private_key(tree):
    assert tree({"key.pem": "-----BEGIN RSA PRIVATE KEY-----\nabc\n"}) == 1  # public-check: ignore


def test_flags_denylist_name_case_insensitive(tree, capsys):
    assert tree({"readme.md": "Built for ACME Widgets last year\n"}, deny_terms=["acme widgets"]) == 1
    assert "denylist" in capsys.readouterr().out


def test_flags_denylist_term_in_filename(tree):
    assert tree({"acme-invoice.md": "clean text\n"}, deny_terms=["acme"]) == 1


def test_denylist_ignores_blank_and_comment_lines(tree):
    assert tree({"readme.md": "clean text\n"}, deny_terms=["# client names", "", "   "]) == 0


def test_clean_file_passes(tree, capsys):
    assert tree({"readme.md": "Synthetic AP demo. Mailbox: ap-invoices@<tenant>.onmicrosoft.com\n"}) == 0
    assert capsys.readouterr().out.strip().endswith("clean")


def test_ignores_env_example_empty_values(tree):
    assert tree({".env.example": "XERO_CLIENT_ID=\nXERO_CLIENT_SECRET=\nFUNC_KEY=\n"}) == 0


def test_ignore_marker_skips_only_that_line(tree, capsys):
    text = (
        'example = "someone@contoso.onmicrosoft.com"  # public-check: ignore\n'
        'real = "someone@contoso.onmicrosoft.com"\n'  # public-check: ignore
    )
    assert tree({"t.py": text}) == 1
    out = capsys.readouterr().out
    assert "t.py:2" in out and "t.py:1" not in out


def test_skips_git_and_workspace_dirs(tree):
    assert tree({
        ".git/config": "url = https://someone@contoso.onmicrosoft.com",  # public-check: ignore
        ".superpowers/sdd/x.md": "someone@contoso.onmicrosoft.com",  # public-check: ignore
    }) == 0


@pytest.mark.parametrize("field", ["Country", "City", "Line1", "PostalCode", "StateOrProvince", "Telephone1", "EMailAddress"])
def test_flags_a_publisher_contact_field_with_a_value(tree, capsys, field):
    """A solution export carries the publisher's address: it must be empty in a public repo."""
    assert tree({"solution/Other/Solution.xml": f"<Address>\n  <{field}>Somewhere</{field}>\n</Address>\n"}) == 1
    assert "Solution.xml:2: publisher contact detail" in capsys.readouterr().out


def test_empty_publisher_contact_fields_are_fine(tree):
    xml = '<City xsi:nil="true"></City>\n<Country></Country>\n<EMailAddress xsi:nil="true"></EMailAddress>\n<AddressNumber>1</AddressNumber>\n'
    assert tree({"solution/Other/Solution.xml": xml}) == 0
