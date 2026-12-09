"""The demo flow, shared by the in-process end-to-end test and the live smoke test.

Made-up person, address, test IBAN and a Luhn-valid test IMEI. No real personal data.
"""

from harmony_mcp import ledger as L
from harmony_mcp.ledger import Ledger
from tests.helpers import GOOD_IMEI, TEST_IBAN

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


async def call(mcp, tool: str, **args) -> dict:
    result = await mcp.call_tool(tool, args)
    assert not result.is_error, result.content
    return result.structured_content


async def call_error(mcp, tool: str, **args) -> str:
    result = await mcp.call_tool(tool, args)
    assert result.is_error
    return result.content[0].text


async def full_flow(mcp, ledger: Ledger) -> dict:
    """Categories -> device -> cover -> checks -> preview -> create -> cancel.

    Returns the create_policy result. Expects a stand-in (its fake catalogue and address).
    """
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
    return created
