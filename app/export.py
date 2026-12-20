"""The workbook the firm downloads."""

import io

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

from . import rules

STATUS = {
    "complete": "Ready", "waiting": "Waiting for client", "needs_firm": "Needs you", "not_needed": "No e-invoice needed",
}
DIRECTION = {"sale": "Sales invoice", "purchase": "Supplier bill", "other": "Other file"}
HEAD = PatternFill("solid", fgColor="16324F")
COLORS = {"missing": "F8CFCB", "check": "FCE8B2", "not_needed": "E8EAED"}
STATES = {"ok": "Filled", "check": "Please check", "missing": "Missing", "not_needed": "Not needed"}


def _write(sheet, rows: list[list], widths: list[int], states: list[str] | None = None) -> None:
    for r, row in enumerate(rows, 1):
        for c, value in enumerate(row, 1):
            cell = sheet.cell(r, c)
            cell.value = value
            if isinstance(value, str):
                # Text stays text. An invoice with "=HYPERLINK(...)" as a name must not become a live formula.
                cell.data_type = "s"
            cell.alignment = Alignment(vertical="top", wrap_text=True)
            if r == 1:
                cell.font, cell.fill = Font(bold=True, color="FFFFFF"), HEAD
            elif isinstance(value, float):
                cell.number_format = "#,##0.00"
    for i, width in enumerate(widths, 1):
        sheet.column_dimensions[get_column_letter(i)].width = width
    if states:
        for r, state in enumerate(states, 2):
            if state in COLORS:
                for c in range(1, len(rows[0]) + 1):
                    sheet.cell(r, c).fill = PatternFill("solid", fgColor=COLORS[state])
    sheet.freeze_panes = "A2"
    sheet.auto_filter.ref = sheet.dimensions


def workbook(agent) -> bytes:
    store = agent.store
    clients = {c["id"]: c for c in store.all("select * from clients order by name")}
    rows = store.invoices()
    sales = [r for r in rows if r["direction"] == "sale"]
    todo = {r["id"]: agent.firm_list(r) for r in rows}
    num = lambda v: None if v is None else float(v)

    book = Workbook()
    sheet = book.active
    sheet.title = "Clients"
    out = [["Client", "Phone", "Sales invoices", "Ready", "Waiting for client", "Needs you", "Supplier bills"]]
    for c in clients.values():
        mine = [r for r in sales if r["client_id"] == c["id"]]
        count = lambda s, mine=mine: sum(r["status"] == s for r in mine)
        out.append([c["name"], "+" + c["phone"], len(mine), count("complete") + count("not_needed"), count("waiting"),
                    count("needs_firm"), sum(r["client_id"] == c["id"] and r["direction"] == "purchase" for r in rows)])
    _write(sheet, out, [34, 18, 15, 10, 18, 12, 14])

    sheet = book.create_sheet("Sales invoices")
    out = [["Client", "Invoice", "Date", "Due", "Customer", "Customer TRN", "Address", "Emirate", "Currency", "Net", "VAT",
            "Total", "Type code", "Status", "Filled fields", "What is left"]]
    states = []
    for r in sales:
        inv = r["inv"]
        fields = rules.fields(inv, r["sources"])
        filled = sum(f.state != "missing" for f in fields)
        out.append([clients[r["client_id"]]["name"], inv.number, str(inv.issue_date or ""), str(inv.due_date or ""),
                    inv.buyer.name, inv.buyer.trn, inv.buyer.address, inv.buyer.emirate, inv.currency, num(inv.subtotal),
                    num(inv.tax_total), num(inv.total), rules.type_code(inv), STATUS[r["status"]],
                    "" if r["status"] == "not_needed" else f"{filled} of 51", "\n".join(todo[r["id"]])])
        states.append({"needs_firm": "missing", "waiting": "check"}.get(r["status"], ""))
    _write(sheet, out, [26, 14, 12, 12, 28, 19, 36, 9, 9, 12, 11, 12, 10, 18, 12, 60], states)

    sheet = book.create_sheet("Lines")
    out = [["Client", "Invoice", "Line", "Item", "Quantity", "Unit", "Unit code", "Unit price", "Net", "VAT %", "VAT",
            "VAT category"]]
    for r in sales:
        for i, line in enumerate(r["inv"].lines, 1):
            category = rules.line_category(line)
            out.append([clients[r["client_id"]]["name"], r["inv"].number, i, line.name, num(line.quantity), line.unit,
                        rules.unit_code(line.unit) or "C62", num(line.unit_price), num(rules.line_net(line)), num(line.tax_rate),
                        num(rules.line_tax(line)), f"{category}, {rules.CATEGORIES[category]}" if category else ""])
    _write(sheet, out, [26, 14, 7, 44, 10, 10, 10, 12, 12, 8, 11, 24])

    sheet = book.create_sheet("51 field check")
    out, states = [["Client", "Invoice", "No", "Field", "Code", "Value", "State", "Where it came from", "Note"]], []
    for r in sales:
        if r["status"] == "not_needed":
            continue
        for f in rules.fields(r["inv"], r["sources"]):
            out.append([clients[r["client_id"]]["name"], r["inv"].number, f.no, f.name, f.code, f.value, STATES[f.state],
                        f.source, f.note])
            states.append(f.state)
    _write(sheet, out, [26, 14, 6, 38, 11, 44, 14, 24, 52], states)

    sheet = book.create_sheet("Supplier bills")
    out, states = [["Client", "Supplier", "Supplier TRN", "Invoice", "Date", "Currency", "Net", "VAT", "Total", "Status",
                    "What is left"]], []
    for r in rows:
        if r["direction"] == "purchase":
            inv = r["inv"]
            out.append([clients[r["client_id"]]["name"], inv.seller.name, inv.seller.trn, inv.number, str(inv.issue_date or ""),
                        inv.currency, num(inv.subtotal), num(inv.tax_total), num(inv.total), STATUS[r["status"]],
                        "\n".join(todo[r["id"]])])
            states.append("missing" if r["status"] == "needs_firm" else "")
    _write(sheet, out, [26, 30, 19, 14, 12, 9, 12, 11, 12, 14, 60], states)

    buffer = io.BytesIO()
    book.save(buffer)
    return buffer.getvalue()
