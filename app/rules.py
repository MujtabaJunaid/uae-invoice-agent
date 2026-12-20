"""
The 51 fields the UAE Ministry of Finance wants on an electronic tax invoice, and how we fill each one.

Source: "UAE Electronic Invoice Mandatory Fields", V1.0 (23 Feb 2026) and V1.1 (28 Oct 2026), mof.gov.ae.
Codes like IBT-048 are the PINT AE business terms.

Nothing here sends an invoice. An accredited provider does that. We only get the data ready and say what is missing.
"""

import re
from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal

from .answers import EMIRATES, is_trn
from .models import Invoice

SCHEME = "0235"
ENDPOINT_NOT_ON_SYSTEM = "9900000098"
ENDPOINT_EXPORT = "9900000099"
PROCESS = "urn:peppol:bis:billing"
SPECIFICATION = "urn:peppol:pint:billing-1@ae-1"

CATEGORIES = {
    "S": "Standard rate 5%",
    "Z": "Zero rated",
    "E": "Exempt",
    "O": "Outside the scope of VAT",
    "AE": "Reverse charge",
}
CREDIT_REASONS = {
    "DL8.61.1.A": "Supply cancelled",
    "DL8.61.1.B": "Tax treatment changed",
    "DL8.61.1.C": "Price changed",
    "DL8.61.1.D": "Goods or services returned",
    "DL8.61.1.E": "Tax charged by mistake",
    "VD": "Volume discount",
}
PAYMENT_MEANS = {"10": "Cash", "20": "Cheque", "30": "Bank transfer", "54": "Credit card", "55": "Debit card",
                 "68": "Online payment", "1": "Not stated"}
UNITS = {
    "HUR": ["hour", "hours", "hr", "hrs", "h"],
    "DAY": ["day", "days"],
    "MON": ["month", "months", "mth", "mo"],
    "ANN": ["year", "years", "yr", "annual"],
    "KGM": ["kg", "kgs", "kilo", "kilogram", "kilograms"],
    "TNE": ["ton", "tons", "tonne", "tonnes", "mt"],
    "LTR": ["litre", "litres", "liter", "liters", "ltr", "l"],
    "MTR": ["m", "mtr", "meter", "meters", "metre", "metres"],
    "MTK": ["sqm", "m2", "sq m", "square meter", "square metre"],
    "XBX": ["box", "boxes", "carton", "cartons", "ctn"],
    "C62": ["pc", "pcs", "piece", "pieces", "unit", "units", "ea", "each", "nos", "no", "job", "ls", "lot", "set",
            "service", "trip"],
}
NO_REASON = "Credit note needs a reason code"
NO_AUTHORITY = "Add who issued the customer's trade licence"
MUST_FILL = (NO_REASON, NO_AUTHORITY)
_CENT = Decimal("0.01")


@dataclass
class Field:
    no: int
    name: str
    code: str
    value: str | None
    state: str  # ok, check, missing, not_needed
    source: str = ""
    note: str = ""


def money(value: Decimal | None) -> Decimal | None:
    return None if value is None else Decimal(value).quantize(_CENT, ROUND_HALF_UP)


def unit_code(unit: str | None) -> str | None:
    raw = (unit or "").strip()
    if raw.upper() in UNITS:
        return raw.upper()
    low = raw.lower().strip(".")
    return next((code for code, words in UNITS.items() if low in words), None)


def is_export(inv: Invoice) -> bool:
    return bool(inv.buyer.country and inv.buyer.country != "AE")


def line_net(line) -> Decimal | None:
    if line.net is not None:
        return line.net
    if line.quantity is not None and line.unit_price is not None:
        return money(line.quantity * line.unit_price)
    return None


def line_tax(line) -> Decimal | None:
    if line.tax_amount is not None:
        return line.tax_amount
    net = line_net(line)
    if net is None or line.tax_rate is None:
        return None
    return money(net * line.tax_rate / 100)


def line_category(line) -> str | None:
    """5% can only be the standard rate. 0% could be four different things, so that one is the accountant's call."""
    if line.tax_rate is not None and line.tax_rate == 5:
        return "S"
    return line.tax_category if line.tax_category in CATEGORIES else None


def fill_gaps(inv: Invoice) -> None:
    """Work out simple totals that follow from other numbers on the same invoice."""
    nets = [line_net(x) for x in inv.lines]
    if inv.subtotal is None and nets and None not in nets:
        inv.subtotal = sum(nets)
    if inv.subtotal and inv.tax_total is not None:
        for line in inv.lines:
            if line.tax_rate is None and abs(inv.subtotal * 5 / 100 - inv.tax_total) <= Decimal("0.05"):
                line.tax_rate = Decimal(5)
            elif line.tax_rate is None and inv.tax_total == 0:
                line.tax_rate = Decimal(0)
    if inv.total is None and inv.subtotal is not None and inv.tax_total is not None:
        inv.total = inv.subtotal + inv.tax_total
    if inv.amount_due is None:
        inv.amount_due = inv.total


def problems(inv: Invoice, client_trn: str | None = None) -> list[str]:
    """Things a client can not fix by answering a question. The accountant has to look."""
    out = []
    near = lambda a, b, tol="0.05": abs(a - b) <= Decimal(tol)

    if not inv.lines:
        out.append("Could not read the invoice lines")
    for i, line in enumerate(inv.lines, 1):
        net = line_net(line)
        if not line.name:
            out.append(f"Line {i}: no description")
        if line.quantity is None or line.unit_price is None or net is None:
            out.append(f"Line {i}: quantity, price or amount not readable")
        elif not near(line.quantity * line.unit_price, net):
            out.append(f"Line {i}: {line.quantity} x {line.unit_price} is not {net}. Could be a discount or a misread number")
        if line.tax_rate is None:
            out.append(f"Line {i}: no VAT rate")
        elif line.tax_rate not in (0, 5):
            out.append(f"Line {i}: VAT rate {line.tax_rate}% is not a UAE rate")
        elif line_category(line) is None:
            out.append(f"Line {i}: 0% VAT, pick zero rated, exempt, outside scope or reverse charge")
        elif net is not None and line.tax_amount is not None and not near(net * line.tax_rate / 100, line.tax_amount):
            out.append(f"Line {i}: VAT should be {money(net * line.tax_rate / 100)}, the invoice says {line.tax_amount}")

    nets, taxes = [line_net(x) for x in inv.lines], [line_tax(x) for x in inv.lines]
    if inv.subtotal is not None and nets and None not in nets and not near(sum(nets), inv.subtotal):
        out.append(f"Lines add up to {sum(nets)} but the subtotal says {inv.subtotal}")
    if inv.tax_total is not None and taxes and None not in taxes and not near(sum(taxes), inv.tax_total):
        out.append(f"VAT on the lines is {sum(taxes)} but the invoice says {inv.tax_total}")
    if None not in (inv.subtotal, inv.tax_total, inv.total) and not near(inv.subtotal + inv.tax_total, inv.total):
        out.append(f"{inv.subtotal} + {inv.tax_total} is not {inv.total}")
    for label, value in (("subtotal", inv.subtotal), ("VAT total", inv.tax_total), ("total", inv.total)):
        if value is None:
            out.append(f"Could not read the {label}")

    if not inv.currency:
        out.append("No currency on the invoice")
    elif inv.currency != "AED" and not inv.exchange_rate:
        out.append(f"Invoice is in {inv.currency}, add the Central Bank rate to AED")
    if inv.kind == "credit_note" and not inv.credit_reason:
        out.append(NO_REASON)
    if inv.buyer_kind == "unregistered" and inv.buyer.licence_no and not inv.buyer.licence_authority:
        out.append(NO_AUTHORITY)
    if client_trn and inv.seller.trn and inv.seller.trn != client_trn:
        out.append(f"Seller TRN on the invoice ({inv.seller.trn}) is not the client's TRN ({client_trn})")
    if any(line_category(x) == "AE" for x in inv.lines) and not is_trn(inv.buyer.trn):
        out.append("Reverse charge needs the customer's TRN")
    if is_export(inv) and not inv.buyer.emirate:
        out.append("Export: add the customer's state or region")
    return out


def questions(inv: Invoice) -> list[str]:
    """What to ask the client, most useful first. Each key has its wording in texts.py."""
    if inv.buyer_kind == "private":
        return []
    need = []
    buyer, seller = inv.buyer, inv.seller
    if not inv.number:
        need.append("number")
    if not inv.issue_date:
        need.append("issue_date")
    if not buyer.name:
        need.append("buyer_name")
    if not is_export(inv):
        if inv.buyer_kind != "unregistered" and not is_trn(buyer.trn):
            need.append("buyer_trn")
        elif inv.buyer_kind == "unregistered" and not buyer.licence_no:
            need.append("buyer_licence")
    if not buyer.address:
        need.append("buyer_address")
    elif not is_export(inv) and not buyer.emirate:
        need.append("buyer_emirate")
    if inv.kind == "credit_note" and not inv.original_invoice:
        need.append("original_invoice")
    if inv.kind == "invoice" and not inv.due_date and (inv.amount_due is None or inv.amount_due > 0):
        need.append("due_date")

    # Our own client's details. These get saved, so each is asked once and never again.
    if not is_trn(seller.trn):
        need.append("seller_trn")
    if not seller.address:
        need.append("seller_address")
    elif not seller.emirate:
        need.append("seller_emirate")
    if not seller.licence_no:
        need.append("seller_licence")
    if not seller.licence_authority:
        need.append("seller_authority")
    return need


def type_code(inv: Invoice) -> str:
    cats = [line_category(x) for x in inv.lines]
    no_vat = bool(cats) and all(c in ("E", "O") for c in cats)
    if inv.kind == "credit_note":
        return "81" if no_vat else "381"
    return "480" if no_vat else "380"


def fields(inv: Invoice, sources: dict[str, str]) -> list[Field]:
    """All 51 rows, in the Ministry's order."""
    rows: list[Field] = []

    def add(no, name, code, value, path="", *, state=None, note="", source=""):
        text = None if value in (None, "") else str(value)
        source = source or sources.get(path, "") or ("worked out" if text and not path else "invoice" if text else "")
        rows.append(Field(no, name, code, text, state or ("ok" if text else "missing"), source, note))

    seller, buyer = inv.seller, inv.buyer
    export = is_export(inv)
    tin = lambda trn: trn[:10] if is_trn(trn) else None
    group_note = "If they are in a VAT group, use their own TIN"

    add(1, "Invoice number", "IBT-001", inv.number, "number")
    add(2, "Invoice date", "IBT-002", inv.issue_date, "issue_date")
    add(3, "Invoice type code", "IBT-003", type_code(inv))
    add(4, "Invoice currency code", "IBT-005", inv.currency, "currency")
    add(5, "Invoice transaction type code", "BTAE-02", "00000001" if export else "00000000", state="check",
        note="Change it for free zone, deemed supply, margin scheme, summary, continuous supply, agent or e-commerce")
    if inv.kind == "credit_note":
        add(6, "Payment due date", "IBT-009", None, state="not_needed", note="Credit note")
    elif inv.amount_due is not None and inv.amount_due <= 0:
        add(6, "Payment due date", "IBT-009", inv.due_date, "due_date", state="not_needed", note="Nothing left to pay")
    else:
        add(6, "Payment due date", "IBT-009", inv.due_date, "due_date")
    add(7, "Business process type", "IBT-023", PROCESS)
    add(8, "Specification identifier", "IBT-024", SPECIFICATION)
    if inv.kind == "credit_note":
        add(9, "Payment means type code", "IBT-081", None, state="not_needed", note="Credit note")
    elif inv.payment_means:
        add(9, "Payment means type code", "IBT-081", inv.payment_means, "payment_means",
            note=PAYMENT_MEANS.get(inv.payment_means, ""))
    else:
        add(9, "Payment means type code", "IBT-081", "1", state="check", note="Not stated on the invoice")

    add(10, "Seller name", "IBT-027", seller.name, "seller.name")
    add(11, "Seller electronic address", "IBT-034", tin(seller.trn), note=group_note if tin(seller.trn) else "")
    add(12, "Seller electronic identifier", "IBT-034-1", SCHEME)
    add(13, "Seller legal registration identifier", "IBT-030", seller.licence_no, "seller.licence_no")
    add(14, "Seller legal registration identifier type", "BTAE-15",
        (seller.licence_type or "TL") if seller.licence_no else None,
        note=f"Issued by {seller.licence_authority}" if seller.licence_authority else "Issuing authority missing")
    add(15, "Seller tax identifier", "IBT-031", seller.trn if is_trn(seller.trn) else None, "seller.trn")
    add(16, "Seller tax scheme code", "IBT-031-1", "VAT")
    add(17, "Seller address line 1", "IBT-035", seller.address, "seller.address")
    add(18, "Seller city", "IBT-037", seller.city, "seller.city")
    add(19, "Seller country subdivision", "IBT-039", seller.emirate, "seller.emirate")
    add(20, "Seller country code", "IBT-040", "AE")

    if is_trn(buyer.trn):
        endpoint, note = tin(buyer.trn), group_note
    elif export:
        endpoint, note = ENDPOINT_EXPORT, "Standard address for exports with no Peppol ID"
    elif inv.buyer_kind == "unregistered":
        endpoint, note = ENDPOINT_NOT_ON_SYSTEM, "Standard address for customers with no Peppol ID"
    else:
        endpoint, note = None, ""
    add(21, "Buyer name", "IBT-044", buyer.name, "buyer.name")
    add(22, "Buyer electronic address", "IBT-049", endpoint, note=note)
    add(23, "Buyer electronic identifier", "IBT-049-1", SCHEME if endpoint else None)
    if is_trn(buyer.trn):
        add(24, "Buyer tax identifier", "IBT-048", buyer.trn, "buyer.trn")
        add(25, "Buyer tax scheme code", "IBT-048-1", "VAT")
    elif export:
        add(24, "Buyer tax identifier", "IBT-048", None, state="not_needed", note="Export")
        add(25, "Buyer tax scheme code", "IBT-048-1", None, state="not_needed", note="Export")
    elif inv.buyer_kind == "unregistered" and buyer.licence_no:
        add(24, "Buyer tax identifier", "IBT-048", None, state="not_needed",
            note=f"Not VAT registered. Trade licence {buyer.licence_no} goes in IBT-046"
            + ("" if buyer.licence_authority else ", issuing authority still needed"))
        add(25, "Buyer tax scheme code", "IBT-048-1", None, state="not_needed", note="Not VAT registered")
    else:
        add(24, "Buyer tax identifier", "IBT-048", None)
        add(25, "Buyer tax scheme code", "IBT-048-1", None)
    add(26, "Buyer address line 1", "IBT-050", buyer.address, "buyer.address")
    add(27, "Buyer city", "IBT-052", buyer.city, "buyer.city")
    add(28, "Buyer country subdivision", "IBT-054", buyer.emirate, "buyer.emirate")
    add(29, "Buyer country code", "IBT-055", buyer.country or ("AE" if buyer.emirate in EMIRATES else None), "buyer.country")

    add(30, "Sum of invoice line net amounts", "IBT-106", money(inv.subtotal), "subtotal")
    add(31, "Invoice total without tax", "IBT-109", money(inv.subtotal), "subtotal")
    add(32, "Invoice total tax amount", "IBT-110", money(inv.tax_total), "tax_total")
    add(33, "Invoice total with tax", "IBT-112", money(inv.total), "total")
    add(34, "Amount due for payment", "IBT-115", money(inv.amount_due), "amount_due")

    groups: dict[tuple, list] = {}
    for line in inv.lines:
        groups.setdefault((line_category(line), line.tax_rate), []).append(line)
    whole = lambda values: None if not values or None in values else " | ".join(str(v) for v in values)
    total_of = lambda fn: whole([
        None if None in [fn(x) for x in g] else money(sum(fn(x) for x in g)) for g in groups.values()])
    add(35, "Tax category taxable amount", "IBT-116", total_of(line_net))
    add(36, "Tax category tax amount", "IBT-117", total_of(line_tax))
    add(37, "Tax category code", "IBT-118", whole([k[0] for k in groups]))
    add(38, "Tax category rate", "IBT-119", whole([k[1] for k in groups]))

    lines = inv.lines
    units = [unit_code(x.unit) for x in lines]
    guessed = any(u is None for u in units)
    rate = Decimal(1) if inv.currency == "AED" else inv.exchange_rate
    aed = lambda v: None if v is None or not rate else money(v * rate)
    gross = lambda x: None if line_net(x) is None or line_tax(x) is None else line_net(x) + line_tax(x)
    add(39, "Invoice line identifier", "IBT-126", whole(range(1, len(lines) + 1)))
    add(40, "Invoiced quantity", "IBT-129", whole([x.quantity for x in lines]), "lines")
    add(41, "Unit of measure code", "IBT-130", whole([u or "C62" for u in units]), state="check" if guessed and lines else None,
        note="Unit not clear on some lines, C62 (one unit) used" if guessed and lines else "")
    add(42, "Invoice line net amount", "IBT-131", whole([money(line_net(x)) for x in lines]), "lines")
    add(43, "Item net price", "IBT-146", whole([x.unit_price for x in lines]), "lines")
    add(44, "Item gross price", "IBT-148", whole([x.unit_price for x in lines]), note="Same as net price, no discount shown")
    add(45, "Item price base quantity", "IBT-149", whole([1 for _ in lines]))
    add(46, "Invoiced item tax category code", "IBT-151", whole([line_category(x) for x in lines]))
    add(47, "Invoiced item tax rate", "IBT-152", whole([x.tax_rate for x in lines]), "lines")
    # Exempt and out of scope lines must not carry a VAT amount at all.
    add(48, "VAT line amount in AED", "BTAE-08",
        whole(["none" if line_category(x) in ("E", "O") else aed(line_tax(x)) for x in lines]))
    add(49, "Invoice line amount in AED", "BTAE-10", whole([aed(gross(x)) for x in lines]))
    add(50, "Item name", "IBT-153", whole([x.name for x in lines]), "lines")
    add(51, "Item description", "IBT-154", whole([x.description or x.name for x in lines]), "lines",
        note="Item name repeated" if lines and not all(x.description for x in lines) else "")
    return rows


def purchase_problems(inv: Invoice) -> list[str]:
    """A bill our client received. The supplier has to send the e-invoice, we only check it works for input VAT."""
    out = []
    if not inv.number:
        out.append("No invoice number")
    if not inv.issue_date:
        out.append("No invoice date")
    if not inv.seller.name:
        out.append("No supplier name")
    if inv.tax_total and not is_trn(inv.seller.trn):
        out.append("VAT is charged but there is no valid supplier TRN. Ask for a proper tax invoice before claiming it")
    if None not in (inv.subtotal, inv.tax_total, inv.total) and abs(inv.subtotal + inv.tax_total - inv.total) > Decimal("0.05"):
        out.append(f"{inv.subtotal} + {inv.tax_total} is not {inv.total}")
    if inv.total is None:
        out.append("Could not read the total")
    return out


def company_key(name: str | None) -> str:
    """Same company, different spelling: 'Al Noor Trading L.L.C.' and 'AL NOOR TRADING LLC'."""
    low = re.sub(r"[.,'’()\-]", "", (name or "").lower())
    words = [w for w in low.split() if w not in {"llc", "fze", "fzco", "fzc", "fz", "est", "ltd", "limited", "co", "company", "the"}]
    return " ".join(words)
