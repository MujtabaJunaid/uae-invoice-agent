import hashlib
import hmac
import io
import json
import threading
import time
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest
from conftest import SAMPLES
from fastapi.testclient import TestClient
from openpyxl import load_workbook

from app.__main__ import add_demo_client
from app.config import Settings
from app.web import create_app

LOGIN = ("firm", "pass-for-tests")


@pytest.fixture
def meta():
    """A stand-in for WhatsApp's servers."""
    class Handler(BaseHTTPRequestHandler):
        sent, break_sends, files = [], 0, {}

        def reply(self, code, body, kind="application/json"):
            self.send_response(code)
            self.send_header("Content-Type", kind)
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            if self.headers.get("Authorization") != "Bearer token":
                return self.reply(401, b"{}")
            name = self.path.rsplit("/", 1)[-1]
            if self.path.startswith("/files/"):
                return self.reply(200, Handler.files[name], "application/pdf")
            info = {"url": f"{Handler.url}/files/{name}", "mime_type": "application/pdf", "file_size": len(Handler.files[name])}
            self.reply(200, json.dumps(info).encode())

        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            if Handler.break_sends:
                Handler.break_sends -= 1
                return self.reply(500, b"{}")
            Handler.sent.append(body)
            self.reply(200, b"{}")

        def log_message(self, *_):
            pass

    server = HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    Handler.url = f"http://127.0.0.1:{server.server_port}"
    yield Handler
    server.shutdown()


@pytest.fixture
def web(tmp_path, meta):
    app = create_app(Settings(data_dir=str(tmp_path), demo=False, firm_password=LOGIN[1], firm_name="Crescent", wa_phone_number_id="555",
                              wa_token="token", wa_app_secret="secret", wa_verify_token="hello", wa_base_url=meta.url,
                              llm_base_url="", llm_model=""))
    with TestClient(app) as client:
        client.agent = app.state.agent
        client.worker = app.state.worker
        add_demo_client(client.agent.store)
        yield client


def hook(web, message, phone="971500000001", secret="secret", number="555"):
    body = json.dumps({"entry": [{"changes": [{"value": {"metadata": {"phone_number_id": number},
                                                          "messages": [{"from": phone, **message}]}}]}]}).encode()
    sign = "sha256=" + hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()
    return web.post("/webhook", content=body, headers={"X-Hub-Signature-256": sign}).status_code


def wait(check, seconds=15):
    end = time.time() + seconds
    while time.time() < end:
        if check():
            return True
        time.sleep(0.05)
    return False


def test_webhook_setup(web):
    ask = lambda token: web.get("/webhook", params={"hub.mode": "subscribe", "hub.verify_token": token, "hub.challenge": "42"})  # noqa: E731
    assert ask("hello").text == "42" and ask("wrong").status_code == 403


def test_whole_trip_over_whatsapp(web, meta):
    meta.files["m1"] = (SAMPLES / "02-missing-trn-and-due-date.pdf").read_bytes()
    assert hook(web, {"id": "w1", "type": "document", "document": {"id": "m1"}}) == 200
    assert wait(lambda: len(meta.sent) == 1)
    assert meta.sent[0]["to"] == "971500000001" and "TRN of Al Safa" in meta.sent[0]["text"]["body"]

    hook(web, {"id": "w1", "type": "document", "document": {"id": "m1"}})  # Meta repeats itself
    hook(web, {"id": "w2", "type": "text", "text": {"body": "100567890123403"}})
    hook(web, {"id": "w3", "type": "text", "text": {"body": "30 days"}})
    assert wait(lambda: len(meta.sent) == 3)
    assert "complete" in meta.sent[2]["text"]["body"]
    time.sleep(0.3)
    assert len(meta.sent) == 3 and len(web.agent.store.invoices()) == 1


def test_failed_send_is_tried_again_without_reading_twice(web, meta):
    meta.files["m1"] = (SAMPLES / "01-complete.pdf").read_bytes()
    meta.break_sends = 1
    hook(web, {"id": "w1", "type": "document", "document": {"id": "m1"}})
    assert wait(lambda: len(meta.sent) == 1)
    assert "is complete" in meta.sent[0]["text"]["body"]


def test_fake_webhooks_are_refused(web, meta):
    assert hook(web, {"id": "x", "type": "text", "text": {"body": "hi"}}, secret="guess") == 403
    assert web.post("/webhook", json={}).status_code == 403
    hook(web, {"id": "y", "type": "text", "text": {"body": "hi"}}, number="999")  # somebody else's number
    time.sleep(0.3)
    assert meta.sent == []


def test_strangers_get_no_reply_but_the_firm_sees_them(web, meta):
    hook(web, {"id": "s1", "type": "text", "text": {"body": "hi"}}, phone="971599999999")
    assert wait(lambda: web.get("/api/overview", auth=LOGIN).json()["strangers"])
    assert meta.sent == []


def test_firm_pages_need_the_password(web):
    for path in ("/", "/api/overview", "/export.xlsx", "/api/invoices/1/file"):
        assert web.get(path).status_code == 401
        assert web.get(path, auth=("firm", "wrong")).status_code == 401
    assert web.get("/", auth=LOGIN).status_code == 200
    assert web.get("/demo", auth=LOGIN).status_code == 404  # demo is off
    cross = web.post("/api/clients", data={"phone": "971501234567", "name": "X"}, auth=LOGIN, headers={"Sec-Fetch-Site": "cross-site"})
    assert cross.status_code == 403


def test_bad_input_is_refused(web):
    add = lambda **v: web.post("/api/clients", data={"phone": "971501234567", "name": "X", **v}, auth=LOGIN)  # noqa: E731
    assert add(trn="123").status_code == 400 and add(phone="5").status_code == 400
    assert add(trn="100888888800003").status_code == 200


def test_excel(web):
    client = web.agent.store.client("971500000001")
    for name in ("01-complete.pdf", "05-wrong-vat.pdf", "08-supplier-bill-no-trn.pdf"):
        web.agent.on_file(client, (SAMPLES / name).read_bytes(), "application/pdf")
    row = web.agent.store.invoices()[0]
    row["inv"].buyer.name = '=HYPERLINK("http://bad.example","click")'
    web.agent.store.save_invoice(row)

    book = load_workbook(io.BytesIO(web.get("/export.xlsx", auth=LOGIN).content))
    assert book.sheetnames == ["Clients", "Sales invoices", "Lines", "51 field check", "Supplier bills"]
    cell = book["Sales invoices"]["E2"]
    assert cell.data_type != "f" and cell.value.startswith("=HYPERLINK")
    assert book["51 field check"].max_row == 1 + 2 * 51
    assert book["Sales invoices"]["L2"].value == 7392
