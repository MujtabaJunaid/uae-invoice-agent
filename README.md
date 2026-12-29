# UAE invoice agent

A WhatsApp agent for accounting firms in the UAE. Their clients send a photo or PDF of an invoice. The agent reads it, checks it against the 51 fields the Ministry of Finance wants on an e-invoice, asks the client for whatever is missing, and gives the firm a clean Excel file.

It does not send e-invoices. Only an accredited service provider can do that. This gets the data ready for them.

https://github.com/user-attachments/assets/6d9b0365-d47f-4380-b17a-11e04851fb57

This is the real app running in demo mode, with made up invoices. Waiting and typing times are cut short. If the player does not load, the same video is in [proof/demo.mp4](proof/demo.mp4).

## Messy photos and scans

https://github.com/user-attachments/assets/8f6a248a-d711-45ca-ab4c-babf4b8bf175

A creased scan with a shadow over it, then a creased photo with wrong VAT. Same app, made up invoices, only the waiting for the reader is cut short. The video is also in [proof/messy-demo.mp4](proof/messy-demo.mp4).

I tested it on 48 generated photos that are crooked, creased, wavy and in shadow. All amounts and lines were right on all 48. On 39 of them everything else was right too. On the other 9 the seller address came out blank or a space was missing in the company name. The full result is in [proof/messy-photos.txt](proof/messy-photos.txt), and `python samples/messy.py` runs it again. The photos are made by a script, so real crumpled paper can still behave differently. That is why every photo is marked for the firm to compare with the original.

## Proof

| | |
| --- | --- |
| **It asks for the missing TRN** ![Agent asking the client for a missing TRN](proof/1-asks-for-missing-trn.png) | **Two answers later the invoice is ready** ![Invoice marked as ready with 51 of 51 fields](proof/2-invoice-ready.png) |
| **It reads a photo and remembers the customer** ![Agent only asking for the due date](proof/3-photo-remembers-customer.png) | **It catches wrong VAT** ![Firm page showing the VAT mistake](proof/4-wrong-vat-caught.png) |
| **Every value shows where it came from** ![Table with the 51 fields](proof/5-all-51-fields.png) | **Exports go to the accountant** ![Export invoice in dollars waiting for the accountant](proof/6-export-in-dollars.png) |
| **It reads a creased photo and still catches the wrong VAT** ![Firm page for the creased photo](proof/9-messy-photo-wrong-vat.png) | |
| **It works in Arabic** ![Conversation in Arabic](proof/7-arabic.png) | **The firm page on a phone** <br><img src="proof/8-firm-page-on-a-phone.png" alt="Firm page on a phone" width="220"> |

Also in the folder: [the Excel file from this run](proof/example-export.xlsx) and [the test results](proof/test-results.txt), 87 passed.

## Why now

| Business | Pick a provider by | Go live by |
| --- | --- | --- |
| Revenue of AED 50 million or more | 30 October 2026 | 1 January 2027 |
| Revenue under AED 50 million | 31 March 2027 | 1 July 2027 |

## Try it in 2 minutes

You need Python 3.11 or newer. No WhatsApp account and no API key.

```
pip install -e .
cp env.example .env
python -m app demo-client
python -m app serve
```

Open http://127.0.0.1:8000/demo and log in with user `firm` and the password from `.env`. The chat is on the left and the firm's view is on the right. Send the files in `samples/` one by one. All companies in them are made up.

A good order for a demo:

1. `01-complete.pdf` is fine, so it asks nothing.
2. `02-missing-trn-and-due-date.pdf` asks for the TRN. Reply `100567890123403`, then `30 days`.
3. `04-phone-photo.jpg` is the same customer, so it already knows the TRN.
4. `05-wrong-vat.pdf` has wrong VAT, so it goes to the accountant.
5. `08-supplier-bill-no-trn.pdf` is a supplier charging VAT with no TRN.
6. `10-messy-scan.pdf` and `11-creased-photo-wrong-vat.jpg` are the messy ones. They are copies of 02 and 05, so start with a clean `data` folder.

## How it behaves

* Asks one thing at a time. Two bad answers and it passes the question to the firm.
* Saves the client's own details and every customer, so each is asked about once.
* Understands `not registered`, `private`, `30 days`, `paid`, `skip`, `human` and `stop`.
* Works in English and Arabic. The client can switch by typing `arabic` or `english`.
* Never decides why VAT is 0%. Zero rated, exempt, outside scope and reverse charge are the accountant's call.
* Every value shows where it came from: the invoice, the client, saved details, or worked out.
* Ignores numbers it does not know, and shows them to the firm.

Meta charges for every reply since 1 October 2026, so it sends one message per turn and no small talk.

## Using a real model to read invoices

The built in reader is free and nothing leaves the server. It reads printed invoices, also from creased, crooked or shadowed photos and scans, but it does not read handwriting and odd layouts can confuse it. For real clients set a vision model in `.env`. Any OpenAI style API works:

```
LLM_BASE_URL=https://api.openai.com/v1
LLM_API_KEY=...
LLM_MODEL=...
```

Invoices then go to that company, so get the firm's written OK first. If the PDF has real text in it, the TRNs, invoice number and total are compared with that text, and anything that does not match is flagged.

## Connecting WhatsApp

1. Make a business app at developers.facebook.com and add WhatsApp.
2. Put the phone number ID, a permanent token, the app secret and a verify token of your choice in `.env`, and remove `DEMO=1`.
3. Put the app behind HTTPS, set the webhook to `https://your-domain/webhook`, and subscribe to `messages`.
4. Create a utility template called `invoice_info_needed` in `en` and `ar`. It is used for reminders after 24 hours. For example: `Hi {{1}}, we still need some details for invoice {{2}}. Reply here to continue.`
5. Run `python -m app remind` once a day. It sends at most one reminder a day and three in total.

Use one install per firm, in the firm's own cloud account, so their data stays with them.

```
docker build -t uae-invoice-agent .
docker run -p 8000:8000 --env-file .env -v "$PWD/data:/data" uae-invoice-agent
```

## Tests

```
pip install -e ".[dev]"
pytest
```

They cover the reader on all samples, the field rules, full conversations, and the whole WhatsApp trip against a fake Meta server.

## What it does not do yet

* Not tried on a real WhatsApp number, a real model or real client invoices.
* "Ready" means all 51 fields are filled and the numbers add up. It has not been run through the official PINT AE validator or a provider.
* TRNs are checked for shape only. Check new ones on the FTA website.
* If a customer is in a VAT group, their electronic address uses their own TIN, which can differ from the TRN on the invoice.
* Free zone, margin scheme, deemed supply, continuous supply, summary, agent and e-commerce invoices are treated as normal ones. The firm has to set field 5 for those.
* The Arabic text needs a read by a native speaker.
* One login for the whole firm.

## Where the rules come from

* [Mandatory fields, Ministry of Finance](https://mof.gov.ae/wp-content/uploads/2026/02/UAE-Electronic-Invoice-mandatory-fields_V-1.0-23Feb2026.pdf)
* [E-invoicing guidelines, Ministry of Finance](https://mof.gov.ae/wp-content/uploads/2026/10/UAE-Electronic-Invoicing-Guidelines_En.pdf)
* [WhatsApp message pricing, Meta](https://developers.facebook.com/documentation/business-messaging/whatsapp/pricing/non-template-messages/)
