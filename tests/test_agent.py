from datetime import UTC, datetime, timedelta
from decimal import Decimal

from app.models import Party


def test_complete_invoice_asks_nothing(chat):
    assert "is complete" in chat.send("01-complete.pdf")
    assert chat.invoice("BW-1041")["status"] == "complete"


def test_asks_then_finishes(chat):
    assert "TRN of Al Safa Boat Club" in chat.send("02-missing-trn-and-due-date.pdf")
    assert "not a full TRN" in chat.say("12345")
    assert "payment due" in chat.say("its 100 5678 9012 3403 thanks")
    assert "complete" in chat.say("30 days")
    row = chat.invoice("BW-1042")
    assert row["inv"].buyer.trn == "100567890123403" and str(row["inv"].due_date) == "2027-02-05"
    assert row["sources"]["buyer.trn"] == "client"


def test_a_customer_is_only_asked_about_once(chat):
    chat.send("02-missing-trn-and-due-date.pdf")
    chat.say("100567890123403")
    chat.say("paid")
    reply = chat.send("04-phone-photo.jpg")  # same customer
    assert "TRN" not in reply and "payment due" in reply
    assert chat.invoice("BW-1044")["sources"]["buyer.trn"] == "saved"


def test_own_trn_is_not_accepted_for_the_customer(chat):
    chat.send("02-missing-trn-and-due-date.pdf")
    assert "your own TRN" in chat.say("100234567800003")


def test_two_bad_answers_go_to_the_firm(chat):
    chat.send("02-missing-trn-and-due-date.pdf")
    chat.say("what")
    reply = chat.say("what?")
    assert "leave that one to Crescent" in reply and "payment due" in reply
    chat.say("10 days")
    assert "Client could not answer: buyer trn" in chat.agent.firm_list(chat.invoice("BW-1042"))


def test_firm_can_answer_for_the_client(chat):
    chat.send("02-missing-trn-and-due-date.pdf")
    chat.say("skip")
    chat.say("10 days")
    row = chat.invoice("BW-1042")
    assert row["status"] == "needs_firm"
    # Ticking the box is not enough while the TRN is really missing.
    assert chat.agent.recheck(row["id"], {"accept": True})["status"] == "needs_firm"
    assert chat.agent.recheck(row["id"], {"answers": {"buyer_trn": "100567890123403"}})["status"] == "complete"


def test_private_customer_needs_no_e_invoice(chat):
    chat.send("03-name-only-customer.pdf")
    assert "don't need an e-invoice" in chat.say("private")
    assert chat.invoice("BW-1043")["status"] == "not_needed"


def test_invoices_wait_in_line(chat):
    chat.send("02-missing-trn-and-due-date.pdf")
    assert "?" not in chat.send("03-name-only-customer.pdf")  # no second question on top of the first
    chat.say("100567890123403")
    assert "Next is invoice BW-1043" in chat.say("30 days")


def test_wrong_vat_goes_to_the_firm(chat):
    chat.send("05-wrong-vat.pdf")
    row = chat.invoice("BW-1045")
    assert row["status"] == "needs_firm" and "130.00" in chat.agent.firm_list(row)[0]
    assert chat.agent.recheck(row["id"], {"accept": True})["status"] == "complete"


def test_export_is_finished_by_the_firm(chat):
    chat.send("06-export-usd.pdf")
    row = chat.invoice("BW-1046")
    assert chat.agent.recheck(row["id"], {"accept": True})["status"] == "needs_firm"
    fixed = chat.agent.recheck(row["id"], {"tax_category": "Z", "exchange_rate": Decimal("3.6725"), "buyer_region": "Muscat"})
    assert fixed["status"] == "complete", chat.agent.firm_list(fixed)


def test_credit_note_needs_a_reason_even_if_ticked(chat):
    chat.send("07-credit-note.pdf")
    row = chat.invoice("CN-0012")
    assert chat.agent.recheck(row["id"], {"accept": True})["status"] == "needs_firm"
    assert chat.agent.recheck(row["id"], {"credit_reason": "DL8.61.1.D"})["status"] == "complete"


def test_supplier_bill_without_trn(chat):
    assert "Got the bill from Desert Tools" in chat.send("08-supplier-bill-no-trn.pdf")
    row = chat.invoice("7781")
    assert row["direction"] == "purchase" and "no valid supplier TRN" in chat.agent.firm_list(row)[0]


def test_same_file_twice(chat):
    chat.send("01-complete.pdf")
    assert "already have invoice BW-1041" in chat.send("01-complete.pdf")
    assert len(chat.agent.store.invoices()) == 1


def test_invoice_of_another_company(chat, agent):
    agent.store.add_client("971500000002", "Sand Cafe", Party(name="Sand Cafe LLC", trn="100888888800003"))
    other = type(chat)(agent, "971500000002")
    assert "not your company name" in other.send("02-missing-trn-and-due-date.pdf")
    row = agent.store.invoices()[0]
    assert row["direction"] == "other" and row["status"] == "needs_firm"
    # Unless the firm says it is theirs after all.
    agent.recheck(row["id"], {"is_theirs": True})
    assert agent.store.invoice(row["id"])["direction"] == "sale"


def test_unreadable_and_wrong_files(chat, agent):
    assert "could not read" in agent.on_file(chat.client, b"%PDF-1.4 broken", "application/pdf")
    assert "PDF files and photos" in agent.on_file(chat.client, b"x", "application/zip")


def test_human_takes_over(chat):
    chat.send("02-missing-trn-and-due-date.pdf")
    assert "asked Crescent Accounting" in chat.say("human")
    assert chat.say("are you there?") is None


def test_own_details_are_asked_once(agent, chat):
    agent.store.add_client("971500000003", "Blue Wave", Party(name="Blue Wave Marine Services LLC"))
    new = type(chat)(agent, "971500000003")
    assert "trade licence number" in new.send("01-complete.pdf")
    assert "Who issued" in new.say("784512")
    assert "complete" in new.say("Dubai DET")
    assert "TRN of Al Safa" in new.send("02-missing-trn-and-due-date.pdf")  # nothing about their own company
    assert agent.store.profile(new.client["id"]).licence_no == "784512"


def test_arabic(chat):
    chat.send("02-missing-trn-and-due-date.pdf")
    assert "رقم التسجيل الضريبي" in chat.say("عربي")
    assert "رقم الرخصة" in chat.say("غير مسجل")


def test_reminders(chat, agent):
    chat.send("02-missing-trn-and-due-date.pdf")
    start = datetime.now(UTC)
    agent.store.set_client(chat.client["id"], last_in=start.isoformat())
    assert agent.reminders(start + timedelta(hours=1)) == []
    assert agent.reminders(start + timedelta(hours=10))[0]["free_text"] is True
    late = agent.reminders(start + timedelta(hours=30))
    assert late[0]["free_text"] is False  # more than 24 hours, needs a template
    agent.reminded(late[0]["client"], late[0]["text"])
    assert agent.reminders(start + timedelta(hours=20)) == []
    chat.say("stop")
    assert agent.reminders(start + timedelta(days=9)) == []
