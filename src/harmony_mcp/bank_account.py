"""Ask the customer for their IBAN directly, so the AI assistant never handles it.

Two ways, chosen per app:

1. A form (MCP form elicitation), for apps that support it, such as the MCP Inspector. The
   server asks the app to show a small form; what the customer types goes from the app to
   this server.
2. A one-time link to a page on this computer (iban_page.py), for apps without form support,
   such as Claude Desktop (December 2026). The tool returns the link; the customer types the
   IBAN in the browser; the next tool call picks it up.

Either way, every tool result the assistant sees shows only the masked IBAN
(NL91**********4300), and the assistant is never asked to collect the IBAN in the chat.

The form uses the SDK's resolvers (`Resolve` + `Elicit`), which follow the negotiated
protocol: up to 2025-11-25 the server sends an `elicitation/create` request in the middle of
the tool call; from 2026-07-28 the tool call returns `InputRequiredResult` and the client
retries with the answer (carried in an encrypted `requestState`, so the client cannot read it).
"""

import logging
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from mcp.server.mcpserver import AcceptedElicitation, Context, Elicit
from mcp.server.mcpserver.exceptions import ToolError
from pydantic import BaseModel, Field

from harmony_mcp.iban_page import IbanLinks

log = logging.getLogger("harmony_mcp.bank_account")

FORM_MESSAGE = (
    "Harmony device insurance (TEST): the bank account (IBAN) for the monthly direct debit. "
    "It goes to the insurance tool; the assistant is shown only the last 4 characters."
)

NOT_SUPPORTED = (
    "This app cannot ask the customer for the IBAN directly: it does not support MCP form "
    "elicitation, and the local IBAN page could not be started. Nothing was checked or sent. "
    "Do not ask for the IBAN in the chat. Use an MCP client that supports elicitation (for "
    "example the MCP Inspector)."
)


class BankAccountForm(BaseModel):
    """The form the client shows. One field, a plain string (the spec allows primitives only)."""

    iban: str = Field(
        title="IBAN",
        description="Bank account for the direct debit, e.g. NL91 ABNA 0417 1643 00",
        min_length=15,
        max_length=42,  # 34 characters plus spaces
    )


@dataclass(frozen=True)
class KnownIban:
    """An IBAN the server has: given in the tool call, or entered by the customer."""

    value: str
    from_form: bool  # entered by the customer (form or page), not passed by the assistant


@dataclass(frozen=True)
class LinkSent:
    """No IBAN yet: the customer has to open this link and enter it there."""

    url: str


Outcome = KnownIban | LinkSent | Elicit[BankAccountForm]


def supports_form_elicitation(ctx: Context) -> bool:
    """True if the client declared form elicitation. An empty `elicitation: {}` counts as
    form support (the spec's rule for older clients)."""
    capabilities = ctx.client_capabilities
    elicitation = capabilities.elicitation if capabilities else None
    log.info("Client elicitation capability: %s", elicitation)  # no personal data
    if elicitation is None:
        return False
    return elicitation.form is not None or elicitation.url is None


def _ask(ctx: Context, links: IbanLinks) -> Outcome:
    if supports_form_elicitation(ctx):
        return Elicit(FORM_MESSAGE, BankAccountForm)
    entered = links.take_entered()
    if entered is not None:
        return KnownIban(entered, from_form=True)
    try:
        return LinkSent(links.link())
    except OSError as exc:  # could not open a local port
        log.warning("IBAN page could not start: %s", type(exc).__name__)
        raise ToolError(NOT_SUPPORTED) from exc


def ask_unless_given(links: IbanLinks) -> Callable[[Context, str | None], Outcome]:
    """Resolver for check_customer_details: use the `iban` argument if the assistant passed
    one (MCP Inspector, smoke test), otherwise ask the customer (form or link)."""

    def resolve(ctx: Context, iban: str | None) -> Outcome:
        return KnownIban(iban, from_form=False) if iban is not None else _ask(ctx, links)

    return resolve


def ask_unless_known(
    remembered: Callable[[], str | None], links: IbanLinks
) -> Callable[[Context, str | None], Outcome]:
    """Resolver for preview_policy: like ask_unless_given, but first reuses the IBAN the
    customer already entered (from check_customer_details)."""

    def resolve(ctx: Context, iban: str | None) -> Outcome:
        if iban is not None:
            return KnownIban(iban, from_form=False)
        if (earlier := remembered()) is not None:
            return KnownIban(earlier, from_form=True)
        return _ask(ctx, links)

    return resolve


def entered_iban(outcome: Any) -> KnownIban | LinkSent:
    """Turn the resolver's outcome into a normalised IBAN (no spaces, upper case), or the
    link the customer still has to open.

    Raises ToolError if the customer declined or cancelled the form.
    """
    if not isinstance(outcome, AcceptedElicitation):
        raise ToolError(
            f"The customer did not enter an IBAN (they chose {outcome.action}). "
            "Nothing was checked or sent."
        )
    data = outcome.data
    if isinstance(data, LinkSent):
        return data
    known = data if isinstance(data, KnownIban) else KnownIban(data.iban, from_form=True)
    return KnownIban(known.value.replace(" ", "").upper(), known.from_form)


def link_result(sent: LinkSent) -> dict[str, Any]:
    """The tool result while the IBAN is still missing. A normal result, not an error."""
    return {
        "iban_needed": True,
        "link": sent.url,
        "nothing_sent": True,
        "next_step": (
            "Show the customer this link and ask them to enter their IBAN there (it is a page "
            "on their own computer; you will only see the last 4 characters). Do not ask for "
            "the IBAN in the chat. When they say they are done, call this tool again with the "
            "same details and without iban."
        ),
    }
