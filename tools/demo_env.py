"""Shared by reset_demo.py and run_test_set.py: the live demo environment, reached with the settings in the private .env.

Dataverse, Xero, the invoice library (Microsoft Graph) and the shared mailbox (through the demo's own Outlook
connection, so no extra mail permission is needed).
"""
from __future__ import annotations

import base64
import csv
import os
import re
import shutil
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path

import requests
from requests.adapters import HTTPAdapter, Retry

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:  # run as a script
    sys.path.insert(0, str(ROOT))

from setup import dataverse_setup as ds  # noqa: E402
from tools import envfile, xero_auth  # noqa: E402

TEST_SET = ROOT / "test-set"
XERO = xero_auth.API_BASE
GRAPH = "https://graph.microsoft.com/v1.0"
POWER_APPS = "https://api.powerapps.com/providers/Microsoft.PowerApps"
CASE_FILE = re.compile(r"^\d{6}-(T[1-8])(?:\D.*)?\.pdf$", re.I)  # the intake flow puts the time in front


def expected_cases() -> list[dict]:
    """expected.csv, with the reason codes as a list and the total as a number."""
    with (TEST_SET / "expected.csv").open(encoding="utf-8-sig", newline="") as f:
        return [r | {"codes": [c for c in re.split(r"[;, ]+", r["expected_codes"]) if c], "total": float(r["total"])} for r in csv.DictReader(f)]


def case_of_file(name: str) -> str | None:
    found = CASE_FILE.match(name or "")
    return found[1].upper() if found else None


def file_name(row: dict) -> str:
    return (row.get("zhisong_pdfurl") or "").rsplit("/", 1)[-1].replace("%20", " ")


def when(text: str) -> datetime:
    return datetime.fromisoformat(text.replace("Z", "+00:00"))


class Demo:
    def __init__(self) -> None:
        self.env = envfile.read()
        self.http = requests.Session()
        self.http.mount("https://", HTTPAdapter(max_retries=Retry(total=5, backoff_factor=2, status_forcelist=(429, 502, 503), allowed_methods=("GET", "DELETE"))))
        self._dv = self._dv_time = self._xero = self._drive_headers = None

    def token(self, resource: str) -> str:
        env = dict(os.environ, AZURE_CONFIG_DIR=os.path.expanduser(self.env["AZURE_CONFIG_DIR"]))  # never the default az login
        done = subprocess.run([shutil.which("az") or "az.cmd", "account", "get-access-token", "--resource", resource, "--query", "accessToken", "-o", "tsv"],
                              capture_output=True, text=True, env=env)
        if done.returncode:
            raise SystemExit(f"No token for {resource}: {done.stderr.strip()[-300:]}")
        return done.stdout.strip()

    # Dataverse
    @property
    def dv(self) -> ds.Dataverse:
        if not self._dv or time.monotonic() - self._dv_time > 1800:  # tokens last about an hour
            self._dv, self._dv_time = ds.Dataverse(self.env["DATAVERSE_URL"], self.env["AZURE_CONFIG_DIR"]), time.monotonic()
        return self._dv

    def read(self, path: str) -> list[dict]:
        for attempt in range(6):
            try:
                return self.dv.get_all(path.replace(" ", "%20"))
            except OSError:  # dropped connection
                time.sleep(2 ** attempt)
        raise SystemExit("Dataverse cannot be reached.")

    def rows(self) -> list[dict]:
        return self.read("zhisong_invoices?$orderby=createdon asc")

    def logs(self, invoice_id: str) -> list[dict]:
        """The decision log of one invoice, oldest first, with readable steps and real times."""
        found = self.read(f"zhisong_invoicedecisionlogs?$filter=_zhisong_invoice_value eq {invoice_id}&$orderby=createdon asc")
        return [{"id": r["zhisong_invoicedecisionlogid"], "step": ds.DECISION_STEPS[r["zhisong_step"] - ds.OPTION_PREFIX * 10_000], "name": r["zhisong_name"] or "",
                 "codes": r["zhisong_reasoncodes"] or "", "comment": r["zhisong_comment"] or "", "at": when(r["createdon"])} for r in found]

    @staticmethod
    def status(row: dict) -> str:
        return ds.INVOICE_STATUS[row["zhisong_status"] - ds.OPTION_PREFIX * 10_000]

    # Xero
    @property
    def xero(self) -> requests.Session:
        if not self._xero or time.monotonic() - self._xero_time > 1500:  # 30 minute tokens
            self._xero, _ = xero_auth.get_session()
            self._xero.mount("https://", self.http.get_adapter("https://"))
            self._xero_time = time.monotonic()
        return self._xero

    def bills(self, numbers: list[str]) -> list[dict]:
        r = self.xero.get(XERO + "Invoices", params={"InvoiceNumbers": ",".join(numbers), "where": 'Type=="ACCPAY"', "page": 1}, timeout=60)
        r.raise_for_status()
        return r.json()["Invoices"]

    def xero_status(self, resource: str, record_id: str, status: str) -> None:
        r = self.xero.post(f"{XERO}{resource}/{record_id}", json={"Status": status}, timeout=60)
        if not r.ok:
            raise SystemExit(f"Xero refused {status} for {resource}/{record_id}: HTTP {r.status_code} {r.text[:300]}")

    # Invoice library
    def _drive(self, method: str, path: str) -> requests.Response:
        if not self._drive_headers:
            self._drive_headers = {"Authorization": "Bearer " + self.token("https://graph.microsoft.com")}
        r = self.http.request(method, path if path.startswith("https://") else f"{GRAPH}/drives/{self.env['LIBRARY_DRIVE_ID']}/{path}", headers=self._drive_headers, timeout=60)
        r.raise_for_status()
        return r

    def files(self, folder: str = "root", path: str = "") -> list[dict]:
        """Every file in the library: id, name and folder path."""
        out, url = [], f"{folder}/children?$select=id,name,folder&$top=200"
        while url:
            page = self._drive("GET", url).json()
            for child in page["value"]:
                if "folder" in child:
                    out += self.files(f"items/{child['id']}", f"{path}/{child['name']}".strip("/"))
                else:
                    out.append({"id": child["id"], "name": child["name"], "folder": path})
            url = page.get("@odata.nextLink")
        return out

    def delete_file(self, file_id: str) -> None:
        self._drive("DELETE", f"items/{file_id}")  # goes to the site's recycle bin

    # Shared mailbox
    def send_invoice(self, case: str, pdf: Path) -> None:
        environment = self.dv.call("GET", "RetrieveCurrentOrganization(AccessType=Microsoft.Dynamics.CRM.EndpointAccessType'Default')")["Detail"]["EnvironmentId"]
        api = self.http.get(f"{POWER_APPS}/apis/shared_office365", params={"api-version": "2016-11-01", "$filter": f"environment eq '{environment}'"},
                            headers={"Authorization": "Bearer " + self.token("https://service.powerapps.com/")}, timeout=90)
        api.raise_for_status()
        r = self.http.post(f"{api.json()['properties']['runtimeUrls'][0]}/{self.env['CONN_OFFICE365']}/v2/Mail", timeout=120,
                           headers={"Authorization": "Bearer " + self.token("https://apihub.azure.com")}, json={
                               "To": self.env["SHARED_MAILBOX"], "Subject": f"Invoice {case}",
                               "Body": "<p>Please find our invoice attached. (Synthetic test data)</p>",
                               "Attachments": [{"Name": pdf.name, "ContentBytes": base64.b64encode(pdf.read_bytes()).decode()}]})
        r.raise_for_status()
