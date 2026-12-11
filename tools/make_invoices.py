"""Generate the eight synthetic supplier invoices (test-set/T1.pdf .. T8.pdf) and test-set/expected.csv.

  python tools/make_invoices.py

Invoices are drawn with reportlab from tools/invoice_cases.json + tools/seed_data.json.
T8 is rendered to a low-resolution image, blurred, skewed and noised, then saved back as a PDF,
so it reads like a poor scan. Output is reproducible (fixed random seed, invariant PDFs).
"""
from __future__ import annotations

import csv
import io
import json
import random
import sys
from datetime import date, timedelta
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path

from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.units import mm
from reportlab.pdfgen import canvas

ROOT = Path(__file__).resolve().parent.parent
CASES_FILE = ROOT / "tools" / "invoice_cases.json"
SEED_FILE = ROOT / "tools" / "seed_data.json"
PO_MAP_FILE = ROOT / "test-set" / "po_map.json"
OUT_DIR = ROOT / "test-set"
CENT = Decimal("0.01")
DEFAULT_GST = Decimal("0.10")


def load_cases(path: Path = CASES_FILE) -> dict:
    return json.loads(Path(path).read_text(encoding="utf-8"))


def _seed() -> dict:
    return json.loads(SEED_FILE.read_text(encoding="utf-8"))


def _line_amount(line: dict) -> Decimal:
    return (Decimal(str(line["quantity"])) * Decimal(line["unitPrice"])).quantize(CENT, ROUND_HALF_UP)


def amounts(case: dict) -> tuple[Decimal, Decimal, Decimal]:
    """Subtotal, GST (per line, rounded to cents) and total, at the case's GST rate."""
    rate = Decimal(case.get("gstRate", DEFAULT_GST))
    subtotal = sum((_line_amount(l) for l in case["lines"]), Decimal("0.00"))
    gst = sum(((_line_amount(l) * rate).quantize(CENT, ROUND_HALF_UP) for l in case["lines"]), Decimal("0.00"))
    return subtotal, gst, subtotal + gst


def _money(d: Decimal) -> str:
    return f"{d:,.2f}"


def _abn(abn: str) -> str:
    return f"{abn[:2]} {abn[2:5]} {abn[5:8]} {abn[8:]}"


def draw_invoice(case: dict, bill_to: dict, path: Path) -> None:
    seed = _seed()
    supplier = next(s for s in seed["suppliers"] if s["slug"] == case["supplier"])
    items = {i["code"]: i for i in seed["items"]}
    subtotal, gst, total = amounts(case)
    rate_pct = int(Decimal(case.get("gstRate", DEFAULT_GST)) * 100)
    inv_date = date.fromisoformat(case["invoiceDate"])
    due = inv_date + timedelta(days=14)

    c = canvas.Canvas(str(path), pagesize=A4, invariant=1)
    c.setTitle(f"Tax invoice {case['invoiceNumber']}")
    w, h = A4
    left, right = 18 * mm, w - 18 * mm

    # Supplier block
    c.setFont("Helvetica-Bold", 16)
    c.drawString(left, h - 25 * mm, supplier["name"])
    c.setFont("Helvetica", 9)
    a = supplier["address"]
    c.drawString(left, h - 31 * mm, f"{a['line1']}, {a['city']} {a['region']} {a['postalCode']}")
    c.drawString(left, h - 36 * mm, f"ABN {_abn(supplier['abn'])}")

    c.setFont("Helvetica-Bold", 20)
    c.drawRightString(right, h - 25 * mm, "TAX INVOICE")

    # Invoice details
    y = h - 52 * mm
    c.setFont("Helvetica-Bold", 10)
    c.drawString(left, y, "Bill to")
    c.setFont("Helvetica", 10)
    c.drawString(left, y - 5 * mm, bill_to["name"])
    c.drawString(left, y - 10 * mm, bill_to["line1"])
    c.drawString(left, y - 15 * mm, f"{bill_to['city']} {bill_to['region']} {bill_to['postalCode']}")

    details = [("Invoice number", case["invoiceNumber"]), ("Invoice date", inv_date.strftime("%d %b %Y")),
               ("Due date", due.strftime("%d %b %Y")), ("Purchase order", case["poNumber"])]
    for i, (label, value) in enumerate(details):
        yy = y - i * 5 * mm
        c.setFont("Helvetica-Bold", 10)
        c.drawString(w - 90 * mm, yy, label)
        c.setFont("Helvetica", 10)
        c.drawRightString(right, yy, value)

    # Lines table
    y = h - 82 * mm
    cols = [left, left + 28 * mm, w - 78 * mm, w - 55 * mm, right]
    c.setFillColor(colors.HexColor("#1f3b57"))
    c.rect(left, y - 2 * mm, right - left, 8 * mm, fill=1, stroke=0)
    c.setFillColor(colors.white)
    c.setFont("Helvetica-Bold", 9)
    c.drawString(cols[0] + 2 * mm, y + 1 * mm, "Item")
    c.drawString(cols[1], y + 1 * mm, "Description")
    c.drawRightString(cols[2] + 10 * mm, y + 1 * mm, "Qty")
    c.drawRightString(cols[3] + 12 * mm, y + 1 * mm, "Unit price")
    c.drawRightString(cols[4] - 2 * mm, y + 1 * mm, "Amount")
    c.setFillColor(colors.black)
    c.setFont("Helvetica", 9)
    for line in case["lines"]:
        y -= 9 * mm
        code = line.get("itemCode", "")
        desc = items[code]["name"] if code else line["description"]
        qty = Decimal(str(line["quantity"]))
        c.drawString(cols[0] + 2 * mm, y, code)
        c.drawString(cols[1], y, desc)
        c.drawRightString(cols[2] + 10 * mm, y, f"{qty:g}")
        c.drawRightString(cols[3] + 12 * mm, y, _money(Decimal(line["unitPrice"])))
        c.drawRightString(cols[4] - 2 * mm, y, _money(_line_amount(line)))
        c.setStrokeColor(colors.HexColor("#cccccc"))
        c.line(left, y - 3 * mm, right, y - 3 * mm)

    # Totals
    y -= 14 * mm
    for label, value, bold in [("Subtotal", subtotal, False), (f"GST {rate_pct}%", gst, False),
                               ("Total", total, True)]:
        c.setFont("Helvetica-Bold" if bold else "Helvetica", 11 if bold else 10)
        c.drawString(w - 80 * mm, y, label)
        c.drawRightString(right - 2 * mm, y, _money(value))
        y -= 6 * mm

    c.setFont("Helvetica", 8)
    c.drawString(w - 80 * mm, y - 2 * mm, "All amounts in Australian dollars (AUD)")

    # Footer
    c.setFont("Helvetica", 8)
    c.setFillColor(colors.HexColor("#555555"))
    c.drawString(left, 30 * mm, f"Payment terms: 14 days. Please quote invoice number {case['invoiceNumber']} with payment.")
    c.drawString(left, 25 * mm, "Synthetic demo invoice for a portfolio project. Not a real business or a real request for payment.")
    c.showPage()
    c.save()


def degrade(path: Path, seed: int = 8, scale: float = 1.2, blur: float = 0.7, noise_div: int = 10,
            noise_amp: int = 70, quality: int = 30, angle: float = 1.2, smudge: bool = True) -> None:
    """Turn a clean PDF into a poor 'scan': lower resolution, skew, blur, noise, JPEG compression,
    and (smudge=True) a dark smear over the invoice date, the way a stain or stamp hides a field.

    Document Intelligence reads mildly degraded text correctly with high confidence; heavier
    degradation gives confident misreads. A hidden field is what produces a low-confidence or
    missing value, so that is what T8 simulates."""
    import pypdfium2 as pdfium
    from PIL import Image, ImageFilter

    pdf = pdfium.PdfDocument(str(path))
    img = pdf[0].render(scale=scale).to_pil().convert("L")  # scale 1.0 = 72 dpi
    pdf.close()
    if smudge:
        from PIL import ImageDraw
        # Invoice date value sits right-aligned ~57 mm from the top of the page (see draw_invoice).
        pt = 72 / 25.4 * scale
        box = (img.width - 52 * pt, 51.5 * pt, img.width - 15 * pt, 60.5 * pt)
        stain = Image.new("L", img.size, 0)
        ImageDraw.Draw(stain).ellipse(box, fill=150)
        stain = stain.filter(ImageFilter.GaussianBlur(radius=3 * scale))
        img = Image.composite(Image.new("L", img.size, 60), img, stain)
    img = img.rotate(angle, resample=Image.BICUBIC, expand=True, fillcolor=235)
    img = img.filter(ImageFilter.GaussianBlur(radius=blur))
    rnd = random.Random(seed)
    px = img.load()
    for _ in range(img.width * img.height // noise_div):
        x, y = rnd.randrange(img.width), rnd.randrange(img.height)
        px[x, y] = max(0, min(255, px[x, y] + rnd.randint(-noise_amp, noise_amp)))
    buf = io.BytesIO()
    img.save(buf, "JPEG", quality=quality)
    buf.seek(0)
    Image.open(buf).convert("RGB").save(str(path), "PDF", resolution=round(72 * scale))


def write_expected(cases: list[dict], out_dir: Path) -> None:
    seed = _seed()
    names = {s["slug"]: s["name"] for s in seed["suppliers"]}
    with open(out_dir / "expected.csv", "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["case", "file", "supplier", "invoice_number", "po_number", "total",
                    "expected_route", "expected_codes", "expected_final_status"])
        for case in cases:
            w.writerow([case["case"], f"{case['case']}.pdf", names[case["supplier"]], case["invoiceNumber"],
                        case["poNumber"], f"{amounts(case)[2]:.2f}", case["expectedRoute"],
                        ";".join(case["expectedCodes"]), case["expectedFinalStatus"]])


def generate(out_dir: Path = OUT_DIR) -> list[Path]:
    data = load_cases()
    out_dir.mkdir(parents=True, exist_ok=True)
    written = []
    for case in data["cases"]:
        path = out_dir / f"{case['case']}.pdf"
        draw_invoice(case, data["billTo"], path)
        if case.get("degrade"):
            degrade(path)
        written.append(path)
    write_expected(data["cases"], out_dir)
    return written


if __name__ == "__main__":
    for p in generate():
        print(f"wrote {p.relative_to(ROOT)} ({p.stat().st_size:,} bytes)")
    print("wrote test-set/expected.csv")
    sys.exit(0)
