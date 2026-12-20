"""Everything is kept in one SQLite file plus a folder of invoices. One firm per install."""

import json
import sqlite3
import threading
import uuid
from datetime import UTC, datetime
from pathlib import Path

from .models import Invoice, Party
from .rules import company_key

SCHEMA = """
create table if not exists clients (
  id integer primary key, phone text unique not null, name text not null, lang text not null default 'en',
  profile text not null default '{}', ask_invoice integer, ask_key text, tries integer not null default 0,
  last_in text, paused integer not null default 0, opted_out integer not null default 0,
  reminders integer not null default 0, reminded_at text);
create table if not exists buyers (
  client_id integer not null, key text not null, data text not null, primary key (client_id, key));
create table if not exists invoices (
  id integer primary key, client_id integer not null, direction text not null, status text not null,
  data text not null, sources text not null default '{}', skipped text not null default '[]',
  accepted integer not null default 0, warnings text not null default '[]',
  file text, sha text, created text not null, updated text not null);
create table if not exists inbox (
  id text primary key, phone text not null, kind text not null, body text not null,
  state text not null default 'new', tries integer not null default 0, at text not null);
create table if not exists chat (
  id integer primary key, client_id integer not null, who text not null, text text not null, at text not null);
"""


def now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


class Store:
    def __init__(self, data_dir: str):
        self.dir = Path(data_dir)
        self.files = self.dir / "files"
        self.files.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(self.dir / "agent.db", check_same_thread=False, isolation_level=None)
        self.db.row_factory = sqlite3.Row
        self.lock = threading.RLock()
        with self.lock:
            self.db.execute("pragma journal_mode=wal")
            self.db.executescript(SCHEMA)

    def run(self, sql: str, *args) -> sqlite3.Cursor:
        with self.lock:
            return self.db.execute(sql, args)

    def all(self, sql: str, *args) -> list[dict]:
        with self.lock:
            return [dict(r) for r in self.db.execute(sql, args).fetchall()]

    def one(self, sql: str, *args) -> dict | None:
        rows = self.all(sql, *args)
        return rows[0] if rows else None

    # Clients

    def add_client(self, phone: str, name: str, profile: Party | None = None, lang: str = "en") -> dict:
        phone = "".join(c for c in phone if c.isdigit())
        profile = profile or Party()
        profile.name = profile.name or name
        profile.country = "AE"
        self.run("""insert into clients (phone, name, lang, profile) values (?,?,?,?)
                    on conflict (phone) do update set name=excluded.name, profile=excluded.profile""",
                 phone, name, lang, profile.model_dump_json())
        return self.client(phone)

    def client(self, phone: str) -> dict | None:
        return self.one("select * from clients where phone=?", phone)

    def client_by_id(self, client_id: int) -> dict:
        return self.one("select * from clients where id=?", client_id)

    def set_client(self, client_id: int, **values) -> None:
        cols = ", ".join(f"{k}=?" for k in values)
        self.run(f"update clients set {cols} where id=?", *values.values(), client_id)  # noqa: S608, names are ours

    def profile(self, client_id: int) -> Party:
        return Party.model_validate_json(self.client_by_id(client_id)["profile"])

    def save_profile(self, client_id: int, profile: Party) -> None:
        self.set_client(client_id, profile=profile.model_dump_json())

    # Customers of a client, so we only ask about each one once

    def buyer(self, client_id: int, name: str | None) -> dict | None:
        row = self.one("select data from buyers where client_id=? and key=?", client_id, company_key(name))
        return json.loads(row["data"]) if row else None

    def save_buyer(self, client_id: int, inv: Invoice) -> None:
        key = company_key(inv.buyer.name)
        if key and inv.buyer_kind != "private":
            data = {**inv.buyer.model_dump(), "kind": inv.buyer_kind}
            self.run("insert or replace into buyers (client_id, key, data) values (?,?,?)", client_id, key, json.dumps(data))

    # Invoices

    def save_file(self, content: bytes, suffix: str) -> str:
        name = f"{uuid.uuid4().hex}{suffix}"
        (self.files / name).write_bytes(content)
        return name

    def add_invoice(self, client_id: int, inv: Invoice, *, direction: str, status: str, sources: dict,
                    warnings: list[str], file: str, sha: str) -> int:
        return self.run(
            """insert into invoices (client_id, direction, status, data, sources, warnings, file, sha, created, updated)
               values (?,?,?,?,?,?,?,?,?,?)""",
            client_id, direction, status, inv.model_dump_json(), json.dumps(sources), json.dumps(warnings), file, sha,
            now(), now()).lastrowid

    def invoice(self, invoice_id: int) -> dict | None:
        row = self.one("select * from invoices where id=?", invoice_id)
        return self._open(row) if row else None

    def invoices(self, client_id: int | None = None) -> list[dict]:
        if client_id is None:
            rows = self.all("select * from invoices order by id")
        else:
            rows = self.all("select * from invoices where client_id=? order by id", client_id)
        return [self._open(r) for r in rows]

    @staticmethod
    def _open(row: dict) -> dict:
        row["inv"] = Invoice.model_validate_json(row.pop("data"))
        for key in ("sources", "skipped", "warnings"):
            row[key] = json.loads(row[key])
        return row

    def save_invoice(self, row: dict) -> None:
        self.run("update invoices set data=?, sources=?, skipped=?, status=?, accepted=?, warnings=?, updated=? where id=?",
                 row["inv"].model_dump_json(), json.dumps(row["sources"]), json.dumps(row["skipped"]), row["status"],
                 row["accepted"], json.dumps(row["warnings"]), now(), row["id"])

    # Messages

    def log(self, client_id: int, who: str, text: str) -> None:
        self.run("insert into chat (client_id, who, text, at) values (?,?,?,?)", client_id, who, text, now())

    def receive(self, message_id: str, phone: str, kind: str, body: dict) -> bool:
        """WhatsApp sends the same message again if we are slow. Returns False if we already have it."""
        return self.run("insert or ignore into inbox (id, phone, kind, body, at) values (?,?,?,?,?)",
                        message_id, phone, kind, json.dumps(body), now()).rowcount == 1
