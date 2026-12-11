"""Xero OAuth 2.0 (authorization code flow) for the demo's local scripts.

  python tools/xero_auth.py login   one-time sign-in: prints the Xero sign-in link, waits on
                                    http://localhost:8765/callback, saves XERO_REFRESH_TOKEN
                                    and XERO_TENANT_ID to the private .env file
  python tools/xero_auth.py check   refreshes the token and reads the organisation name

Other scripts call get_session() -> (requests.Session, tenant_id). Xero rotates refresh tokens:
every refresh returns a new one, which is saved straight back to .env.
"""
from __future__ import annotations

import http.server
import secrets
import sys
import threading
import urllib.parse
from pathlib import Path

import requests

try:
    from tools import envfile
except ImportError:  # run as a script: python tools/xero_auth.py
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
    from tools import envfile

AUTHORIZE_URL = "https://login.xero.com/identity/connect/authorize"
TOKEN_URL = "https://identity.xero.com/connect/token"
CONNECTIONS_URL = "https://api.xero.com/connections"
API_BASE = "https://api.xero.com/api.xro/2.0/"
REDIRECT_URI = "http://localhost:8765/callback"
# Granular scopes (apps created after 2 March 2026). PurchaseOrders sit under accounting.invoices;
# Items and TaxRates under accounting.settings.
SCOPES = "offline_access accounting.contacts accounting.invoices accounting.attachments accounting.settings"


def authorize_url(client_id: str, redirect_uri: str, state: str) -> str:
    query = urllib.parse.urlencode({
        "response_type": "code", "client_id": client_id, "redirect_uri": redirect_uri,
        "scope": SCOPES, "state": state,
    })
    return f"{AUTHORIZE_URL}?{query}"


def pick_tenant(connections: list[dict]) -> tuple[str, str]:
    for c in connections:
        if c.get("tenantType") == "ORGANISATION" and c.get("tenantName", "").startswith("Demo Company"):
            return c["tenantId"], c["tenantName"]
    raise RuntimeError("No Demo Company connection found. Sign in again and pick Demo Company (AU).")


def _token_request(client_id: str, client_secret: str, data: dict) -> dict:
    r = requests.post(TOKEN_URL, data=data, auth=(client_id, client_secret), timeout=60)
    if r.status_code != 200:
        raise RuntimeError(f"Xero token request failed: HTTP {r.status_code} {r.text[:200]}")
    return r.json()


def _wait_for_code(expected_state: str, timeout: int = 300) -> str:
    result: dict[str, str] = {}

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):  # noqa: N802 (http.server API)
            q = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
            if q.get("state", [""])[0] != expected_state:
                result["error"] = "state mismatch"
            elif "code" in q:
                result["code"] = q["code"][0]
            else:
                result["error"] = q.get("error", ["no code"])[0]
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.end_headers()
            msg = "Signed in. You can close this tab." if "code" in result else f"Sign-in failed: {result.get('error')}"
            self.wfile.write(f"<h2>{msg}</h2>".encode())

        def log_message(self, *args):
            pass

    server = http.server.HTTPServer(("localhost", 8765), Handler)
    server.timeout = timeout
    thread = threading.Thread(target=server.handle_request)
    thread.start()
    thread.join(timeout + 5)
    server.server_close()
    if "code" not in result:
        raise RuntimeError(f"No authorization code received: {result.get('error', 'timed out')}")
    return result["code"]


def login(env_path: Path = envfile.DEFAULT) -> None:
    env = envfile.read(env_path)
    state = secrets.token_urlsafe(16)
    print("Open this link and allow access for Demo Company (AU):", flush=True)
    print(authorize_url(env["XERO_CLIENT_ID"], REDIRECT_URI, state), flush=True)
    code = _wait_for_code(state)
    tokens = _token_request(env["XERO_CLIENT_ID"], env["XERO_CLIENT_SECRET"], {
        "grant_type": "authorization_code", "code": code, "redirect_uri": REDIRECT_URI})
    envfile.set_value(env_path, "XERO_REFRESH_TOKEN", tokens["refresh_token"])
    r = requests.get(CONNECTIONS_URL, headers={"Authorization": f"Bearer {tokens['access_token']}"}, timeout=60)
    r.raise_for_status()
    tenant_id, tenant_name = pick_tenant(r.json())
    envfile.set_value(env_path, "XERO_TENANT_ID", tenant_id)
    print(f"connected: {tenant_name}; saved XERO_REFRESH_TOKEN and XERO_TENANT_ID to .env")


def get_session(env_path: Path = envfile.DEFAULT) -> tuple[requests.Session, str]:
    env = envfile.read(env_path)
    tokens = _token_request(env["XERO_CLIENT_ID"], env["XERO_CLIENT_SECRET"], {
        "grant_type": "refresh_token", "refresh_token": env["XERO_REFRESH_TOKEN"]})
    envfile.set_value(env_path, "XERO_REFRESH_TOKEN", tokens["refresh_token"])  # rotated
    s = requests.Session()
    s.headers.update({
        "Authorization": f"Bearer {tokens['access_token']}",
        "xero-tenant-id": env["XERO_TENANT_ID"],
        "Accept": "application/json",
    })
    return s, env["XERO_TENANT_ID"]


def check() -> None:
    s, _ = get_session()
    r = s.get(API_BASE + "Organisation", timeout=60)
    r.raise_for_status()
    org = r.json()["Organisations"][0]
    print(f"organisation: {org['Name']} | country {org['CountryCode']} | currency {org['BaseCurrency']}")


if __name__ == "__main__":
    {"login": login, "check": check}[sys.argv[1] if len(sys.argv) > 1 else "check"]()
