"""Shared test fixtures."""

import httpx
import pytest

from harmony_mcp.client import JubileeClient
from harmony_mcp.ledger import Ledger
from standin.app import Settings, create_app
from tests.helpers import DEMO_LOGIN, TODAY, FakeClock


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"  # run async tests on asyncio only


@pytest.fixture
def clock() -> FakeClock:
    return FakeClock()


@pytest.fixture
def ledger() -> Ledger:
    return Ledger(":memory:")


@pytest.fixture
async def client(clock, ledger):
    """The real client talking to the stand-in in-process (ASGI transport, no network)."""
    app = create_app(Settings(token_ttl_seconds=600), clock=clock, today=lambda: TODAY)
    transport = httpx.ASGITransport(app=app)
    async with JubileeClient(
        "http://standin", DEMO_LOGIN, ledger, transport=transport, today=lambda: TODAY
    ) as c:
        yield c
