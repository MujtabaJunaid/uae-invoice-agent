"""The web app: the WhatsApp webhook, the firm page, and a browser demo that needs no WhatsApp account."""

import hmac
import json
import logging
import threading
import uuid
from contextlib import asynccontextmanager
from decimal import Decimal, InvalidOperation
from pathlib import Path

from fastapi import Body, Depends, FastAPI, File, Form, HTTPException, Query, Request, UploadFile
from fastapi.responses import FileResponse, HTMLResponse, PlainTextResponse, Response
from fastapi.security import HTTPBasic, HTTPBasicCredentials

from . import rules
from .agent import Agent
from .answers import clean_trn, find_city, find_emirate, is_trn
from .config import Settings, load_env_file
from .export import STATUS, workbook
from .models import Party
from .reader import make_reader
from .store import Store, now
from .whatsapp import MAX_FILE, WhatsApp, messages_in, signed_by_meta

log = logging.getLogger("web")
STATIC = Path(__file__).parent / "static"
MAX_TRIES = 3
XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


class Worker:
    """
    Handles messages one by one, in the background.

    Meta wants an answer to the webhook within seconds and reading an invoice takes longer. So the webhook only
    writes the message down, and this picks it up. If we crash halfway, the message is still there on restart.
    """

    def __init__(self, agent: Agent, whatsapp: WhatsApp, turn: threading.Lock):
        self.agent, self.store, self.whatsapp, self.turn = agent, agent.store, whatsapp, turn
        self.wake, self.stopping = threading.Event(), False
        self.thread = threading.Thread(target=self._loop, daemon=True)

    def start(self):
        self.thread.start()

    def stop(self):
        self.stopping = True
        self.wake.set()
        self.thread.join(timeout=10)

    def _loop(self):
        while not self.stopping:
            try:
                busy = self.step()
            except Exception:
                log.exception("worker step failed")
                busy = False
            if not busy:
                self.wake.wait(timeout=5)
                self.wake.clear()

    def step(self) -> bool:
        item = self.store.one("select * from inbox where state='new' order by tries, rowid limit 1")
        if not item:
            return False
        try:
            if item["kind"] != "reply":
                self._answer(item)
            else:
                self.whatsapp.text(item["phone"], json.loads(item["body"])["text"])
            self.store.run("update inbox set state='done' where id=?", item["id"])
            return True
        except Exception:
            tries = item["tries"] + 1
            log.exception("message %s failed, try %s", item["id"], tries)
            self.store.run("update inbox set tries=?, state=? where id=?", tries, "failed" if tries >= MAX_TRIES else "new", item["id"])
            return False  # wait a little before the next try

    def _answer(self, item: dict) -> None:
        client = self.store.client(item["phone"])
        if not client:
            # We don't reply to strangers. It costs money, and it could be anyone. The firm page lists them.
            self.store.run("update inbox set kind='stranger' where id=?", item["id"])
            return
        message = json.loads(item["body"])
        self.store.set_client(client["id"], last_in=item["at"], reminders=0)
        kind = message.get("type")
        if kind in ("image", "document"):
            content, mime = self.whatsapp.download(message[kind]["id"])
            with self.turn:
                reply = self.agent.on_file(self.store.client(item["phone"]), content, mime,
                                           message[kind].get("filename", ""))
        elif kind == "text":
            with self.turn:
                reply = self.agent.on_text(self.store.client(item["phone"]), message["text"]["body"])
        elif kind in ("reaction", "system", "unsupported"):
            reply = None
        else:
            reply = self.agent.on_other(client)
        if reply:
            # Sending is its own step. If it fails we retry the send, and never read the invoice twice.
            self.store.receive(f"reply:{item['id']}", item["phone"], "reply", {"text": reply})


def create_app(settings: Settings | None = None) -> FastAPI:
    if settings is None:
        load_env_file()
        settings = Settings()
    settings.check()
    store = Store(settings.data_dir)
    agent = Agent(store, make_reader(settings), settings.firm_name)
    whatsapp = WhatsApp(settings)
    turn = threading.Lock()  # a client's answer and a fix by the firm must not overwrite each other
    worker = Worker(agent, whatsapp, turn)

    @asynccontextmanager
    async def lifespan(_):
        worker.start()
        yield
        worker.stop()

    app = FastAPI(title="UAE invoice agent", lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
    app.state.agent, app.state.worker, app.state.settings = agent, worker, settings
    basic = HTTPBasic(auto_error=False)

    def firm(request: Request, login: HTTPBasicCredentials | None = Depends(basic)):
        if request.headers.get("sec-fetch-site") == "cross-site" and request.method != "GET":
            raise HTTPException(403)  # another website trying to use the firm's login
        if settings.demo and not settings.firm_password:
            return
        good = login and login.username == "firm" and hmac.compare_digest(login.password.encode(), settings.firm_password.encode())
        if not good:
            raise HTTPException(401, "Please log in", {"WWW-Authenticate": "Basic"})

    @app.get("/health")
    def health():
        return {"ok": True}

    # WhatsApp

    @app.get("/webhook")
    def confirm(mode: str = Query("", alias="hub.mode"), token: str = Query("", alias="hub.verify_token"),
                challenge: str = Query("", alias="hub.challenge")):
        if mode == "subscribe" and settings.wa_verify_token and hmac.compare_digest(
                token.encode(), settings.wa_verify_token.encode()):
            return PlainTextResponse(challenge)
        raise HTTPException(403)

    @app.post("/webhook")
    async def webhook(request: Request):
        body = await request.body()
        if not signed_by_meta(settings.wa_app_secret, body, request.headers.get("x-hub-signature-256")):
            raise HTTPException(403)
        for message in messages_in(json.loads(body), settings.wa_phone_number_id):
            store.receive(message["id"], message["from"], "message", message)
        worker.wake.set()
        return {"ok": True}

    # The firm

    @app.get("/", dependencies=[Depends(firm)])
    def firm_page():
        return HTMLResponse((STATIC / "firm.html").read_text(encoding="utf-8"))

    @app.get("/api/overview", dependencies=[Depends(firm)])
    def overview():
        clients = store.all("select id, name, phone, lang, paused, opted_out from clients order by name")
        names = {c["id"]: c["name"] for c in clients}
        strangers = store.all("select phone, max(at) at, count(*) n from inbox where kind='stranger' group by phone")
        stuck = store.one("select count(*) n from inbox where state='failed'")["n"]
        return {"firm": settings.firm_name, "demo": settings.demo, "clients": clients, "strangers": strangers, "stuck": stuck,
                "categories": rules.CATEGORIES, "credit_reasons": rules.CREDIT_REASONS,
                "invoices": [card(r, names) for r in reversed(store.invoices())]}

    def card(r: dict, names: dict) -> dict:
        inv = r["inv"]
        sale = r["direction"] == "sale"
        fields = rules.fields(inv, r["sources"]) if sale and r["status"] != "not_needed" else []
        still_open = rules.questions(inv) if sale else []
        return {
            "id": r["id"], "client": names.get(r["client_id"]), "client_id": r["client_id"], "direction": r["direction"],
            "status": r["status"], "status_text": STATUS[r["status"]], "number": inv.number, "kind": inv.kind,
            "party": inv.buyer.name if sale else inv.seller.name, "currency": inv.currency,
            "total": None if inv.total is None else f"{inv.total:,.2f}", "todo": agent.firm_list(r),
            "filled": sum(f.state != "missing" for f in fields), "fields": [vars(f) for f in fields],
            "ask": [q for q in r["skipped"] if q in still_open],
            "waiting_for": [q for q in still_open if q not in r["skipped"]],
            "needs_category": sale and any(x.tax_rate == 0 and not rules.line_category(x) for x in inv.lines),
            "needs_rate": sale and bool(inv.currency and inv.currency != "AED" and not inv.exchange_rate),
            "needs_region": sale and rules.is_export(inv) and not inv.buyer.emirate,
            "needs_reason": sale and inv.kind == "credit_note" and not inv.credit_reason,
            "could_be_theirs": r["direction"] == "other" and inv.kind != "other", "accepted": bool(r["accepted"]),
        }

    @app.post("/api/clients", dependencies=[Depends(firm)])
    def add_client(phone: str = Form(), name: str = Form(), trn: str = Form(""), licence_no: str = Form(""),
                   licence_authority: str = Form(""), address: str = Form(""), lang: str = Form("en")):
        if sum(c.isdigit() for c in phone) < 8:
            raise HTTPException(400, "Phone number needs the country code, like 971501234567")
        if trn and not is_trn(clean_trn(trn)):
            raise HTTPException(400, "The TRN should have 15 digits, start with 1 and end with 03")
        profile = Party(name=name, trn=clean_trn(trn), licence_no=licence_no or None, licence_authority=licence_authority or None,
                        licence_type="TL" if licence_no else None, address=address or None, emirate=find_emirate(address),
                        city=find_city(address))
        return {"id": store.add_client(phone, name, profile, "ar" if lang == "ar" else "en")["id"]}

    @app.post("/api/clients/{client_id}/resume", dependencies=[Depends(firm)])
    def resume(client_id: int):
        store.set_client(client_id, paused=0)
        return {"ok": True}

    @app.post("/api/invoices/{invoice_id}", dependencies=[Depends(firm)])
    def fix(invoice_id: int, data: dict = Body()):
        if not store.invoice(invoice_id):
            raise HTTPException(404)
        changes: dict = {"accept": bool(data.get("accept")), "is_theirs": bool(data.get("is_theirs")),
                         "answers": {str(k): str(v) for k, v in (data.get("answers") or {}).items()}}
        if data.get("tax_category"):
            if data["tax_category"] not in ("Z", "E", "O", "AE"):
                raise HTTPException(400, "Unknown VAT category")
            changes["tax_category"] = data["tax_category"]
        if data.get("buyer_region"):
            changes["buyer_region"] = str(data["buyer_region"]).strip()[:80]
        if data.get("credit_reason"):
            if data["credit_reason"] not in rules.CREDIT_REASONS:
                raise HTTPException(400, "Unknown reason")
            changes["credit_reason"] = data["credit_reason"]
        if data.get("exchange_rate"):
            try:
                changes["exchange_rate"] = Decimal(str(data["exchange_rate"]))
            except InvalidOperation:
                raise HTTPException(400, "The rate has to be a number, like 3.6725") from None
            if not changes["exchange_rate"].is_finite() or changes["exchange_rate"] <= 0:
                raise HTTPException(400, "The rate has to be above zero")
        with turn:
            try:
                row = agent.recheck(invoice_id, changes)
            except ValueError as error:
                raise HTTPException(400, str(error)) from None
        return {"status": row["status"]}

    @app.get("/api/invoices/{invoice_id}/file", dependencies=[Depends(firm)])
    def original(invoice_id: int):
        row = store.invoice(invoice_id)
        if not row:
            raise HTTPException(404)
        return FileResponse(store.files / row["file"], headers={"X-Content-Type-Options": "nosniff"})

    @app.get("/export.xlsx", dependencies=[Depends(firm)])
    def export():
        return Response(workbook(agent), media_type=XLSX,
                        headers={"Content-Disposition": f'attachment; filename="invoices-{now()[:10]}.xlsx"'})

    # Browser demo

    if settings.demo:
        @app.get("/demo", dependencies=[Depends(firm)])
        def demo_page():
            return HTMLResponse((STATIC / "demo.html").read_text(encoding="utf-8"))

        @app.get("/api/chat/{client_id}", dependencies=[Depends(firm)])
        def chat(client_id: int):
            return store.all("select who, text, at from chat where client_id=? order by id", client_id)

        @app.post("/api/chat/{client_id}", dependencies=[Depends(firm)])
        def talk(client_id: int, text: str = Form(""), file: UploadFile | None = File(None)):
            client = store.client_by_id(client_id)
            if not client:
                raise HTTPException(404)
            with turn:
                store.set_client(client_id, last_in=now())
                client = store.client_by_id(client_id)
                if file:
                    content = file.file.read(MAX_FILE + 1)
                    if len(content) > MAX_FILE:
                        raise HTTPException(400, "That file is too big")
                    reply = agent.on_file(client, content, file.content_type or "", file.filename or "")
                else:
                    reply = agent.on_text(client, text)
            return {"reply": reply, "id": uuid.uuid4().hex}

    return app
