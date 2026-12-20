"""What we keep about an invoice. Anything we could not read stays None, we never guess here."""

from datetime import date
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, Field


class Party(BaseModel):
    name: str | None = None
    trn: str | None = None
    licence_type: Literal["TL", "EID", "PAS", "CD"] | None = None
    licence_no: str | None = None
    licence_authority: str | None = None
    address: str | None = None
    city: str | None = None
    emirate: str | None = None
    country: str | None = None


class Line(BaseModel):
    name: str | None = None
    description: str | None = None
    quantity: Decimal | None = None
    unit: str | None = None
    unit_price: Decimal | None = None
    net: Decimal | None = None
    tax_rate: Decimal | None = None
    tax_amount: Decimal | None = None
    tax_category: str | None = None


class Invoice(BaseModel):
    kind: Literal["invoice", "credit_note", "other"] = "invoice"
    number: str | None = None
    issue_date: date | None = None
    due_date: date | None = None
    currency: str | None = None
    exchange_rate: Decimal | None = None
    seller: Party = Field(default_factory=Party)
    buyer: Party = Field(default_factory=Party)
    lines: list[Line] = Field(default_factory=list)
    subtotal: Decimal | None = None
    tax_total: Decimal | None = None
    total: Decimal | None = None
    amount_due: Decimal | None = None
    payment_means: str | None = None
    original_invoice: str | None = None

    # Set while we work on it, never read from the document.
    credit_reason: str | None = None
    buyer_kind: Literal["registered", "unregistered", "private"] | None = None
