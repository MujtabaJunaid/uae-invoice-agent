from datetime import date
from decimal import Decimal as D

import pytest

from app import rules
from app.models import Invoice, Line, Party

SELLER = Party(name="Blue Wave", trn="100234567800003", licence_no="784512", licence_authority="Dubai DET",
               address="Al Quoz", city="Dubai", emirate="DXB", country="AE")
BUYER = Party(name="Gulf Pearl", trn="100345678900003", address="Marina", city="Dubai", emirate="DXB", country="AE")


def make(**changes):
    inv = Invoice(number="A-1", issue_date=date(2027, 1, 4), due_date=date(2027, 2, 3), currency="AED", payment_means="30",
                  seller=SELLER.model_copy(), buyer=BUYER.model_copy(), subtotal=D(100), tax_total=D(5), total=D(105), amount_due=D(105),
                  lines=[Line(name="Work", quantity=D(1), unit="job", unit_price=D(100), net=D(100), tax_rate=D(5), tax_amount=D(5))])
    for key, value in changes.items():
        setattr(inv, key, value)
    return inv


def by_no(inv):
    return {f.no: f for f in rules.fields(inv, {})}


def test_a_full_invoice_has_all_51_fields():
    rows = rules.fields(make(), {})
    assert [f.no for f in rows] == list(range(1, 52))
    assert not [f.name for f in rows if f.state == "missing"]
    assert rules.questions(make()) == [] and rules.problems(make(), SELLER.trn) == []


def test_electronic_address_is_the_first_ten_digits_of_the_trn():
    rows = by_no(make())
    assert (rows[11].value, rows[22].value, rows[23].value) == ("1002345678", "1003456789", "0235")


def test_an_empty_invoice_still_gives_51_rows_and_never_invents_values():
    rows = by_no(Invoice())
    assert len(rows) == 51
    for no in (1, 2, 4, 10, 15, 21, 24, 26, 33, 40, 50):
        assert rows[no].state == "missing" and rows[no].value is None


def test_customer_without_trn_needs_a_licence():
    inv = make(buyer=Party(name="Small Shop", address="Deira", city="Dubai", emirate="DXB"), buyer_kind="unregistered")
    assert rules.questions(inv) == ["buyer_licence"]
    assert by_no(inv)[24].state == "missing"
    inv.buyer.licence_no = "991"
    assert rules.NO_AUTHORITY in rules.problems(inv)
    assert by_no(inv)[24].state == "not_needed" and by_no(inv)[22].value == "9900000098"


def test_zero_percent_is_never_decided_by_us():
    inv = make(tax_total=D(0), total=D(100), amount_due=D(100))
    inv.lines[0].tax_rate, inv.lines[0].tax_amount = D(0), D(0)
    assert any("0% VAT" in p for p in rules.problems(inv))
    assert by_no(inv)[46].state == "missing"
    inv.lines[0].tax_category = "E"
    assert by_no(inv)[3].value == "480" and by_no(inv)[48].value == "none"


def test_foreign_currency_needs_a_rate():
    inv = make(currency="USD")
    assert any("Central Bank rate" in p for p in rules.problems(inv))
    assert by_no(inv)[49].state == "missing"
    inv.exchange_rate = D("3.6725")
    assert by_no(inv)[48].value == "18.36" and by_no(inv)[49].value == "385.61"


@pytest.mark.parametrize("change, words", [
    ({"tax_total": D(9), "total": D(109)}, "VAT on the lines"), ({"total": D(150)}, "is not 150"),
    ({"subtotal": D(90), "total": D(95)}, "Lines add up"), ({"currency": None}, "No currency"),
])
def test_numbers_that_do_not_add_up(change, words):
    assert any(words in p for p in rules.problems(make(**change)))


def test_wrong_vat_rate():
    inv = make()
    inv.lines[0].tax_rate = D(15)
    assert any("not a UAE rate" in p for p in rules.problems(inv))


def test_same_company_different_spelling():
    assert rules.company_key("Al Noor Trading L.L.C.") == rules.company_key("AL NOOR TRADING LLC")
    assert rules.company_key("Al Noor Trading") != rules.company_key("Al Noor Travel")
