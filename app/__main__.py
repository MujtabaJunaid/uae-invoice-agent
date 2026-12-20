"""
python -m app serve                  start the app
python -m app remind                 send reminders, run this once a day from cron
python -m app demo-client            add a made up client for the demo
"""

import argparse
import logging

from .agent import Agent
from .config import Settings, load_env_file
from .models import Party
from .reader import make_reader
from .store import Store
from .whatsapp import WhatsApp

log = logging.getLogger("remind")


def add_demo_client(store: Store) -> dict:
    return store.add_client("971500000001", "Blue Wave Marine", Party(
        name="Blue Wave Marine Services LLC", trn="100234567800003", licence_type="TL", licence_no="784512",
        licence_authority="Dubai DET", address="Warehouse 14, Al Quoz Industrial 3, Dubai", city="Dubai", emirate="DXB"))


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)
    parser = argparse.ArgumentParser(prog="python -m app", description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    parser.add_argument("command", choices=["serve", "remind", "demo-client"])
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8000)
    args = parser.parse_args()
    load_env_file()
    settings = Settings()

    if args.command == "serve":
        import uvicorn
        uvicorn.run("app.web:create_app", factory=True, host=args.host, port=args.port)
        return
    store = Store(settings.data_dir)
    if args.command == "demo-client":
        print("Added", add_demo_client(store)["name"])
        return
    agent, whatsapp, sent = Agent(store, make_reader(settings), settings.firm_name), WhatsApp(settings), 0
    for nudge in agent.reminders():
        client = nudge["client"]
        try:
            if nudge["free_text"]:
                whatsapp.text(client["phone"], nudge["text"])
            else:
                whatsapp.reminder(client["phone"], client["lang"], client["name"], nudge["number"])
        except Exception:
            log.exception("reminder to client %s failed", client["id"])
            continue
        agent.reminded(client, nudge["text"])
        sent += 1
    print(f"Sent {sent} reminders")


if __name__ == "__main__":
    main()
