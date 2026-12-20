"""
Makes the sample invoices. All companies and numbers here are made up.

  pip install playwright pillow && python samples/make.py
"""

import io
import random
from pathlib import Path

from PIL import Image, ImageFilter
from playwright.sync_api import sync_playwright

HERE = Path(__file__).parent
CSS = """
@page{size:A4;margin:0} *{box-sizing:border-box} body{margin:0;padding:48px 54px;width:794px;font:13px/1.5 'Liberation Sans',Arial,sans-serif;color:#1c2630}
h1{font-size:24px;margin:0} .row{display:flex;justify-content:space-between;gap:40px} .r{text-align:right}
table{width:100%;border-collapse:collapse;margin:26px 0} th{background:var(--c);color:#fff;text-align:left;padding:8px 10px;font-size:12px}
td{padding:8px 10px;border-bottom:1px solid #d9dfe4} .n{text-align:right} .tot{margin-left:auto;width:290px} .tot div{display:flex;justify-content:space-between;padding:4px 0}
.b{font-weight:700} small{color:#5b6874} .meta div{display:flex;justify-content:space-between;gap:34px}
"""


def f(x):
    return f"{x:,.2f}"


def page(color, seller, title, meta, buyer, head, rows, totals, foot, cur="AED", lang=""):
    s = "".join(f"<div>{x}</div>" for x in seller[1:])
    b = "".join(f"<div>{x}</div>" for x in buyer)
    m = "".join(f"<div><span>{k}:</span><span>{v}</span></div>" for k, v in meta)
    th = "".join(f"<th class='{'n' if i else ''}'>{h}</th>" for i, h in enumerate(head))
    tr = "".join("<tr>" + "".join(f"<td class='{'n' if i else ''}'>{c}</td>" for i, c in enumerate(r)) + "</tr>" for r in rows)
    t = "".join(f"<div class='{'b' if 'otal' in k and 'Sub' not in k else ''}'><span>{k}</span><span>{v}</span></div>" for k, v in totals)
    return f"""<style>:root{{--c:{color}}}{CSS}</style><div class=row><div><h1 style="color:{color}">{seller[0]}</h1>{s}</div>
    <div class=r><h1>{title}</h1>{lang}</div></div><br><div class=row><div style="width:55%"><b>Bill To:</b>{b}</div><div class=meta style="width:260px">{m}</div></div>
    <table><tr>{th}</tr>{tr}</table><div class=tot>{t}</div><br><br><small>{foot}</small>"""


BLUE = ["Blue Wave Marine Services LLC", "Warehouse 14, Al Quoz Industrial 3, Dubai, UAE", "TRN: 100234567800003", "Tel: +971 4 555 0134"]
HEAD = ["Description", "Qty", "Unit", "Unit Price", "VAT %", "VAT Amount", "Net Amount"]
BANK = "Payment by bank transfer. IBAN AE07 0331 2345 6789 0123 456, Example Bank"


def lines(*items):
    return [[n, q, u, f(p), f"{v}%", f(q * p * v / 100), f(q * p)] for n, q, u, p, v in items]


def totals(items, cur="AED", vat_label="VAT 5%"):
    net = sum(q * p for _, q, _, p, _ in items)
    vat = sum(q * p * v / 100 for _, q, _, p, v in items)
    return [("Subtotal", f"{cur} {f(net)}"), (vat_label, f"{cur} {f(vat)}"), ("Total", f"{cur} {f(net + vat)}")]


A = [("Hull cleaning, 42 ft yacht", 1, "job", 3200, 5), ("Antifouling paint", 6, "pcs", 450, 5), ("Labour", 12, "hours", 95, 5)]
B = [("Engine service, twin outboard", 1, "job", 5400, 5), ("Oil filter", 4, "pcs", 120, 5)]
C = [("Annual mooring inspection", 2, "job", 1750, 5)]
D = [("Propeller repair", 1, "job", 2600, 5)]
E = [("Delivery skipper, Dubai to Muscat", 3, "days", 400, 0)]
G = [("Deck wash", 1, "job", 900, 5)]

SAMPLES = {
    # Everything is there
    "01-complete.pdf": page("#0b4f6c", BLUE, "TAX INVOICE", [("Invoice No", "BW-1041"), ("Invoice Date", "04/01/2027"), ("Due Date", "03/02/2027")],
        ["Gulf Pearl Yachts LLC", "Office 802, Marina Plaza, Dubai Marina, Dubai", "TRN: 100345678900003"], HEAD, lines(*A), totals(A), BANK),
    # Most common problem: no customer TRN, no due date
    "02-missing-trn-and-due-date.pdf": page("#0b4f6c", BLUE, "TAX INVOICE", [("Invoice No", "BW-1042"), ("Invoice Date", "06/01/2027")],
        ["Al Safa Boat Club", "Al Khan Corniche, Sharjah"], HEAD, lines(*B), totals(B), BANK),
    # Customer with nothing but a name
    "03-name-only-customer.pdf": page("#0b4f6c", BLUE, "TAX INVOICE", [("Invoice No", "BW-1043"), ("Invoice Date", "08/01/2027"), ("Due Date", "22/01/2027")],
        ["Noor Fishing Est"], HEAD, lines(*C), totals(C), BANK),
    # VAT does not add up
    "05-wrong-vat.pdf": page("#0b4f6c", BLUE, "TAX INVOICE", [("Invoice No", "BW-1045"), ("Invoice Date", "10/01/2027"), ("Due Date", "10/02/2027")],
        ["Gulf Pearl Yachts LLC", "Office 802, Marina Plaza, Dubai Marina, Dubai", "TRN: 100345678900003"], HEAD, lines(*D),
        [("Subtotal", "AED 2,600.00"), ("VAT 5%", "AED 180.00"), ("Total", "AED 2,780.00")], BANK),
    # Export in dollars at 0%
    "06-export-usd.pdf": page("#0b4f6c", BLUE, "TAX INVOICE", [("Invoice No", "BW-1046"), ("Invoice Date", "12/01/2027"), ("Due Date", "12/02/2027")],
        ["Muscat Charter SPC", "Way 4509, Al Khuwair, Muscat, Oman"], HEAD, lines(*E), totals(E, "USD", "VAT 0%"), BANK),
    "07-credit-note.pdf": page("#0b4f6c", BLUE, "TAX CREDIT NOTE", [("Credit Note No", "CN-0012"), ("Credit Note Date", "14/01/2027"), ("Original Invoice No", "BW-1041")],
        ["Gulf Pearl Yachts LLC", "Office 802, Marina Plaza, Dubai Marina, Dubai", "TRN: 100345678900003"], HEAD, lines(*G), totals(G), ""),
    # A bill our client received, and the supplier charged VAT without a TRN
    "08-supplier-bill-no-trn.pdf": page("#7a3b12", ["Desert Tools Trading", "Shop 3, Industrial Area 6, Sharjah", "Tel: +971 6 555 0199"], "INVOICE",
        [("Invoice No", "7781"), ("Invoice Date", "05/01/2027")], ["Blue Wave Marine Services LLC", "Al Quoz, Dubai"], HEAD,
        lines(("Socket set", 2, "pcs", 340, 5)), totals([("", 2, "", 340, 5)]), "Cash sale"),
}

# A different layout, to see how the reader does on something it was not written around.
OTHER = """<style>body{margin:0;padding:50px;width:794px;font:13px/1.6 'DejaVu Sans',sans-serif;color:#222}table{width:100%;border-collapse:collapse;margin:24px 0}
td,th{border:1px solid #999;padding:7px 9px;text-align:left}.g td{width:50%;vertical-align:top}h2{text-align:center;margin:0 0 20px}</style>
<h2>TAX INVOICE &nbsp; فاتورة ضريبية</h2><table class=g><tr><td><b>Falcon Office Supplies FZE</b><br>Block C, SAIF Zone, Sharjah<br>TRN 100456789000003</td>
<td>Invoice Number: FOS/27/0093<br>Date: 11 Jan 2027<br>Payment Terms: Net 30</td></tr><tr><td>Customer: Blue Wave Marine Services LLC<br>Al Quoz Industrial 3, Dubai<br>TRN 100234567800003</td><td>LPO: 5521</td></tr></table>
<table><tr><th>No</th><th>Item</th><th>Quantity</th><th>Price</th><th>Amount</th></tr>
<tr><td>1</td><td>A4 paper, carton</td><td>10</td><td>85.00</td><td>850.00</td></tr><tr><td>2</td><td>Toner cartridge</td><td>2</td><td>310.00</td><td>620.00</td></tr></table>
<div style="text-align:right">Total excl. VAT: AED 1,470.00<br>VAT (5%): AED 73.50<br><b>Grand Total: AED 1,543.50</b></div>"""


def phone_photo(png: bytes) -> bytes:
    """Tilt, blur and dirty it a bit, like a photo taken on a desk."""
    random.seed(4)
    image = Image.open(io.BytesIO(png)).convert("RGB")
    image = image.rotate(0.6, expand=True, fillcolor=(196, 188, 176), resample=Image.BICUBIC).filter(ImageFilter.GaussianBlur(0.6))
    noise = Image.effect_noise(image.size, 14).convert("RGB")
    out = io.BytesIO()
    Image.blend(image, noise, 0.06).save(out, "JPEG", quality=72)
    return out.getvalue()


def main():
    with sync_playwright() as p:
        browser = p.chromium.launch(channel="chrome")
        tab = browser.new_page(viewport={"width": 794, "height": 1123}, device_scale_factor=2)
        for name, html in {**SAMPLES, "09-other-layout.pdf": OTHER}.items():
            tab.set_content(html)
            tab.pdf(path=HERE / name, format="A4", print_background=True)
        tab.set_content(page("#0b4f6c", BLUE, "TAX INVOICE", [("Invoice No", "BW-1044"), ("Invoice Date", "09/01/2027")],
                             ["Al Safa Boat Club", "Al Khan Corniche, Sharjah"], HEAD, lines(*D), totals(D), BANK))
        (HERE / "04-phone-photo.jpg").write_bytes(phone_photo(tab.screenshot(full_page=True)))
        browser.close()


if __name__ == "__main__":
    main()
