from datetime import date

import pytest

from app import answers as a

ISSUED = date(2027, 1, 20)


@pytest.mark.parametrize("text, good", [
    ("100234567800003", True), ("10023456780000", False), ("200234567800003", False), ("100234567800001", False), (None, False),
])
def test_trn_shape(text, good):
    assert a.is_trn(text) is good


def test_arabic_digits():
    assert a.clean_trn("١٠٠٢٣٤٥٦٧٨٠٠٠٠٣") == "100234567800003"


@pytest.mark.parametrize("text, want", [
    ("03/02/2027", date(2027, 2, 3)),  # day first, not March
    ("2027-02-03", date(2027, 2, 3)), ("3 Feb 2027", date(2027, 2, 3)), ("3rd of February 2027", date(2027, 2, 3)),
    ("Feb 3, 2027", date(2027, 2, 3)), ("3 feb", date(2027, 2, 3)), ("5 jan", date(2028, 1, 5)), ("3/2", date(2027, 2, 3)),
    ("31/02/2027", None), ("soon", None),
])
def test_dates(text, want):
    assert a.parse_date(text, ISSUED) == want


@pytest.mark.parametrize("text, want", [
    ("30 days", date(2027, 2, 19)), ("net 45", date(2027, 3, 6)), ("already paid", ISSUED), ("on receipt", ISSUED),
    ("٣٠ يوم", date(2027, 2, 19)), ("01/01/2027", None), ("next week maybe", None),
])
def test_due_dates(text, want):
    assert a.parse_due_date(text, ISSUED) == want


@pytest.mark.parametrize("text, want", [
    ("Office 5, Business Bay, Dubai", "DXB"), ("Shop 2, Abu Dhabi Road, Sharjah", "SHJ"), ("Al Ain", "AUH"),
    ("دبي", "DXB"), ("rak", "RAK"), ("Brake Street 5", None), ("Riyadh", None),
])
def test_emirates(text, want):
    assert a.find_emirate(text) == want
