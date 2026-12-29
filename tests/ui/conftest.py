"""Fixtures for the UI backend tests: a fake memory probe and an app on temporary folders.
Real-worker tests run Docling on CPU and take minutes."""
import pytest
from fastapi.testclient import TestClient

from tests.ui.helpers import FakeMemory
from ui.server import memory
from ui.server.app import create_app


@pytest.fixture
def fake_memory(monkeypatch):
    fake = FakeMemory()
    monkeypatch.setattr(memory, "available_gb", fake.available_gb)
    monkeypatch.setattr(memory, "disk_free_gb", lambda path: fake.disk)
    return fake


@pytest.fixture
def make_client(tmp_path, fake_memory):
    """make_client() -> a started TestClient on tmp folders; stopped (worker killed) at the end."""
    opened = []

    def make():
        client = TestClient(create_app(tmp_path / "ui_data", tmp_path / "output"), base_url="http://127.0.0.1")
        client.__enter__()
        opened.append(client)
        return client
    yield make
    for c in opened:
        c.__exit__(None, None, None)


@pytest.fixture
def client(make_client):
    return make_client()


