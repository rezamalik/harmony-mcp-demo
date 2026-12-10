"""The IBAN form (MCP elicitation): the customer types the IBAN, the assistant never sees it.

An MCP client with an elicitation callback plays Claude Desktop showing the form. Every
tool result is checked for the full IBAN, which must never appear.
"""

import json

import anyio
import httpx
import pytest
from mcp import Client, types

from harmony_mcp.bank_account import NOT_SUPPORTED, BankAccountForm
from harmony_mcp.server import Services, build_server
from tests.flow import CONSENTS, CUSTOMER, IPHONE, call, call_error
from tests.helpers import GOOD_IMEI, TEST_IBAN, TODAY

pytestmark = pytest.mark.anyio

SPACED_IBAN = "nl91 abna 0417 1643 00"  # as a person might type it
MASKED = "NL91**********4300"
WITHOUT_IBAN = {k: v for k, v in CUSTOMER.items() if k != "iban"}


class FakeForm:
    """Answers each elicitation like a person filling in the form, and records the requests."""

    def __init__(self, *answers: types.ElicitResult) -> None:
        self.answers = list(answers)
        self.requests: list[types.ElicitRequestParams] = []

    async def __call__(self, context, params: types.ElicitRequestParams) -> types.ElicitResult:
        self.requests.append(params)
        return self.answers.pop(0)


def filled(iban: str = SPACED_IBAN) -> types.ElicitResult:
    return types.ElicitResult(action="accept", content={"iban": iban})


def assert_no_full_iban(result) -> None:
    text = json.dumps(result if isinstance(result, dict) else str(result))
    assert TEST_IBAN not in text and "0417164300" not in text and "0417 1643" not in text


@pytest.fixture
def services(client):
    return Services(make_client=lambda: client, today=lambda: TODAY)


@pytest.fixture(params=["legacy", "2026-07-28"])
def connect(request):
    """Both ways an app can talk to the server. 'legacy' is the initialize handshake Claude
    Desktop uses today: the form is a server-to-client request in the middle of the call.
    '2026-07-28' is the newer protocol: the call returns InputRequiredResult and is retried."""

    def open_session(services, form=None) -> Client:
        return Client(build_server(services), elicitation_callback=form, mode=request.param)

    return open_session


async def preview_without_iban(mcp) -> dict:
    return await call(
        mcp,
        "preview_policy",
        template_code="SJ-PHONE-B3-DT",
        imei_or_serial=GOOD_IMEI,
        **IPHONE,
        **WITHOUT_IBAN,
        **CONSENTS,
    )


async def test_check_asks_for_the_iban_in_a_form_and_returns_it_masked(services, connect):
    form = FakeForm(filled())
    async with connect(services, form) as mcp:
        result = await call(
            mcp, "check_customer_details", email=CUSTOMER["email"], phone=CUSTOMER["phone"]
        )
    assert result["iban"] == MASKED
    assert result["iban_valid"] is True and result["all_valid"] is True
    assert_no_full_iban(result)
    assert services.iban_from_form == TEST_IBAN  # normalised: no spaces, upper case
    # The form asks for exactly one string field and says what the assistant gets to see.
    (request,) = form.requests
    assert list(request.requested_schema["properties"]) == ["iban"]
    assert "last 4 characters" in request.message


async def test_preview_reuses_the_iban_from_the_form_and_masks_it(services, connect, ledger):
    form = FakeForm(filled())
    async with connect(services, form) as mcp:
        await call(mcp, "check_customer_details", email=CUSTOMER["email"], phone=CUSTOMER["phone"])
        preview = await preview_without_iban(mcp)
        assert len(form.requests) == 1  # asked once, not twice
        assert preview["ready"] is True
        assert f"IBAN: {MASKED}" in preview["summary"]
        assert_no_full_iban(preview)
        # The stored policy carries the real IBAN; only the assistant's view is masked.
        stored = services.previews[preview["preview_id"]].request
        assert stored.customer.ibanCode == TEST_IBAN
        created = await call(
            mcp, "create_policy", preview_id=preview["preview_id"], customer_confirmed=True
        )
    assert created["contract_no"].startswith("TEST-")
    assert services.iban_from_form is None  # the next customer enters their own


async def test_preview_shows_the_form_when_no_iban_was_entered_yet(services, connect):
    form = FakeForm(filled())
    async with connect(services, form) as mcp:
        preview = await preview_without_iban(mcp)
    assert len(form.requests) == 1
    assert preview["ready"] is True
    assert_no_full_iban(preview)


async def test_customer_declines_the_form(services, connect):
    form = FakeForm(types.ElicitResult(action="decline"))
    async with connect(services, form) as mcp:
        message = await call_error(
            mcp, "check_customer_details", email=CUSTOMER["email"], phone=CUSTOMER["phone"]
        )
    assert "did not enter an IBAN" in message and "decline" in message
    assert services.iban_from_form is None


async def test_an_invalid_iban_is_not_kept_and_the_form_is_shown_again(services, connect):
    form = FakeForm(filled("NL00ABNA0417164300"), filled())  # bad checksum, then a good one
    async with connect(services, form) as mcp:
        first = await call(
            mcp, "check_customer_details", email=CUSTOMER["email"], phone=CUSTOMER["phone"]
        )
        assert first["iban_valid"] is False and "form again" in first["next_step"]
        assert services.iban_from_form is None
        assert_no_full_iban(first)
        preview = await preview_without_iban(mcp)  # no IBAN kept, so it asks again
    assert len(form.requests) == 2
    assert preview["ready"] is True


async def test_app_without_forms_gets_a_link_and_the_page_entry_is_used(services, connect):
    """Claude Desktop's case: no form support, so the tool returns a one-time link to a local
    page. The customer enters the IBAN there; the next call picks it up, masked."""
    async with connect(services) as mcp:  # no callback: the client does not declare elicitation
        first = await call(
            mcp, "check_customer_details", email=CUSTOMER["email"], phone=CUSTOMER["phone"]
        )
        assert first["iban_needed"] is True and first["nothing_sent"] is True
        assert first["link"].startswith("http://127.0.0.1:")
        assert "Do not ask for the IBAN in the chat" in first["next_step"]

        # Asking again before the customer is done gives the same link, not a new one.
        again = await call(
            mcp, "check_customer_details", email=CUSTOMER["email"], phone=CUSTOMER["phone"]
        )
        assert again["link"] == first["link"]

        # The customer fills in the page in their browser.
        saved = await anyio.to_thread.run_sync(
            lambda: httpx.post(first["link"], data={"iban": SPACED_IBAN})
        )
        assert saved.status_code == 200 and MASKED in saved.text
        assert TEST_IBAN not in saved.text

        checked = await call(
            mcp, "check_customer_details", email=CUSTOMER["email"], phone=CUSTOMER["phone"]
        )
        assert checked["iban"] == MASKED and checked["all_valid"] is True
        assert_no_full_iban(checked)

        preview = await preview_without_iban(mcp)  # reuses it: no second link
        assert preview["ready"] is True and f"IBAN: {MASKED}" in preview["summary"]
        assert_no_full_iban(preview)

        # The link worked once.
        reopened = await anyio.to_thread.run_sync(lambda: httpx.get(first["link"]))
        assert reopened.status_code == 404


async def test_preview_without_forms_also_returns_the_link(services, connect):
    async with connect(services) as mcp:
        preview = await preview_without_iban(mcp)
    assert preview["iban_needed"] is True and "preview_id" not in preview
    assert services.previews == {}


async def test_no_form_and_no_local_page_gives_a_clear_message(services, connect, monkeypatch):
    def no_port():
        raise OSError("no free port")

    monkeypatch.setattr(services.iban_links, "link", no_port)
    async with connect(services) as mcp:
        message = await call_error(
            mcp, "check_customer_details", email=CUSTOMER["email"], phone=CUSTOMER["phone"]
        )
    assert NOT_SUPPORTED in message
    assert "Do not ask for the IBAN in the chat" in message


async def test_an_iban_given_by_the_assistant_still_works_but_is_shown_masked(services, connect):
    async with connect(services) as mcp:  # e.g. the MCP Inspector or the smoke test
        result = await call(
            mcp, "check_customer_details", **{k: CUSTOMER[k] for k in ("iban", "email", "phone")}
        )
        preview = await call(
            mcp,
            "preview_policy",
            template_code="SJ-PHONE-B3-DT",
            imei_or_serial=GOOD_IMEI,
            **IPHONE,
            **CUSTOMER,
            **CONSENTS,
        )
    assert result["iban"] == MASKED and result["all_valid"] is True
    assert f"IBAN: {MASKED}" in preview["summary"]
    assert services.iban_from_form is None  # only form entries are kept


def test_the_form_is_a_single_spec_valid_string_field():
    from mcp.server.elicitation import render_elicitation_schema

    schema = render_elicitation_schema(BankAccountForm)
    assert schema["required"] == ["iban"]
    assert schema["properties"]["iban"]["type"] == "string"
