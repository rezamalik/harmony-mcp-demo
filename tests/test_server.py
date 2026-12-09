"""The MCP server, driven the way Claude Desktop drives it: through an MCP client.

The server runs in-process and talks to the stand-in in-process. No network, no secrets.
"""

import pytest
from mcp import Client

from harmony_mcp import ledger as L
from harmony_mcp.server import Services, build_server
from tests.helpers import GOOD_IMEI, TEST_IBAN, TODAY

pytestmark = pytest.mark.anyio

CUSTOMER = {
    "last_name": "Voorbeeld",
    "initials": "T.",
    "first_name": "Testa",
    "middle_name": "van",
    "date_of_birth": "1990-05-15",
    "street": "Voorbeeldstraat",
    "house_no": "1",
    "zip_code": "1234AB",
    "city": "Teststad",
    "email": "testa@example.com",
    "phone": "+31612345678",
    "iban": TEST_IBAN,
}
CONSENTS = {
    "accepts_direct_debit": True,
    "accepts_policy_terms": True,
    "accepts_privacy_policy": True,
}
IPHONE = {
    "category": "PHONE",
    "manufacturer": "Apple",
    "model": "iPhone 17 Pro",
    "retail_price_eur": 1299,
}


@pytest.fixture
async def mcp(client):
    """An MCP client connected to our server, which uses the stand-in-backed API client."""
    services = Services(make_client=lambda: client, today=lambda: TODAY)
    async with Client(build_server(services)) as session:
        yield session


async def call(mcp, tool: str, **args) -> dict:
    result = await mcp.call_tool(tool, args)
    assert not result.is_error, result.content
    return result.structured_content


async def call_error(mcp, tool: str, **args) -> str:
    result = await mcp.call_tool(tool, args)
    assert result.is_error
    return result.content[0].text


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
    # 1. Find the device
    categories = await call(mcp, "list_device_categories")
    assert "PHONE" in [c["code"] for c in categories["categories"]]
    found = await call(mcp, "find_device", category="PHONE", manufacturer="apple", search="17 Pro")
    assert found["devices"][0]["model"] == "iPhone 17 Pro"

    # 2. Cover options for EUR 1,299
    cover = await call(mcp, "get_cover_options", **IPHONE)
    plans = cover["plans"]
    assert [p["title"] for p in plans] == ["Schade", "Schade + Diefstal"]
    assert "per month" in plans[1]["summary"] and "theft" in plans[1]["summary"]
    theft_plan = plans[1]["code"]

    # 3. Checks
    device = await call(
        mcp, "check_device_id", category="PHONE", manufacturer="Apple", imei_or_serial=GOOD_IMEI
    )
    assert device == {"kind": "IMEI", "valid": True}
    details = await call(
        mcp,
        "check_customer_details",
        iban=CUSTOMER["iban"],
        email=CUSTOMER["email"],
        phone=CUSTOMER["phone"],
    )
    assert details["all_valid"] is True
    address = await call(mcp, "lookup_dutch_address", zip_code="1234 AB", house_no="1")
    assert address["addresses"][0]["street"] == "Voorbeeldstraat"

    # 4. Preview: nothing is sent
    preview = await call(
        mcp,
        "preview_policy",
        template_code=theft_plan,
        imei_or_serial=GOOD_IMEI,
        **IPHONE,
        **CUSTOMER,
        **CONSENTS,
    )
    assert preview["ready"] is True
    assert "Nothing has been sent" in preview["summary"]
    assert ledger.unresolved() == []

    # 5. Create, with the customer's yes
    created = await call(
        mcp, "create_policy", preview_id=preview["preview_id"], customer_confirmed=True
    )
    assert created["contract_no"].startswith("TEST-")
    assert created["environment"] == "STAND-IN"
    assert ledger.get(created["reference"])["state"] == L.CREATED

    # 6. Cancel
    cancelled = await call(mcp, "cancel_policy", contract_no=created["contract_no"], confirmed=True)
    assert cancelled["status"] == "cancelled"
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
