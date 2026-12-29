import json
import threading
from decimal import Decimal
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest
from conftest import SAMPLES

from app.models import Line
from app.reader import LocalReader, ModelReader, clean, fix_line

READ = {
    "01-complete.pdf": ("BW-1041", "7392.00", 3, "100345678900003"),
    "02-missing-trn-and-due-date.pdf": ("BW-1042", "6174.00", 2, None),
    "03-name-only-customer.pdf": ("BW-1043", "3675.00", 1, None),
    "04-phone-photo.jpg": ("BW-1044", "2730.00", 1, None),
    "05-wrong-vat.pdf": ("BW-1045", "2780.00", 1, "100345678900003"),
    "06-export-usd.pdf": ("BW-1046", "1200.00", 1, None),
    "07-credit-note.pdf": ("CN-0012", "945.00", 1, "100345678900003"),
    "08-supplier-bill-no-trn.pdf": ("7781", "714.00", 1, None),
    "10-messy-scan.pdf": ("BW-1042", "6174.00", 2, None),
    "09-other-layout.pdf": ("FOS/27/0093", "1543.50", 2, "100234567800003"),
}


@pytest.mark.parametrize("name", READ)
def test_samples(name):
    file = SAMPLES / name
    inv, _ = LocalReader().read(file.read_bytes(), file.suffix)
    number, total, lines, buyer_trn = READ[name]
    assert (inv.number, inv.total, len(inv.lines), inv.buyer.trn) == (number, Decimal(total), lines, buyer_trn)


def test_photo_is_always_marked_for_checking():
    _, warnings = LocalReader().read((SAMPLES / "04-phone-photo.jpg").read_bytes(), ".jpg")
    assert "compare the numbers" in warnings[0]


def test_messy_scan_reads_like_the_clean_one():
    """Creases, a hand shadow and a crooked page should not change a single value."""
    reader = LocalReader()
    messy, warnings = reader.read((SAMPLES / "10-messy-scan.pdf").read_bytes(), ".pdf")
    clean_one, _ = reader.read((SAMPLES / "02-missing-trn-and-due-date.pdf").read_bytes(), ".pdf")
    assert messy == clean_one
    assert "compare the numbers" in warnings[0]


def test_creased_photo_keeps_the_wrong_vat_as_it_is():
    """The reader must not quietly correct the invoice. Spotting the mistake is the job of the rules."""
    photo, _ = LocalReader().read((SAMPLES / "11-creased-photo-wrong-vat.jpg").read_bytes(), ".jpg")
    clean_one, _ = LocalReader().read((SAMPLES / "05-wrong-vat.pdf").read_bytes(), ".pdf")
    assert photo == clean_one


def test_mixed_up_columns_are_put_right():
    line = Line(quantity=Decimal(20), unit_price=Decimal(270), net=Decimal(5400))
    line.quantity = None
    fix_line(line, [Decimal(n) for n in (2, 2700, 270, 5400)])
    assert (line.quantity, line.unit_price, line.net) == (2, 2700, 5400)


GOOD = {
    "kind": "invoice", "number": "BW-1041", "issue_date": "2027-01-04", "currency": "Dhs", "total": "7,392.00",
    "subtotal": 7040, "tax_total": "352.00", "surprise": "ignored",
    "seller": {"name": "Blue Wave Marine Services LLC", "trn": "100-2345-6780-0003", "country": "UAE"},
    "buyer": {"name": "Gulf Pearl Yachts LLC", "trn": "100345678900003", "address": "Marina Plaza, Dubai"},
    "lines": [{"name": "Hull cleaning", "quantity": 1, "unit_price": "3,200.00", "net": 3200, "tax_rate": "5%"}],
}


@pytest.fixture
def model():
    """A tiny server that talks like an OpenAI style API and gives the replies we line up."""
    class Handler(BaseHTTPRequestHandler):
        replies, seen = [], []

        def do_POST(self):
            Handler.seen.append(json.loads(self.rfile.read(int(self.headers["Content-Length"]))))
            body = json.dumps({"choices": [{"message": {"content": Handler.replies.pop(0)}}]}).encode()
            self.send_response(200)
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *_):
            pass

    server = HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    Handler.url = f"http://127.0.0.1:{server.server_port}/v1"
    yield Handler
    server.shutdown()


def read_with(model, *replies):
    model.replies[:] = replies
    content = (SAMPLES / "01-complete.pdf").read_bytes()
    return ModelReader(model.url, "key", "some-vision-model").read(content, ".pdf")


def test_model_reader(model):
    inv, warnings = read_with(model, "```json\n" + json.dumps(GOOD) + "\n```")
    assert inv.seller.trn == "100234567800003"
    assert (inv.currency, inv.total, inv.buyer.emirate) == ("AED", Decimal("7392.00"), "DXB")
    assert warnings == []
    image = model.seen[-1]["messages"][0]["content"][1]["image_url"]["url"]
    assert image.startswith("data:image/jpeg;base64,")


def test_model_gets_one_second_chance(model):
    inv, _ = read_with(model, "Sure! Here is the invoice", json.dumps(GOOD))
    assert inv.number == "BW-1041"
    with pytest.raises(ValueError):
        read_with(model, "nope", "still nope")


def test_made_up_trn_is_caught(model):
    """The PDF has real text, so a TRN that is not in it was invented or misread."""
    bad = {**GOOD, "buyer": {**GOOD["buyer"], "trn": "100999999900003"}}
    _, warnings = read_with(model, json.dumps(bad))
    assert warnings == ["The customer TRN 100999999900003 is not in the text of the PDF, please check it"]


def test_clean_drops_what_it_does_not_know():
    inv = clean({"kind": "invoice", "credit_reason": "VD", "buyer_kind": "private", "lines": ["junk"]})
    assert inv.credit_reason is None and inv.buyer_kind is None and inv.lines == []
