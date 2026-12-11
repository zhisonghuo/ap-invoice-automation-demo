"""Xero sign-in helpers: sign-in link, organisation pick, private .env updates."""
from urllib.parse import parse_qs, urlparse

import pytest

from tools import envfile, xero_auth


def test_scopes_are_the_minimal_granular_set():
    assert set(xero_auth.SCOPES.split()) == {
        "offline_access", "accounting.contacts", "accounting.invoices",
        "accounting.attachments", "accounting.settings",
    }


def test_authorize_url_has_scopes_and_redirect():
    url = xero_auth.authorize_url("CLIENT123", "http://localhost:8765/callback", "state-abc")
    parts = urlparse(url)
    q = {k: v[0] for k, v in parse_qs(parts.query).items()}
    assert f"{parts.scheme}://{parts.netloc}{parts.path}" == "https://login.xero.com/identity/connect/authorize"
    assert q == {
        "response_type": "code",
        "client_id": "CLIENT123",
        "redirect_uri": "http://localhost:8765/callback",
        "scope": xero_auth.SCOPES,
        "state": "state-abc",
    }


def test_pick_tenant_prefers_demo_company():
    connections = [
        {"tenantId": "t-trial", "tenantName": "AP Automation Demo", "tenantType": "ORGANISATION"},
        {"tenantId": "t-demo", "tenantName": "Demo Company (AU)", "tenantType": "ORGANISATION"},
    ]
    assert xero_auth.pick_tenant(connections) == ("t-demo", "Demo Company (AU)")


def test_pick_tenant_without_demo_company_raises():
    with pytest.raises(RuntimeError, match="Demo Company"):
        xero_auth.pick_tenant([{"tenantId": "x", "tenantName": "Real Pty Ltd", "tenantType": "ORGANISATION"}])


def test_set_env_value_replaces_existing_key(tmp_path):
    f = tmp_path / ".env"
    f.write_text("A=1\nXERO_REFRESH_TOKEN=old\nB=2\n", encoding="utf-8")
    envfile.set_value(f, "XERO_REFRESH_TOKEN", "new")
    assert f.read_text(encoding="utf-8") == "A=1\nXERO_REFRESH_TOKEN=new\nB=2\n"


def test_set_env_value_appends_missing_key(tmp_path):
    f = tmp_path / ".env"
    f.write_text("A=1\n", encoding="utf-8")
    envfile.set_value(f, "XERO_TENANT_ID", "t-demo")
    assert envfile.read(f) == {"A": "1", "XERO_TENANT_ID": "t-demo"}


def test_read_env_ignores_comments_and_blank_lines(tmp_path):
    f = tmp_path / ".env"
    f.write_text("﻿# comment\n\nA=1\nURL=https://x/y?a=b\n", encoding="utf-8")
    assert envfile.read(f) == {"A": "1", "URL": "https://x/y?a=b"}
