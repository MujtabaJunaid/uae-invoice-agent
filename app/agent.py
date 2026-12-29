"""The conversation. A client sends an invoice, we say what is missing, they answer, the firm gets a clean record."""

import hashlib
import logging
import re
from datetime import UTC, datetime, timedelta
from difflib import SequenceMatcher

from . import rules
from .answers import (
    clean_trn,
    find_city,
    find_emirate,
    is_trn,
    parse_date,
    parse_due_date,
    says_not_registered,
    says_private_person,
    says_skip,
    western,
)
from .models import Invoice
from .store import Store
from .texts import say

log = logging.getLogger("agent")

FILE_TYPES = {"application/pdf": ".pdf", "image/jpeg": ".jpg", "image/png": ".png", "image/webp": ".webp"}
WINDOW = timedelta(hours=24)
MAX_REMINDERS = 3
SELLER_KEYS = ("trn", "licence_type", "licence_no", "licence_authority", "address", "city", "emirate")
BUYER_KEYS = (*SELLER_KEYS, "country")


class Agent:
    def __init__(self, store: Store, reader, firm_name: str):
        self.store, self.reader, self.firm = store, reader, firm_name

    # What comes in

    def on_file(self, client: dict, content: bytes, mime: str, name: str = "") -> str | None:
        """Returns one reply, or None when there is nothing worth paying for a message."""
        lang = client["lang"]
        self.store.log(client["id"], "client", f"Sent {name[:80] or 'a photo'}")
        suffix = FILE_TYPES.get(mime.split(";")[0].strip().lower())
        if not suffix:
            return self._reply(client, say(lang, "format"))

        sha = hashlib.sha256(content).hexdigest()
        if old := self.store.one("select id from invoices where client_id=? and sha=?", client["id"], sha):
            return self._reply(client, say(lang, "duplicate", number=self.store.invoice(old["id"])["inv"].number or ""))

        file = self.store.save_file(content, suffix)
        try:
            inv, warnings = self.reader.read(content, suffix)
        except Exception:
            log.exception("could not read %s", file)
            inv, warnings = None, []
        if inv is None:
            self._keep(client, Invoice(kind="other"), "other", "needs_firm", ["Could not read this file"], file, sha)
            return self._reply(client, say(lang, "unreadable"))
        if inv.kind == "other":
            self._keep(client, inv, "other", "needs_firm", ["Not an invoice, please look at it"], file, sha)
            return self._reply(client, say(lang, "other", firm=self.firm))

        sources = _read_paths(inv)
        profile = self.store.profile(client["id"])
        direction, note = _direction(inv, profile)
        warnings += note
        if direction == "purchase":
            return self._on_bill(client, inv, sources, warnings, file, sha)
        if direction == "other":
            self._keep(client, inv, "other", "needs_firm", warnings, file, sha, sources)
            return self._reply(client, say(lang, "not_yours", seller=inv.seller.name, firm=self.firm))

        if copy := self._same_number(client["id"], inv):
            return self._reply(client, say(lang, "duplicate", number=copy))

        self._fill_from_memory(client["id"], inv, sources, warnings)
        invoice_id = self._keep(client, inv, "sale", "new", warnings, file, sha, sources)
        row = self.store.invoice(invoice_id)
        row["skipped"] = self._own_details_skipped(client["id"])
        left = self._settle(row)
        self._learn(client["id"], inv, warnings)

        key = "got.credit" if inv.kind == "credit_note" else "got"
        text = say(lang, key, number=inv.number or "", buyer=inv.buyer.name or say(lang, "your customer"), total=_total(inv))
        busy = client["ask_invoice"] and client["ask_invoice"] != invoice_id
        if client["paused"] or busy:
            return self._reply(client, text)
        if not left:
            return self._reply(client, f"{text}\n{self._closing(client, row)}")
        count = say(lang, "got.one") if len(left) == 1 else say(lang, "got.more", count=len(left))
        return self._reply(client, f"{text}\n{count}\n\n{self._ask(client, row, left[0])}")

    def on_text(self, client: dict, text: str) -> str | None:
        self.store.log(client["id"], "client", text)
        lang, low = client["lang"], text.strip().lower().strip(" .!*")
        set_client = lambda **v: self.store.set_client(client["id"], **v)

        if low in {"stop", "unsubscribe", "إيقاف", "ايقاف", "توقف"}:
            set_client(opted_out=1)
            return self._reply(client, say(lang, "stop"))
        if low == "start":
            set_client(opted_out=0)
            return self._reply(client, say(lang, "start"))
        if low in {"arabic", "عربي", "العربية"} or low in {"english", "انجليزي", "إنجليزي"}:
            client["lang"] = "en" if low in {"english", "انجليزي", "إنجليزي"} else "ar"
            set_client(lang=client["lang"])
            follow = self._repeat(client)
            return self._reply(client, say(client["lang"], "lang") + (f"\n\n{follow}" if follow else ""))
        if low in {"human", "agent", "person", "accountant", "call me", "موظف", "إنسان", "انسان", "محاسب"}:
            set_client(paused=1)
            return self._reply(client, say(lang, "human", firm=self.firm))
        if client["paused"]:
            return None  # A person from the firm has this chat now.

        row = self.store.invoice(client["ask_invoice"]) if client["ask_invoice"] else None
        if not row or not client["ask_key"]:
            return self._reply(client, say(lang, "help"))

        key = client["ask_key"]
        if says_skip(text):
            return self._reply(client, self._skip(client, row, key))
        error = apply_answer(key, text, row["inv"], row["sources"], self.store.profile(client["id"]))
        if error:
            # Two tries, then it goes to the firm. Nobody likes a bot that asks the same thing forever.
            if client["tries"] >= 1:
                return self._reply(client, self._skip(client, row, key))
            set_client(tries=client["tries"] + 1)
            return self._reply(client, say(lang, f"bad.{error}"))

        self._remember(client["id"], key, row["inv"])
        return self._reply(client, self._advance(client, row))

    def on_other(self, client: dict) -> str | None:
        """Voice notes, stickers, locations and so on."""
        self.store.log(client["id"], "client", "[message type not supported]")
        return None if client["paused"] else self._reply(client, say(client["lang"], "format"))

    # Moving forward

    def _advance(self, client: dict, row: dict) -> str:
        """After an answer: the next question on this invoice, or the next invoice that needs something."""
        left = self._settle(row)
        if left:
            return self._ask(client, row, left[0])
        text = self._closing(client, row)
        self.store.set_client(client["id"], ask_invoice=None, ask_key=None, tries=0)
        for other in self.store.invoices(client["id"]):
            # A saved answer may have finished the waiting ones too, so check them again.
            if other["id"] == row["id"] or other["status"] != "waiting":
                continue
            self._fill_from_memory(client["id"], other["inv"], other["sources"], other["warnings"])
            if more := self._settle(other):
                return f"{text}\n\n{say(client['lang'], 'next', number=other['inv'].number or '')} " + self._ask(client, other, more[0])
        return text

    def _settle(self, row: dict) -> list[str]:
        """Work out the status and save. Returns the questions still open for the client."""
        inv = row["inv"]
        rules.fill_gaps(inv)
        left = [q for q in rules.questions(inv) if q not in row["skipped"]]
        if left:
            row["status"] = "waiting"
        elif inv.buyer_kind == "private":
            row["status"] = "not_needed"
        else:
            row["status"] = "needs_firm" if self.firm_list(row) else "complete"
        self.store.save_invoice(row)
        return left

    def firm_list(self, row: dict) -> list[str]:
        """What the accountant still has to look at for this invoice."""
        inv = row["inv"]
        if row["direction"] == "other":
            return [] if row["accepted"] else row["warnings"]
        if row["direction"] == "purchase":
            return [] if row["accepted"] else row["warnings"] + rules.purchase_problems(inv)
        if inv.buyer_kind == "private":
            return []
        open_questions = rules.questions(inv)
        out = [f"Client could not answer: {q.replace('_', ' ')}" for q in row["skipped"] if q in open_questions]
        hard = rules.problems(inv, self.store.profile(row["client_id"]).trn)
        empty = [f.name for f in rules.fields(inv, row["sources"]) if f.state == "missing"]
        missing = [f"Still empty: {', '.join(empty)}"] if empty else []
        if row["accepted"]:
            # Ticking "checked" clears warnings about the numbers, never something that is really missing.
            return out + [h for h in hard if h in rules.MUST_FILL or h.startswith("Invoice is in")] + missing
        return out + row["warnings"] + hard + missing

    def _ask(self, client: dict, row: dict, key: str) -> str:
        self.store.set_client(client["id"], ask_invoice=row["id"], ask_key=key, tries=0)
        buyer = row["inv"].buyer.name or say(client["lang"], "your customer")
        return say(client["lang"], f"ask.{key}", buyer=buyer)

    def _repeat(self, client: dict) -> str | None:
        row = self.store.invoice(client["ask_invoice"]) if client["ask_invoice"] else None
        return self._ask(client, row, client["ask_key"]) if row and client["ask_key"] else None

    def _skip(self, client: dict, row: dict, key: str) -> str:
        row["skipped"].append(key)
        return f"{say(client['lang'], 'passed', firm=self.firm)}\n\n{self._advance(client, row)}"

    def _closing(self, client: dict, row: dict) -> str:
        key = {"complete": "done", "not_needed": "done.private"}.get(row["status"], "done.firm")
        return say(client["lang"], key, number=row["inv"].number or "", firm=self.firm)

    def _reply(self, client: dict, text: str) -> str:
        self.store.log(client["id"], "agent", text)
        return text

    # Remembering things

    def _fill_from_memory(self, client_id: int, inv: Invoice, sources: dict, warnings: list[str]) -> None:
        """Our client's own details and any customer we have seen before."""
        profile = self.store.profile(client_id)
        same_trn = profile.trn and inv.seller.trn == profile.trn and any("photo" in w for w in warnings)
        if not inv.seller.name or same_trn or _alike(inv.seller.name, profile.name):
            inv.seller.name = profile.name
        for key in SELLER_KEYS:
            if getattr(profile, key) and not getattr(inv.seller, key):
                setattr(inv.seller, key, getattr(profile, key))
                sources[f"seller.{key}"] = "saved"
        for party, side in ((inv.seller, "seller"), (inv.buyer, "buyer")):
            if party.address and not party.emirate and (not party.country or party.country == "AE"):
                party.emirate, party.city = find_emirate(party.address), party.city or find_city(party.address)
                if party.emirate:
                    sources[f"{side}.emirate"] = sources[f"{side}.city"] = "worked out from the address"
        inv.seller.country = "AE"

        known = self.store.buyer(client_id, inv.buyer.name)
        if not known:
            return
        if known["trn"] and inv.buyer.trn and known["trn"] != inv.buyer.trn:
            note = f"Customer TRN is {inv.buyer.trn} here but was {known['trn']} before"
            if note not in warnings:
                warnings.append(note)
        for key in BUYER_KEYS:
            if known.get(key) and not getattr(inv.buyer, key):
                setattr(inv.buyer, key, known[key])
                sources[f"buyer.{key}"] = "saved"
        if not inv.buyer.trn and not inv.buyer_kind:
            inv.buyer_kind = known.get("kind")

    def _remember(self, client_id: int, key: str, inv: Invoice) -> None:
        if key.startswith("seller_"):
            profile = self.store.profile(client_id)
            for name in SELLER_KEYS:
                if getattr(inv.seller, name):
                    setattr(profile, name, getattr(inv.seller, name))
            self.store.save_profile(client_id, profile)
        elif key.startswith("buyer_"):
            self.store.save_buyer(client_id, inv)

    def _learn(self, client_id: int, inv: Invoice, warnings: list[str]) -> None:
        """Good invoices teach us too: save the TRN and address so the next one needs fewer questions."""
        if is_trn(inv.buyer.trn) and not any("but was" in w for w in warnings):
            self.store.save_buyer(client_id, inv)
        profile = self.store.profile(client_id)
        if _alike(inv.seller.name, profile.name):
            for name in SELLER_KEYS:
                value = getattr(inv.seller, name)
                if value and not getattr(profile, name) and (name != "trn" or is_trn(value)):
                    setattr(profile, name, value)
            self.store.save_profile(client_id, profile)

    def _own_details_skipped(self, client_id: int) -> list[str]:
        """If they did not know their own licence number last time, don't ask again on every invoice."""
        keys = [k for row in self.store.invoices(client_id) for k in row["skipped"] if k.startswith("seller_")]
        return sorted(set(keys))

    def _keep(self, client, inv, direction, status, warnings, file, sha, sources=None) -> int:
        return self.store.add_invoice(client["id"], inv, direction=direction, status=status, sources=sources or {},
                                      warnings=warnings, file=file, sha=sha)

    def _same_number(self, client_id: int, inv: Invoice) -> str | None:
        if not inv.number:
            return None
        for row in self.store.invoices(client_id):
            same = row["direction"] == "sale" and row["inv"].kind == inv.kind and row["inv"].number == inv.number
            if same and row["inv"].total == inv.total:
                return inv.number
        return None

    def _on_bill(self, client, inv, sources, warnings, file, sha) -> str:
        rules.fill_gaps(inv)
        status = "needs_firm" if warnings or rules.purchase_problems(inv) else "complete"
        self._keep(client, inv, "purchase", status, warnings, file, sha, sources)
        return self._reply(client, say(client["lang"], "got.bill", seller=inv.seller.name or "?", total=_total(inv), firm=self.firm))

    # For the firm

    def recheck(self, invoice_id: int, changes: dict) -> dict:
        """The accountant fixed something on the firm page."""
        row = self.store.invoice(invoice_id)
        inv = row["inv"]
        if changes.get("is_theirs") and row["direction"] == "other" and inv.kind != "other":
            # The invoice shows a brand name and we know them by the legal name. Very common.
            row["direction"], row["warnings"] = "sale", []
            inv.seller.name = None
            self.store.run("update invoices set direction='sale' where id=?", invoice_id)
            self._fill_from_memory(row["client_id"], inv, row["sources"], row["warnings"])
            rules.fill_gaps(inv)
        for key, text in (changes.get("answers") or {}).items():
            if text and key in row["skipped"]:
                if error := apply_answer(key, text, inv, row["sources"], self.store.profile(row["client_id"])):
                    raise ValueError(say("en", f"bad.{error}"))
                self._remember(row["client_id"], key, inv)
        if changes.get("tax_category"):
            for line in inv.lines:
                if line.tax_rate == 0 and not line.tax_category:
                    line.tax_category = changes["tax_category"]
        if changes.get("exchange_rate"):
            inv.exchange_rate = changes["exchange_rate"]
            row["sources"]["exchange_rate"] = "accountant"
        if changes.get("buyer_region") and rules.is_export(inv):
            inv.buyer.emirate = changes["buyer_region"]
            inv.buyer.city = inv.buyer.city or changes["buyer_region"]
            row["sources"]["buyer.emirate"] = row["sources"]["buyer.city"] = "accountant"
        if changes.get("credit_reason"):
            inv.credit_reason = changes["credit_reason"]
        if changes.get("accept"):
            row["accepted"] = 1
        if row["direction"] == "sale":
            # New things can come up after an answer, for example the licence of a customer with no TRN.
            row["skipped"] += [q for q in rules.questions(inv) if q not in row["skipped"] and changes.get("answers")]
            self._settle(row)
        else:
            row["status"] = "needs_firm" if self.firm_list(row) else "complete"
            self.store.save_invoice(row)
        return row

    def reminders(self, at: datetime | None = None) -> list[dict]:
        """Who to nudge. At most one a day and three in total, and never people who said stop."""
        at = at or datetime.now(UTC)
        out = []
        for client in self.store.all("select * from clients where ask_invoice is not null and paused=0 and opted_out=0"):
            last = datetime.fromisoformat(client["last_in"]) if client["last_in"] else None
            nudged = datetime.fromisoformat(client["reminded_at"]) if client["reminded_at"] else None
            if not last or at - last < timedelta(hours=4) or client["reminders"] >= MAX_REMINDERS:
                continue
            if nudged and at - nudged < WINDOW:
                continue
            row = self.store.invoice(client["ask_invoice"])
            number = row["inv"].number or ""
            hello = say(client["lang"], "remind", name=client["name"], number=number)
            out.append({"client": client, "free_text": at - last < WINDOW, "number": number,
                        "text": f"{hello}\n\n{self._repeat(client)}"})
        return out

    def reminded(self, client: dict, text: str) -> None:
        self.store.log(client["id"], "agent", text)
        self.store.set_client(client["id"], reminders=client["reminders"] + 1,
                              reminded_at=datetime.now(UTC).isoformat(timespec="seconds"))


def apply_answer(key: str, text: str, inv: Invoice, sources: dict, profile) -> str | None:
    """Put one answer on the invoice. Returns the name of the error text if we can not use it."""
    text = text.strip()[:300]
    side, _, what = key.partition("_")
    party = inv.seller if side == "seller" else inv.buyer

    if key == "number" or key == "original_invoice":
        found = re.search(r"[A-Za-z0-9][\w\-/#.]*\d[\w\-/]*|\d+", western(text))
        if not found:
            return "text"
        setattr(inv, key, found[0])
    elif key == "issue_date":
        inv.issue_date = parse_date(text)
        if not inv.issue_date:
            return "date"
    elif key == "due_date":
        inv.due_date = parse_due_date(text, inv.issue_date)
        if not inv.due_date:
            return "due_date"
    elif what == "name":
        if not re.search(r"\w{2}", text):
            return "text"
        party.name = text
    elif what == "trn":
        runs = [clean_trn(r) for r in re.findall(r"\d[\d\s\-]{8,}\d", western(text))]
        trn = next((r for r in runs if is_trn(r)), None)
        if trn and side == "buyer" and trn == profile.trn:
            return "own_trn"
        if trn:
            party.trn = trn
            if side == "buyer":
                inv.buyer_kind = "registered"
        elif side == "buyer" and says_private_person(text):
            inv.buyer_kind = "private"
        elif side == "buyer" and says_not_registered(text):
            party.trn, inv.buyer_kind = None, "unregistered"
            return None
        else:
            return "trn"
    elif what == "licence":
        found = re.search(r"(?=[A-Za-z0-9\-/]*\d)[A-Za-z0-9][A-Za-z0-9\-/]{2,}", western(text))
        if not found:
            return "text"
        party.licence_no, party.licence_type = found[0], "TL"
        rest = re.sub(r"\b(issued|by|from|licence|license|trade|number|no|is|and|the)\b", " ",
                      western(text).replace(found[0], " "), flags=re.IGNORECASE)
        rest = re.sub(r"\s+", " ", re.sub(r"[,.:;]", " ", rest)).strip()
        if len(rest) >= 3 and not party.licence_authority:
            party.licence_authority = rest
        sources[f"{side}.licence_no"] = "client"
    elif what == "authority":
        if not re.search(r"[^\W\d]{2}", text):
            return "text"
        party.licence_authority = text
    elif what == "address":
        if len(text) < 5 or not re.search(r"[^\W\d]{3}", text):
            return "text"
        party.address, party.emirate, party.city = text, find_emirate(text), find_city(text)
        if party.emirate:
            party.country = "AE"
            sources[f"{side}.emirate"] = sources[f"{side}.city"] = "client"
    elif what == "emirate":
        party.emirate = find_emirate(text)
        if not party.emirate:
            return "emirate"
        party.city, party.country = party.city or find_city(text), "AE"
        sources[f"{side}.city"] = "client"
    sources[f"{side}.{what}" if side in ("buyer", "seller") else key] = "client"
    return None


def _total(inv: Invoice) -> str:
    return f"{inv.currency or ''} {inv.total:,.2f}".strip() if inv.total is not None else "?"


def _read_paths(inv: Invoice) -> dict[str, str]:
    """Mark everything the reader found, so the firm can see where each value came from."""
    out = {}
    for key, value in inv.model_dump().items():
        if isinstance(value, dict):
            out |= {f"{key}.{k}": "invoice" for k, v in value.items() if v}
        elif value not in (None, []):
            out[key] = "invoice"
    return out


def _alike(a: str | None, b: str | None) -> bool:
    x, y = rules.company_key(a), rules.company_key(b)
    return bool(x and y) and SequenceMatcher(None, x, y).ratio() > 0.85


def _direction(inv: Invoice, profile) -> tuple[str, list[str]]:
    """Is this an invoice our client sent, or a bill they got?"""
    if profile.trn and inv.seller.trn == profile.trn:
        return "sale", []
    if profile.trn and inv.buyer.trn == profile.trn:
        return "purchase", []
    if _alike(inv.seller.name, profile.name):
        return "sale", []
    if _alike(inv.buyer.name, profile.name):
        return "purchase", []
    if not inv.seller.name:
        return "sale", ["Could not read the seller's name, please check this invoice belongs to this client"]
    return "other", [f"The seller on the invoice is '{inv.seller.name}', not this client"]
