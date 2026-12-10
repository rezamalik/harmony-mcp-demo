"""The MCP server: tools that let an AI assistant find cover and create TEST policies.

Flow the tools are designed for:
    list_device_categories -> find_device -> get_cover_options
    -> check_device_id / check_customer_details / lookup_dutch_address
    -> preview_policy (sends nothing) -> create_policy (needs the customer's yes)
    -> cancel_policy (needs a yes too)

Safety, on top of the client's own rules:
  * preview_policy runs every local check and stores the exact payload under a preview_id.
    create_policy can only send a stored preview, so the AI cannot change a policy
    between showing it and creating it.
  * create_policy and cancel_policy refuse to act unless `confirmed` is true.
  * Each preview has its own externalReference, so it can be submitted only once.
  * The IBAN can be left out: the server then asks the customer in a form (MCP elicitation)
    or, if the app has no forms, through a one-time link to a local page. The assistant only
    ever sees it masked. See bank_account.py and iban_page.py.

Runs over stdio for Claude Desktop. stdout carries the MCP protocol, so logs go to stderr.
"""

import logging
import sys
import uuid
from collections.abc import Callable, Iterator
from contextlib import asynccontextmanager, contextmanager
from dataclasses import dataclass, field
from datetime import date
from typing import Annotated, Any

import httpx
from mcp.server.mcpserver import ElicitationResult, MCPServer, Resolve
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import ToolAnnotations
from pydantic import Field, ValidationError

from harmony_mcp import normalize, rules
from harmony_mcp.bank_account import (
    BankAccountForm,
    LinkSent,
    ask_unless_given,
    ask_unless_known,
    entered_iban,
    link_result,
)
from harmony_mcp.client import (
    CancelOutcomeUnknown,
    JubileeClient,
    JubileeError,
    OutcomeUnknown,
    RuleViolation,
    UnresolvedAttempt,
    new_reference,
)
from harmony_mcp.config import ConfigError, load_credentials, load_settings
from harmony_mcp.iban_page import IbanLinks
from harmony_mcp.ledger import DuplicateSubmission, Ledger
from harmony_mcp.masking import MaskingFilter, mask_iban
from harmony_mcp.models import ContractRequest, Customer, Device, Insurance, Template, price_text

log = logging.getLogger("harmony_mcp.server")

INSTRUCTIONS = """\
Tools for Harmony device insurance (TEST environment or a local stand-in, never production).
Typical flow: find the device category and manufacturer, get cover options for the price,
check the device IMEI/serial and the customer's IBAN, email and phone, then preview_policy.
Do not ask the customer to type their IBAN in the chat. Leave the iban parameter out: the
server then asks the customer for it in a form, or returns a link to a page where they enter
it. Show that link, wait until they say they are done, then call the tool again. You only
ever see the last 4 characters of the IBAN.
Show the preview to the customer. Only after the customer explicitly says yes, call
create_policy with customer_confirmed=true. Never invent customer details or consents.
If create_policy reports an unknown outcome, do NOT try again: tell the user to check first.
"""

# What the assistant should know about the data, per target. Facts only: production is refused
# in code, so every customer detail this server ever handles is test data.
DATA_NOTES = {
    "standin": (
        "Target: the STAND-IN, a fake copy of the Jubilee API with made-up data. It never "
        "contacts a bank, never charges anyone and creates no real policy. All customer details "
        "here are fictitious test data, such as the published example IBAN NL91ABNA0417164300."
    ),
    "test": (
        "Target: Harmony's TEST environment. Policies there are test policies: no real cover and "
        "no real direct debit. Use fictitious test data only, never a real customer's details."
    ),
}


def instructions_for(target: str) -> str:
    """The server instructions, with the note for the target ('standin' or 'test')."""
    return INSTRUCTIONS + DATA_NOTES[target] + "\n"


READ_ONLY = ToolAnnotations(readOnlyHint=True, openWorldHint=True)
CREATES = ToolAnnotations(readOnlyHint=False, destructiveHint=False, idempotentHint=False)
CANCELS = ToolAnnotations(readOnlyHint=False, destructiveHint=True, idempotentHint=False)


# --------------------------------------------------------------------------------------------
# Shared state of one server process
# --------------------------------------------------------------------------------------------


@dataclass
class Preview:
    request: ContractRequest  # the exact payload create_policy will send
    template: Template


@dataclass
class Services:
    """Holds the API client and the previews. The client is created on first use, so a
    missing Keychain item becomes a readable tool error instead of a crashed server."""

    make_client: Callable[[], JubileeClient]
    today: Callable[[], date] = date.today
    previews: dict[str, Preview] = field(default_factory=dict)
    # The IBAN the customer entered in the form, kept so preview_policy need not ask again.
    # Never returned to the assistant unmasked; cleared once a policy is created.
    iban_from_form: str | None = None
    # One-time links to a local page, for apps that cannot show the IBAN form.
    iban_links: IbanLinks = field(default_factory=IbanLinks)
    _client: JubileeClient | None = None

    def client(self) -> JubileeClient:
        if self._client is None:
            self._client = self.make_client()
        return self._client

    async def close(self) -> None:
        self.iban_links.close()
        if self._client is not None:
            await self._client.aclose()


def client_from_environment() -> JubileeClient:
    """The real wiring: settings, Keychain credentials and the ledger file."""
    settings = load_settings()
    credentials = load_credentials(settings)
    return JubileeClient.from_settings(settings, credentials, Ledger(settings.ledger_path))


@contextmanager
def api_errors() -> Iterator[None]:
    """Turn every expected failure into a ToolError with a message the AI can act on."""
    try:
        yield
    except ToolError:
        raise
    except ConfigError as exc:
        raise ToolError(f"Configuration problem: {exc}") from exc
    except RuleViolation as exc:
        raise ToolError(str(exc)) from exc
    except (OutcomeUnknown, CancelOutcomeUnknown) as exc:
        raise ToolError(f"OUTCOME UNKNOWN. {exc}") from exc
    except UnresolvedAttempt as exc:
        raise ToolError(str(exc)) from exc
    except DuplicateSubmission as exc:
        raise ToolError(f"{exc}. It will not be sent again.") from exc
    except JubileeError as exc:
        raise ToolError(f"The insurance API refused the request: {exc}") from exc
    except httpx.TransportError as exc:
        raise ToolError(
            f"Could not reach the insurance API ({type(exc).__name__}). If you use the "
            "stand-in, start it with: uv run uvicorn standin.app:app --port 8000"
        ) from exc
    except normalize.UnexpectedResponse as exc:
        raise ToolError(f"The insurance API answered in an unexpected way: {exc}") from exc


# --------------------------------------------------------------------------------------------
# Helpers for the tools
# --------------------------------------------------------------------------------------------


def money(amount: float | None) -> str:
    return "none" if amount is None else f"EUR {amount:,.2f}"


def plan_summary(t: Template) -> str:
    period = "month" if t.invoicePeriodLength == 1 else f"{t.invoicePeriodLength} months"
    covered = [name for name, on in t.insuredComponents.items() if on is True]
    not_covered = [name for name, on in t.insuredComponents.items() if on is False]
    theft_excess = money(t.excessFeeTheft) if "theft" in covered else "n/a (theft not covered)"
    text = (
        f"{t.title or t.name} ({t.code}): {money(t.invoicePeriodAmount)} per {period}. "
        f"Excess: {money(t.excessFeeDamage)} for damage, {theft_excess} for theft. "
        f"Covers: {', '.join(covered) or 'see terms'}."
    )
    if not_covered:
        text += f" Not covered: {', '.join(not_covered)}."
    return text


async def resolve_manufacturer(
    client: JubileeClient, category: str, manufacturer: str
) -> dict[str, Any]:
    """Accept a manufacturer code ('APPLE') or name ('Apple'); return the API's record."""
    known = await client.manufacturers(category)
    wanted = manufacturer.strip().lower()
    for m in known:
        if wanted in (str(m.get("code", "")).lower(), str(m.get("name", "")).lower()):
            return m
    names = ", ".join(str(m.get("name", m.get("code"))) for m in known) or "none"
    raise ToolError(f"No manufacturer {manufacturer!r} in category {category}. Known: {names}.")


# --------------------------------------------------------------------------------------------
# The server and its tools
# --------------------------------------------------------------------------------------------


def build_server(services: Services, target: str = "standin") -> MCPServer:
    @asynccontextmanager
    async def lifespan(_server: MCPServer):
        yield
        await services.close()

    mcp = MCPServer(
        name="harmony-jubilee",
        title="Harmony device insurance (TEST only)",
        instructions=instructions_for(target),
        lifespan=lifespan,
    )

    # 1 ----------------------------------------------------------------------------------------
    @mcp.tool(annotations=READ_ONLY)
    async def list_device_categories() -> dict[str, Any]:
        """List the device categories that can be insured, such as PHONE, TABLET or NOTEBOOK.
        Start here: use the category code in the other tools."""
        with api_errors():
            categories = await services.client().item_categories()
        return {"categories": categories}

    # 2 ----------------------------------------------------------------------------------------
    @mcp.tool(annotations=READ_ONLY)
    async def find_device(
        category: Annotated[str, Field(description="Category code, e.g. PHONE")],
        manufacturer: Annotated[
            str | None, Field(description="Manufacturer name or code, e.g. Apple")
        ] = None,
        search: Annotated[str | None, Field(description="Part of the model name")] = None,
    ) -> dict[str, Any]:
        """Find manufacturers and devices in a category. Give a manufacturer and/or part of
        the model name to narrow the list. Returns the device's itemNo and list price."""
        with api_errors():
            client = services.client()
            makers = await client.manufacturers(category)
            code = None
            if manufacturer:
                code = (await resolve_manufacturer(client, category, manufacturer))["code"]
            devices = await client.items(category, code, search)
        return {"manufacturers": makers, "devices": devices}

    # 3 ----------------------------------------------------------------------------------------
    @mcp.tool(annotations=READ_ONLY)
    async def get_cover_options(
        category: Annotated[str, Field(description="Category code, e.g. PHONE")],
        manufacturer: Annotated[str, Field(description="Manufacturer name or code")],
        model: Annotated[str, Field(description="Model name, e.g. iPhone 17 Pro")],
        retail_price_eur: Annotated[float, Field(ge=1, description="Price paid, in euros")],
    ) -> dict[str, Any]:
        """Get the insurance plans for a device and its purchase price: monthly premium,
        billing period, excess for damage and theft, and what is covered. Each plan has a
        short plain-language summary to show the customer, and a code for preview_policy."""
        with api_errors():
            client = services.client()
            maker = await resolve_manufacturer(client, category, manufacturer)
            plans = await client.templates(
                retail_price_eur, category=category, manufacturer_code=maker["code"], model=model
            )
        if not plans:
            return {"plans": [], "summary": "No cover is available for this device and price."}
        return {
            "plans": [
                {"summary": plan_summary(p), **p.model_dump(exclude={"termsOfConditions"})}
                for p in plans
            ],
            "note": "Premiums come from the API. On the stand-in they are fake numbers.",
        }

    # 4 ----------------------------------------------------------------------------------------
    @mcp.tool(annotations=READ_ONLY)
    async def check_device_id(
        category: Annotated[str, Field(description="Category code, e.g. PHONE")],
        manufacturer: Annotated[str, Field(description="Manufacturer name, e.g. Apple")],
        imei_or_serial: Annotated[
            str, Field(description="IMEI (phones, 15 digits) or serial number (other devices)")
        ],
    ) -> dict[str, Any]:
        """Check a device identifier. Phones need a valid IMEI; other devices a serial
        number of at least 10 characters. The tool picks the right check by category."""
        value = imei_or_serial.strip().replace(" ", "")
        with api_errors():
            client = services.client()
            if category == rules.PHONE_CATEGORY:
                valid = await client.validate_imei(value)
                return {"kind": "IMEI", "valid": valid}
            valid = await client.validate_serial_no(manufacturer, value)
            return {"kind": "serial number", "valid": valid}

    # 5 ----------------------------------------------------------------------------------------
    @mcp.tool(annotations=READ_ONLY)
    async def check_customer_details(
        email: Annotated[str, Field(description="Email address")],
        phone: Annotated[str, Field(description="Phone number, e.g. +31612345678")],
        bank: Annotated[
            ElicitationResult[BankAccountForm], Resolve(ask_unless_given(services.iban_links))
        ],
        iban: Annotated[
            str | None,
            Field(description="Leave out: the server asks the customer for the IBAN in a form"),
        ] = None,
    ) -> dict[str, Any]:
        """Check the customer's IBAN, email address and phone number with the API.
        Leave iban out: the customer enters it in a form shown by the app, or the result
        has a link to a page where they enter it (show the link, then call again once they
        are done). You get back only the masked IBAN. preview_policy then reuses it."""
        known = entered_iban(bank)
        if isinstance(known, LinkSent):
            return link_result(known)
        iban, from_form = known.value, known.from_form
        with api_errors():
            client = services.client()
            checks = {
                "iban_valid": await client.validate_iban(iban),
                "email_valid": await client.validate_email(email.strip()),
                "phone_valid": await client.validate_phone(phone.strip()),
            }
        result: dict[str, Any] = {"iban": mask_iban(iban), **checks}
        result["all_valid"] = all(checks.values())
        if from_form:
            # Keep only a valid IBAN; an invalid one is asked for again next time.
            services.iban_from_form = iban if checks["iban_valid"] else None
            if not checks["iban_valid"]:
                result["next_step"] = "Call again without iban to show the customer the form again."
        return result

    # 6 ----------------------------------------------------------------------------------------
    @mcp.tool(annotations=READ_ONLY)
    async def lookup_dutch_address(
        zip_code: Annotated[str, Field(description="Dutch postcode, e.g. 1234AB")],
        house_no: Annotated[str, Field(description="House number, e.g. 1")],
    ) -> dict[str, Any]:
        """Find the street and city for a Dutch postcode and house number."""
        with api_errors():
            found = await services.client().address(zip_code, house_no)
        return {"addresses": found, "found": bool(found)}

    # 7 ----------------------------------------------------------------------------------------
    @mcp.tool(annotations=READ_ONLY)
    async def preview_policy(
        template_code: Annotated[str, Field(description="Plan code from get_cover_options")],
        category: Annotated[str, Field(description="Category code, e.g. PHONE")],
        manufacturer: Annotated[str, Field(description="Manufacturer name or code")],
        model: Annotated[str, Field(description="Model name")],
        retail_price_eur: Annotated[float, Field(ge=1, description="Price paid, in euros")],
        imei_or_serial: Annotated[str, Field(description="IMEI for phones, else serial")],
        last_name: str,
        date_of_birth: Annotated[date, Field(description="YYYY-MM-DD; must be 18 or older")],
        street: str,
        house_no: str,
        zip_code: str,
        city: str,
        email: str,
        phone: str,
        bank: Annotated[
            ElicitationResult[BankAccountForm],
            Resolve(ask_unless_known(lambda: services.iban_from_form, services.iban_links)),
        ],
        accepts_direct_debit: Annotated[
            bool, Field(description="The customer agreed to automatic payment collection")
        ] = False,
        accepts_policy_terms: Annotated[
            bool, Field(description="The customer agreed to the policy terms")
        ] = False,
        accepts_privacy_policy: Annotated[
            bool, Field(description="The customer agreed to the privacy policy")
        ] = False,
        initials: Annotated[str | None, Field(description="Required in NL, e.g. T.")] = None,
        first_name: str | None = None,
        middle_name: Annotated[str | None, Field(description="Dutch infix, e.g. van")] = None,
        gender: Annotated[str, Field(description="Unknown, Male or Female")] = "Unknown",
        house_no_addition: str | None = None,
        country_code: Annotated[str, Field(description="NL or BE")] = "NL",
        condition: Annotated[
            str, Field(description="Device condition code, e.g. NIEUW (new), GEBRUIKT (used)")
        ] = "NIEUW",
        purchase_date: Annotated[date | None, Field(description="Default: today")] = None,
        start_date: Annotated[
            date | None, Field(description="Delivery date, max 14 days back. Default: today")
        ] = None,
        iban: Annotated[
            str | None,
            Field(description="Leave out: the server uses the IBAN from the customer's form"),
        ] = None,
    ) -> dict[str, Any]:
        """Build the full policy and check it, WITHOUT sending anything. Returns a readable
        summary to show the customer and a preview_id. Ask the customer for every detail
        and each of the three consents; never assume them. Leave iban out: the server uses
        the IBAN the customer entered (or asks for it now, with a form or a link). If there
        are problems, fix them and preview again."""
        today = services.today()
        known = entered_iban(bank)
        if isinstance(known, LinkSent):
            return link_result(known)
        iban, from_form = known.value, known.from_form
        if from_form:
            services.iban_from_form = iban
        with api_errors():
            client = services.client()
            maker = await resolve_manufacturer(client, category, manufacturer)

            # The plan must be one the API offers for this device and price.
            plans = await client.templates(
                retail_price_eur, category=category, manufacturer_code=maker["code"], model=model
            )
            template = next((p for p in plans if p.code == template_code), None)
            if template is None:
                offered = ", ".join(p.code for p in plans) or "none"
                raise ToolError(
                    f"Plan {template_code} is not offered for this device and price. "
                    f"Offered: {offered}. Use get_cover_options."
                )

            # The condition must be one of the API's codes, used verbatim.
            conditions = [c.get("code") for c in await client.object_conditions()]
            if condition not in conditions:
                raise ToolError(f"Unknown condition {condition!r}. Use one of: {conditions}.")

            # itemNo: take it from the catalogue; the spec's documented form is the fallback.
            devices = await client.items(category, maker["code"], model)
            item_no = devices[0]["itemNo"] if devices else f"{category}-{maker['code']}"

        device_id = imei_or_serial.strip().replace(" ", "")
        is_phone = category == rules.PHONE_CATEGORY
        try:
            request = ContractRequest(
                customer=Customer(
                    gender=gender,
                    initials=initials,
                    firstname=first_name,
                    middleName=middle_name,
                    lastName=last_name,
                    dateOfBirth=date_of_birth,
                    addressLine1=street,
                    addressLine2=house_no,
                    addressLine3=house_no_addition,
                    zipCode=zip_code.replace(" ", "").upper(),
                    city=city,
                    countryCode=country_code.upper(),
                    phoneNumber=phone.strip(),
                    emailAddress=email.strip(),
                    ibanCode=iban.replace(" ", "").upper(),
                ),
                insurance=Insurance(
                    startDate=start_date or today,
                    templateCode=template.code,
                    acceptAutomaticPaymentCollection=accepts_direct_debit,
                    acceptPolicyTerms=accepts_policy_terms,
                    acceptPrivacyPolicy=accepts_privacy_policy,
                ),
                device=Device(
                    itemNo=item_no,
                    itemCategoryCode=category,
                    objectConditionCode=condition,
                    manufacturer=str(maker.get("name", manufacturer)),
                    model=model,
                    imeiNo=device_id if is_phone else None,
                    serialNo=None if is_phone else device_id,
                    retailPrice=price_text(retail_price_eur),
                    purchaseDate=purchase_date or today,
                ),
                externalReference=new_reference(),  # fixed now: one preview, one submission
            )
        except ValidationError as exc:
            raise ToolError(f"Some details have the wrong format: {exc}") from exc

        problems = rules.contract_problems(request, today)
        if problems:
            if from_form and not rules.iban_ok(request.customer.ibanCode):
                services.iban_from_form = None  # ask again rather than reuse a bad IBAN
                problems.append("Call preview_policy again without iban to show the form again.")
            return {"ready": False, "problems": problems, "nothing_sent": True}

        preview_id = f"pv-{uuid.uuid4().hex[:8]}"
        services.previews[preview_id] = Preview(request, template)
        cu, dev, ins = request.customer, request.device, request.insurance
        name = " ".join(filter(None, [cu.initials or cu.firstname, cu.middleName, cu.lastName]))
        house = f"{cu.addressLine2}{cu.addressLine3 or ''}"
        summary = "\n".join(
            [
                f"POLICY PREVIEW ({'Harmony TEST' if client.target == 'test' else 'STAND-IN'})",
                f"Plan: {plan_summary(template)}",
                f"Device: {dev.manufacturer} {dev.model}, {dev.objectConditionCode}, "
                f"EUR {dev.retailPrice}, {'IMEI' if is_phone else 'serial'} {device_id}",
                f"Bought: {dev.purchaseDate}. Cover starts: {ins.startDate}.",
                f"Customer: {name}, born {cu.dateOfBirth}",
                f"Address: {cu.addressLine1} {house}, {cu.zipCode} {cu.city}, {cu.countryCode}",
                f"Contact: {cu.emailAddress}, {cu.phoneNumber}. IBAN: {mask_iban(cu.ibanCode)}",
                "Consents: direct debit, policy terms and privacy policy all accepted.",
                "Nothing has been sent yet.",
            ]
        )
        return {
            "ready": True,
            "preview_id": preview_id,
            "summary": summary,
            "next_step": "Show this to the customer. Only if they say yes, call create_policy "
            "with this preview_id and customer_confirmed=true.",
        }

    # 8 ----------------------------------------------------------------------------------------
    @mcp.tool(annotations=CREATES)
    async def create_policy(
        preview_id: Annotated[str, Field(description="The preview_id from preview_policy")],
        customer_confirmed: Annotated[
            bool, Field(description="True ONLY if the customer explicitly said yes")
        ] = False,
    ) -> dict[str, Any]:
        """Create the insurance policy from a preview. Sends exactly the previewed policy,
        once. Requires customer_confirmed=true. Never call it again after an unknown
        outcome: the policy may already exist."""
        if not customer_confirmed:
            raise ToolError("Not sent: the customer has not confirmed. Show the preview first.")
        preview = services.previews.get(preview_id)
        if preview is None:
            raise ToolError(f"Unknown or already used preview {preview_id}. Preview again.")
        with api_errors():
            client = services.client()
            if client.target not in ("standin", "test"):  # belt and braces: never production
                raise ToolError("This demo only creates policies on the stand-in or test.")
            # Remove the preview first: even if this call fails, it cannot be sent twice.
            del services.previews[preview_id]
            result = await client.create_contract(preview.request)
        services.iban_from_form = None  # the next customer enters their own
        return {
            "contract_no": result.contractNo,
            "status": result.status,
            "reference": preview.request.externalReference,
            "environment": "Harmony TEST" if client.target == "test" else "STAND-IN",
        }

    # 9 ----------------------------------------------------------------------------------------
    @mcp.tool(annotations=CANCELS)
    async def cancel_policy(
        contract_no: Annotated[str, Field(description="Contract number, e.g. TEST-000101")],
        confirmed: Annotated[
            bool, Field(description="True ONLY if the user explicitly asked to cancel")
        ] = False,
    ) -> dict[str, Any]:
        """Cancel an insurance policy. Requires confirmed=true."""
        if not confirmed:
            raise ToolError("Not cancelled: please confirm the cancellation first.")
        with api_errors():
            body = await services.client().cancel_contract(contract_no)
        return {"contract_no": contract_no, "status": body["status"]}

    return mcp


def setup_logging() -> None:
    """Logs to stderr (stdout is the MCP channel), with personal data masked."""
    handler = logging.StreamHandler(sys.stderr)
    handler.addFilter(MaskingFilter())
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))
    logging.basicConfig(level=logging.INFO, handlers=[handler], force=True)


def main() -> None:
    setup_logging()
    settings = load_settings()  # fail fast on a bad or blocked HARMONY_TARGET (e.g. production)
    services = Services(make_client=client_from_environment)
    build_server(services, settings.target).run("stdio")


if __name__ == "__main__":
    main()
