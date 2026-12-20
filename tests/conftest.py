import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).parent.parent
sys.path.insert(0, str(ROOT))

from app.__main__ import add_demo_client  # noqa: E402
from app.agent import Agent  # noqa: E402
from app.reader import LocalReader  # noqa: E402
from app.store import Store  # noqa: E402

SAMPLES = ROOT / "samples"
MIME = {".pdf": "application/pdf", ".jpg": "image/jpeg"}


class Chat:
    """A client with a phone, for tests."""

    def __init__(self, agent, phone):
        self.agent, self.phone = agent, phone

    @property
    def client(self):
        return self.agent.store.client(self.phone)

    def send(self, name):
        file = SAMPLES / name
        return self.agent.on_file(self.client, file.read_bytes(), MIME[file.suffix])

    def say(self, text):
        return self.agent.on_text(self.client, text)

    def invoice(self, number):
        return next(r for r in self.agent.store.invoices() if r["inv"].number == number)


@pytest.fixture
def store(tmp_path):
    return Store(str(tmp_path / "data"))


@pytest.fixture
def agent(store):
    return Agent(store, LocalReader(), "Crescent Accounting")


@pytest.fixture
def chat(agent):
    return Chat(agent, add_demo_client(agent.store)["phone"])
