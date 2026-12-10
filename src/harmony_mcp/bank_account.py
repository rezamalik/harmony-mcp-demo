"""Ask the customer for their IBAN directly, so the AI assistant never handles it.

Uses MCP form elicitation: the server asks the client app (such as Claude Desktop) to show
a small form. What the customer types goes from the app to this server. Every tool result
the assistant sees shows only the masked IBAN (NL91**********4300).

Built on the SDK's resolvers (`Resolve` + `Elicit`), which follow the negotiated protocol:
up to 2025-11-25 the server sends an `elicitation/create` request in the middle of the tool
call; from 2026-07-28 the tool call returns `InputRequiredResult` and the client retries
with the answer (carried in an encrypted `requestState`, so the client cannot read it).

If the app does not support elicitation, the tools say so plainly instead of failing
silently or asking the assistant to collect the IBAN in the chat.
"""

import logging
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from mcp.server.mcpserver import AcceptedElicitation, Context, Elicit
from mcp.server.mcpserver.exceptions import ToolError
from pydantic import BaseModel, Field

log = logging.getLogger("harmony_mcp.bank_account")

FORM_MESSAGE = (
    "Harmony device insurance (TEST): the bank account (IBAN) for the monthly direct debit. "
    "It goes to the insurance tool; the assistant is shown only the last 4 characters."
)

NOT_SUPPORTED = (
    "This app cannot ask the customer for the IBAN directly: it does not support MCP form "
    "elicitation. Nothing was checked or sent. Do not ask for the IBAN in the chat. Use an "
    "MCP client that supports elicitation (for example the MCP Inspector)."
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
    """An IBAN the server already has: given in the tool call, or entered in the form earlier."""

    value: str
    from_form: bool


def supports_form_elicitation(ctx: Context) -> bool:
    """True if the client declared form elicitation. An empty `elicitation: {}` counts as
    form support (the spec's rule for older clients)."""
    capabilities = ctx.client_capabilities
    elicitation = capabilities.elicitation if capabilities else None
    log.info("Client elicitation capability: %s", elicitation)  # no personal data
    if elicitation is None:
        return False
    return elicitation.form is not None or elicitation.url is None


def _ask(ctx: Context) -> Elicit[BankAccountForm]:
    if not supports_form_elicitation(ctx):
        raise ToolError(NOT_SUPPORTED)
    return Elicit(FORM_MESSAGE, BankAccountForm)


def ask_unless_given(ctx: Context, iban: str | None) -> KnownIban | Elicit[BankAccountForm]:
    """Resolver for check_customer_details: use the `iban` argument if the assistant passed
    one (MCP Inspector, smoke test), otherwise show the form."""
    return KnownIban(iban, from_form=False) if iban is not None else _ask(ctx)


def ask_unless_known(
    remembered: Callable[[], str | None],
) -> Callable[[Context, str | None], KnownIban | Elicit[BankAccountForm]]:
    """Resolver for preview_policy: like ask_unless_given, but first reuses the IBAN the
    customer already entered in the form (from check_customer_details)."""

    def resolve(ctx: Context, iban: str | None) -> KnownIban | Elicit[BankAccountForm]:
        if iban is not None:
            return KnownIban(iban, from_form=False)
        if (earlier := remembered()) is not None:
            return KnownIban(earlier, from_form=True)
        return _ask(ctx)

    return resolve


def entered_iban(outcome: Any) -> KnownIban:
    """Turn the resolver's outcome into a normalised IBAN (no spaces, upper case).

    Raises ToolError if the customer declined or cancelled the form.
    """
    if not isinstance(outcome, AcceptedElicitation):
        raise ToolError(
            f"The customer did not enter an IBAN (they chose {outcome.action}). "
            "Nothing was checked or sent."
        )
    data = outcome.data
    known = data if isinstance(data, KnownIban) else KnownIban(data.iban, from_form=True)
    return KnownIban(known.value.replace(" ", "").upper(), known.from_form)
