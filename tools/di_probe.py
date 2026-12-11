"""Send invoice PDFs to Azure AI Document Intelligence (prebuilt-invoice) and print key fields + confidence.

  python tools/di_probe.py test-set/T1.pdf test-set/T8.pdf

Uses DI_ENDPOINT and DI_KEY from the private .env file. The key fields are the ones the
LOW_CONFIDENCE rule checks (threshold 0.80).
"""
from __future__ import annotations

import sys
import time
from pathlib import Path

import requests

try:
    from tools import envfile
except ImportError:
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
    from tools import envfile

API_VERSION = "2024-11-30"
KEY_FIELDS = ["VendorTaxId", "InvoiceId", "InvoiceDate", "PurchaseOrder", "InvoiceTotal", "TotalTax"]
EXTRA_FIELDS = ["VendorName", "SubTotal"]  # name is display-only: suppliers are matched on ABN
THRESHOLD = 0.80


def analyze(pdf: Path, endpoint: str, key: str) -> dict:
    url = f"{endpoint.rstrip('/')}/documentintelligence/documentModels/prebuilt-invoice:analyze?api-version={API_VERSION}"
    r = requests.post(url, data=pdf.read_bytes(), timeout=120,
                      headers={"Ocp-Apim-Subscription-Key": key, "Content-Type": "application/pdf"})
    r.raise_for_status()
    poll = r.headers["Operation-Location"]
    for _ in range(60):
        time.sleep(2)
        res = requests.get(poll, headers={"Ocp-Apim-Subscription-Key": key}, timeout=60).json()
        if res["status"] in ("succeeded", "failed"):
            if res["status"] == "failed":
                raise RuntimeError(res.get("error"))
            return res["analyzeResult"]["documents"][0]["fields"]
    raise TimeoutError(pdf)


def main(paths: list[str]) -> int:
    env = envfile.read()
    for p in paths:
        fields = analyze(Path(p), env["DI_ENDPOINT"], env["DI_KEY"])
        print(f"\n{Path(p).name}")
        lows = []
        for name in KEY_FIELDS + EXTRA_FIELDS:
            f = fields.get(name)
            conf = f.get("confidence") if f else None
            text = (f.get("content") or "").replace("\n", " ")[:40] if f else "(missing)"
            key_field = name in KEY_FIELDS
            if key_field and (conf is None or conf < THRESHOLD):
                lows.append(name)
            mark = "  <-- below 0.80" if key_field and (conf is None or conf < THRESHOLD) else ""
            print(f"  {name:<14} {('%.2f' % conf) if conf is not None else ' -- ':>5}  {text}{mark}")
        print(f"  key fields below {THRESHOLD}: {', '.join(lows) if lows else 'none'}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
