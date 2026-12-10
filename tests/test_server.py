"""The MCP server, driven the way Claude Desktop drives it: through an MCP client.

The server runs in-process and talks to the stand-in in-process. No network, no secrets.
"""

import pytest
from mcp import Client

from harmony_mcp import ledger as L
from harmony_mcp.server import DATA_NOTES, Services, build_server, instructions_for
from tests.flow import CONSENTS, CUSTOMER, IPHONE, call, call_error, full_flow
from tests.helpers import GOOD_IMEI, TODAY

pytestmark = pytest.mark.anyio


@pytest.fixture
async def mcp(client):
    """An MCP client connected to our server, which uses the stand-in-backed API client."""
    services = Services(make_client=lambda: client, today=lambda: TODAY)
    async with Client(build_server(services)) as session:
        yield session


async def test_all_nine_tools_are_listed_with_descriptions(mcp):
    tools = (await mcp.list_tools()).tools
    assert {t.name for t in tools} == {
        "list_device_categories",
        "find_device",
        "get_cover_options",
        "check_device_id",
        "check_customer_details",
        "lookup_dutch_address",
        "preview_policy",
        "create_policy",
        "cancel_policy",
    }
    assert all(t.description for t in tools)
    by_name = {t.name: t for t in tools}
    assert by_name["preview_policy"].annotations.read_only_hint is True
    assert by_name["cancel_policy"].annotations.destructive_hint is True


async def test_end_to_end_find_cover_check_preview_create_cancel(mcp, ledger):
    created = await full_flow(mcp, ledger)
    assert ledger.get(created["reference"])["state"] == L.CANCELLED


async def preview_id(mcp, **changes) -> str:
    args = {
        "template_code": "SJ-PHONE-B3-DT",
        "imei_or_serial": GOOD_IMEI,
        **IPHONE,
        **CUSTOMER,
        **CONSENTS,
        **changes,
    }
    preview = await call(mcp, "preview_policy", **args)
    assert preview["ready"], preview
    return preview["preview_id"]


async def test_create_needs_the_customers_confirmation(mcp, ledger):
    pid = await preview_id(mcp)
    message = await call_error(mcp, "create_policy", preview_id=pid, customer_confirmed=False)
    assert "not confirmed" in message
    assert ledger.unresolved() == []
    # The preview is still usable once the customer says yes.
    assert (await call(mcp, "create_policy", preview_id=pid, customer_confirmed=True))[
        "contract_no"
    ]


async def test_a_preview_can_be_used_only_once(mcp):
    pid = await preview_id(mcp)
    await call(mcp, "create_policy", preview_id=pid, customer_confirmed=True)
    message = await call_error(mcp, "create_policy", preview_id=pid, customer_confirmed=True)
    assert "already used" in message


async def test_unknown_preview_is_refused(mcp):
    message = await call_error(mcp, "create_policy", preview_id="pv-nope", customer_confirmed=True)
    assert "Unknown" in message


async def test_preview_reports_rule_problems_and_stores_nothing(mcp):
    preview = await call(
        mcp,
        "preview_policy",
        template_code="SJ-PHONE-B3-DT",
        imei_or_serial="353456789012345",  # the spec's example IMEI: fails Luhn
        **IPHONE,
        **CUSTOMER,  # consents left out: they default to False
    )
    assert preview["ready"] is False
    assert "preview_id" not in preview
    text = " ".join(preview["problems"])
    assert "Luhn" in text and "acceptPolicyTerms" in text


async def test_preview_refuses_a_plan_not_offered_for_the_price(mcp):
    message = await call_error(
        mcp,
        "preview_policy",
        template_code="SJ-PHONE-B1-D",  # a band-1 plan for a EUR 1,299 phone
        imei_or_serial=GOOD_IMEI,
        **IPHONE,
        **CUSTOMER,
        **CONSENTS,
    )
    assert "not offered" in message and "SJ-PHONE-B3-DT" in message


async def test_preview_refuses_an_invented_condition_code(mcp):
    message = await call_error(
        mcp,
        "preview_policy",
        template_code="SJ-PHONE-B3-DT",
        imei_or_serial=GOOD_IMEI,
        condition="NEW",
        **IPHONE,
        **CUSTOMER,
        **CONSENTS,
    )
    assert "Unknown condition" in message


async def test_laptop_uses_a_serial_number(mcp):
    check = await call(
        mcp,
        "check_device_id",
        category="NOTEBOOK",
        manufacturer="Lenovo",
        imei_or_serial="PF4ABC1234",
    )
    assert check == {"kind": "serial number", "valid": True}
    pid = await preview_id(
        mcp,
        category="NOTEBOOK",
        manufacturer="Lenovo",
        model="ThinkPad X1 Carbon",
        retail_price_eur=1899,
        template_code="SJ-NOTEBOOK-B4-D",
        imei_or_serial="PF4ABC1234",
    )
    created = await call(mcp, "create_policy", preview_id=pid, customer_confirmed=True)
    assert created["contract_no"].startswith("TEST-")


async def test_cancel_needs_confirmation(mcp):
    message = await call_error(mcp, "cancel_policy", contract_no="TEST-000101", confirmed=False)
    assert "Not cancelled" in message


async def test_unknown_manufacturer_lists_the_known_ones(mcp):
    message = await call_error(mcp, "get_cover_options", **{**IPHONE, "manufacturer": "Nokia"})
    assert "Apple" in message and "Samsung" in message


async def test_api_errors_come_back_as_readable_tool_errors(mcp):
    message = await call_error(mcp, "cancel_policy", contract_no="TEST-999999", confirmed=True)
    assert "not found" in message


async def test_unreachable_api_explains_how_to_start_the_standin(ledger):
    import httpx

    from harmony_mcp.client import JubileeClient
    from tests.helpers import DEMO_LOGIN

    def refuse(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("connection refused")

    def offline_client() -> JubileeClient:
        transport = httpx.MockTransport(refuse)
        return JubileeClient(
            "http://standin", DEMO_LOGIN, ledger, transport=transport, retry_delay=0
        )

    async with Client(build_server(Services(make_client=offline_client))) as session:
        message = await call_error(session, "list_device_categories")
    assert "uv run uvicorn standin.app:app" in message


def test_instructions_say_the_stand_in_uses_fake_data_only():
    text = build_server(Services(make_client=lambda: None)).instructions
    assert "STAND-IN" in text and "made-up data" in text
    assert "never contacts a bank" in text
    assert "NL91ABNA0417164300" in text


def test_instructions_for_harmonys_test_environment():
    text = build_server(Services(make_client=lambda: None), "test").instructions
    assert "Harmony's TEST environment" in text
    assert "never a real customer's details" in text
    assert "never contacts a bank" not in text  # only claimed for the stand-in


def test_there_are_no_instructions_for_production():
    assert set(DATA_NOTES) == {"standin", "test"}
    with pytest.raises(KeyError):
        instructions_for("production")


async def test_create_policy_refuses_while_an_earlier_outcome_is_unknown(mcp, ledger):
    """After a lost answer, a fresh preview must not create a second policy."""
    ledger.start("mcp-lost", "standin", "SJ-PHONE-B3-DT")
    ledger.mark_outcome_unknown("mcp-lost", "ReadTimeout")
    pid = await preview_id(mcp)
    message = await call_error(mcp, "create_policy", preview_id=pid, customer_confirmed=True)
    assert "Not sent" in message and "mcp-lost" in message
    assert "refused the request" not in message  # not blamed on the API
    assert len(ledger.unresolved()) == 1  # nothing new was attempted
