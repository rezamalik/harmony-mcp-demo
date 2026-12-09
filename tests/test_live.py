"""The end-to-end flow against a REAL running stand-in, over the network.

Skipped unless HARMONY_LIVE=1, so `uv run pytest` and CI never touch the network.
Run it through scripts/smoke.sh, which sets HARMONY_LIVE and HARMONY_STANDIN_URL.

The settings and credentials come from the environment exactly as in Claude Desktop:
a hosted stand-in needs HTTPS and reads its login from the Keychain, and production
stays blocked.
"""

import os
from datetime import date

import pytest
from mcp import Client

from harmony_mcp.client import JubileeClient
from harmony_mcp.config import ConfigError, load_credentials, load_settings
from harmony_mcp.ledger import Ledger
from harmony_mcp.server import Services, build_server
from tests.flow import full_flow

pytestmark = [
    pytest.mark.anyio,
    pytest.mark.skipif(os.environ.get("HARMONY_LIVE") != "1", reason="set HARMONY_LIVE=1"),
]


def test_production_is_still_blocked():
    with pytest.raises(ConfigError, match="blocked"):
        load_settings({**os.environ, "HARMONY_TARGET": "production"})


async def test_full_flow_against_a_running_standin():
    settings = load_settings()
    if settings.target != "standin":
        pytest.skip("the flow checks the stand-in's fake catalogue; HARMONY_TARGET must be standin")
    ledger = Ledger(":memory:")  # leaves the real ledger file alone
    client = JubileeClient.from_settings(settings, load_credentials(settings), ledger)
    services = Services(make_client=lambda: client, today=date.today)
    async with Client(build_server(services)) as session:
        created = await full_flow(session, ledger)
    print(f"\n{settings.base_url}: created and cancelled {created['contract_no']}")
