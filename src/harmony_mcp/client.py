"""Async client for Harmony's Jubilee API.

Safety rules, in the order a reviewer would ask about them:
  * Production is refused, here and in config.py.
  * The login token is cached. On a 401 the client logs in again ONCE and resends;
    a second 401 is an error.
  * Every request has a 10-second timeout.
  * Search and validation calls change nothing, so network errors are retried up to 2 times.
  * CreateContract is NEVER retried automatically. A ledger row is written before sending;
    after a timeout the outcome is "unknown" and a person must check before trying again.
    Until they have, no other contract is created on that target (not even from a new
    preview with a new reference).
  * CancelContract is not retried either; a timeout or server error is reported as an
    unknown outcome, and an answer without status "cancelled" is not taken as success.
  * The API's error text is masked before the assistant sees it, and never stored.
  * Logs show method, path, status and time. Bodies appear only at DEBUG, and masked.
"""

import logging
import time
import uuid
from collections.abc import Callable
from datetime import date
from typing import Any

import anyio
import httpx

from harmony_mcp import normalize, rules
from harmony_mcp.config import Credentials, Settings, refuse_production
from harmony_mcp.ledger import Ledger
from harmony_mcp.masking import masked, masked_body, scrub
from harmony_mcp.models import ContractRequest, ContractResult, Template

log = logging.getLogger("harmony_mcp.client")

LOGIN = "/api/token/login/"
CREATE = "/api/insurance/CreateContract"
CANCEL = "/api/insurance/CancelContract"

# Errors where the request certainly never reached the server, so nothing was created.
NOT_SENT = (httpx.ConnectError, httpx.ConnectTimeout, httpx.PoolTimeout)


class JubileeError(Exception):
    def __init__(self, message: str, status_code: int | None = None, detail: Any = None):
        super().__init__(message)
        self.status_code = status_code
        self.detail = detail


class AuthError(JubileeError):
    """Login failed, or the token was refused twice."""


class RuleViolation(JubileeError):
    """The local business-rule check failed. Nothing was sent."""

    def __init__(self, problems: list[str]):
        super().__init__("The contract breaks these rules: " + " ".join(problems))
        self.problems = problems


class OutcomeUnknown(JubileeError):
    """CreateContract may or may not have created a contract. It was NOT sent again."""

    def __init__(self, reference: str, reason: str):
        super().__init__(
            f"No clear answer from the API ({reason}). The contract may or may not exist. "
            f"It was NOT sent again. Check reference {reference} with Harmony before retrying."
        )
        self.reference = reference


class UnresolvedAttempt(JubileeError):
    """An earlier CreateContract on this target has an unknown outcome. Nothing was sent."""

    def __init__(self, references: list[str]):
        refs = ", ".join(references)
        super().__init__(
            f"Not sent: an earlier policy creation ({refs}) has an unknown outcome, so that "
            "policy may already exist. Creating another one could insure the customer twice. "
            "A person must check it with Harmony first and then close it with: "
            "uv run python -m harmony_mcp.ledger resolve <reference> created <contract number>"
            " (or: ... failed)."
        )
        self.references = references


class CancelOutcomeUnknown(JubileeError):
    """CancelContract may or may not have cancelled the contract. It was NOT sent again."""

    def __init__(self, contract_no: str, reason: str):
        super().__init__(
            f"No clear answer from the API ({reason}). Contract {contract_no} may or may not "
            "be cancelled. It was NOT sent again. Check it with Harmony before trying again."
        )
        self.contract_no = contract_no


# Longest piece of API error text passed on to the assistant.
MAX_ERROR_TEXT = 300


def new_reference() -> str:
    """A unique externalReference for one CreateContract attempt."""
    return f"mcp-{uuid.uuid4().hex[:16]}"


class JubileeClient:
    def __init__(
        self,
        base_url: str,
        credentials: Credentials,
        ledger: Ledger,
        *,
        target: str = "standin",
        timeout: float = 10.0,
        max_retries: int = 2,
        retry_delay: float = 0.5,
        transport: httpx.AsyncBaseTransport | None = None,  # tests pass an in-process one
        today: Callable[[], date] = date.today,
    ):
        refuse_production(base_url)
        self._http = httpx.AsyncClient(base_url=base_url, timeout=timeout, transport=transport)
        self._credentials = credentials
        self._token: str | None = None
        self._max_retries = max_retries
        self._retry_delay = retry_delay
        self._today = today
        self.ledger = ledger
        self.target = target

    @classmethod
    def from_settings(
        cls, settings: Settings, credentials: Credentials, ledger: Ledger
    ) -> "JubileeClient":
        return cls(
            settings.base_url,
            credentials,
            ledger,
            target=settings.target,
            timeout=settings.timeout_seconds,
        )

    async def aclose(self) -> None:
        await self._http.aclose()

    async def __aenter__(self) -> "JubileeClient":
        return self

    async def __aexit__(self, *exc_info: object) -> None:
        await self.aclose()

    # --- Plumbing ---------------------------------------------------------------------------

    async def _login(self) -> None:
        body = {"username": self._credentials.username, "password": self._credentials.password}
        response = await self._http.post(LOGIN, json=body)  # the body is never logged
        log.info("POST %s -> %s", LOGIN, response.status_code)
        if response.status_code != 200:
            detail = normalize.error_detail(response.text)
            raise AuthError(
                f"Login failed: {normalize.error_message(detail)}", response.status_code, detail
            )
        token = response.json().get("token") if response.text else None
        if not token:
            raise AuthError("Login answered without a token")
        self._token = token

    async def _post(self, path: str, body: Any) -> httpx.Response:
        log.debug("POST %s body=%s", path, masked_body(path, body))
        started = time.monotonic()
        try:
            response = await self._http.post(
                path, json=body, headers={"Authorization": f"Bearer {self._token}"}
            )
        except httpx.TransportError as exc:
            # Log failures too, so a timed-out CreateContract leaves a trace in the logs.
            elapsed_ms = (time.monotonic() - started) * 1000
            log.warning("POST %s -> %s (%.0f ms)", path, type(exc).__name__, elapsed_ms)
            raise
        elapsed_ms = (time.monotonic() - started) * 1000
        log.info("POST %s -> %s (%.0f ms)", path, response.status_code, elapsed_ms)
        return response

    async def _send(self, path: str, body: Any) -> httpx.Response:
        """One request with the cached token. On a 401: log in again once and resend."""
        if self._token is None:
            await self._login()
        response = await self._post(path, body)
        if response.status_code == 401:
            # A 401 means the server refused the request before doing anything,
            # so sending it once more after a fresh login is safe.
            log.info("Token refused; logging in again")
            self._token = None
            await self._login()
            response = await self._post(path, body)
            if response.status_code == 401:
                raise AuthError("The API refused a fresh token", 401, response.text)
        return response

    async def _call(self, path: str, body: Any, *, retry: bool) -> Any:
        """Send and return the parsed JSON. Network errors are retried only if `retry`."""
        attempts = 1 + (self._max_retries if retry else 0)
        for attempt in range(1, attempts + 1):
            try:
                response = await self._send(path, body)
                break
            except httpx.TransportError as exc:
                if attempt == attempts:
                    raise
                log.warning(
                    "%s on %s, retry %d of %d", type(exc).__name__, path, attempt, attempts - 1
                )
                await anyio.sleep(self._retry_delay * attempt)

        if not response.is_success:
            detail = normalize.error_detail(response.text)
            log.warning("POST %s failed: %s", path, masked(detail))
            # The API's own words may echo customer data or try to instruct the assistant:
            # mask IBAN/email/phone-shaped text and keep it short.
            text = scrub(normalize.error_message(detail))[:MAX_ERROR_TEXT]
            message = f"{path} failed ({response.status_code}): {text}"
            raise JubileeError(message, response.status_code, detail)
        try:
            return response.json()
        except ValueError as exc:
            raise normalize.UnexpectedResponse(f"{path} did not answer with JSON") from exc

    # --- Search -----------------------------------------------------------------------------

    async def item_categories(self) -> list[dict]:
        body = await self._call("/api/insurance/SearchItemCategory", {}, retry=True)
        return normalize.as_list(body, "categories")

    async def manufacturers(self, category: str, search: str = "", exact: bool = False) -> list:
        request = {"itemCategoryCode": category, "searchTerm": search, "exactMatch": exact}
        body = await self._call("/api/insurance/SearchManufacturer", request, retry=True)
        return normalize.as_list(body, "manufacturers")

    async def items(
        self,
        category: str,
        manufacturer_code: str | None = None,
        search: str | None = None,
        exact: bool = False,
    ) -> list[dict]:
        request = {
            "itemCategoryCode": category,
            "manufacturerCode": manufacturer_code or "",
            "searchTerm": search or "",
            "exactMatch": exact,
        }
        body = await self._call("/api/insurance/SearchItem", request, retry=True)
        return normalize.as_list(body, "items")

    async def object_conditions(self) -> list[dict]:
        body = await self._call("/api/insurance/SearchObjectConditions", {}, retry=True)
        return normalize.as_list(body, "conditions")

    async def templates(
        self,
        retail_price: float,
        *,
        item_no: str | None = None,
        category: str | None = None,
        manufacturer_code: str | None = None,
        model: str | None = None,
        include_terms: bool = False,
    ) -> list[Template]:
        """Insurance plans for a device. Give item_no, or category + manufacturer_code."""
        if retail_price < 1:
            raise ValueError("retail_price must be at least 1")
        # Here retailPrice is a NUMBER (in CreateContract it is a string).
        request: dict[str, Any] = {
            "retailPrice": float(retail_price),
            "includeTermsOfConditions": include_terms,
        }
        if item_no:
            request["itemNo"] = item_no
        elif category and manufacturer_code:
            request["itemCategoryCode"] = category
            request["manufacturerCode"] = manufacturer_code
        else:
            raise ValueError("Give item_no, or both category and manufacturer_code")
        if model:
            request["model"] = rules.templates_model(model)
        body = await self._call("/api/insurance/SearchTemplates", request, retry=True)
        return normalize.templates(body)

    async def address(self, zip_code: str, house_no: str | int) -> list:
        request = {"zipCode": zip_code.replace(" ", "").upper(), "houseNo": str(house_no)}
        body = await self._call("/api/data/SearchAddress", request, retry=True)
        return body if isinstance(body, list) else [body]  # object or array, per the spec

    # --- Validation (each body is a plain JSON string, except the serial check) --------------

    async def validate_serial_no(self, manufacturer: str, serial_no: str) -> bool:
        request = {"manufacturer": manufacturer, "serialNo": serial_no}
        return normalize.is_valid(
            await self._call("/api/data/ValidateSerialNo", request, retry=True)
        )

    async def validate_imei(self, imei: str) -> bool:
        return normalize.is_valid(await self._call("/api/data/ValidateImei", imei, retry=True))

    async def validate_iban(self, iban: str) -> bool:
        return normalize.is_valid(await self._call("/api/data/ValidateIban", iban, retry=True))

    async def validate_phone(self, phone: str) -> bool:
        path = "/api/data/ValidatePhoneNumber"
        return normalize.is_valid(await self._call(path, phone, retry=True))

    async def validate_email(self, email: str) -> bool:
        path = "/api/data/ValidateEmailAddress"
        return normalize.is_valid(await self._call(path, email, retry=True))

    # --- Contracts --------------------------------------------------------------------------

    async def create_contract(self, request: ContractRequest) -> ContractResult:
        """Create a contract exactly once. Never retried; see the module docstring."""
        problems = rules.contract_problems(request, self._today())
        if problems:
            raise RuleViolation(problems)

        # A new preview has a new reference, so the ledger's per-reference check alone would
        # not stop a second policy after an unknown outcome. This does.
        pending = self.ledger.unresolved(self.target)
        if pending:
            raise UnresolvedAttempt([row["external_reference"] for row in pending])

        reference = request.externalReference or new_reference()
        request = request.model_copy(update={"externalReference": reference})
        # Written BEFORE sending. Raises DuplicateSubmission if this reference was used.
        self.ledger.start(reference, self.target, request.insurance.templateCode)

        try:
            body = await self._call(CREATE, request.to_payload(), retry=False)
        except NOT_SENT as exc:
            self.ledger.mark_failed(reference, f"not sent: {type(exc).__name__}")
            raise JubileeError("Could not reach the API, so nothing was sent.") from exc
        except httpx.TransportError as exc:  # e.g. ReadTimeout: it may have arrived
            self.ledger.mark_outcome_unknown(reference, type(exc).__name__)
            raise OutcomeUnknown(reference, type(exc).__name__) from exc
        except JubileeError as exc:
            if exc.status_code is not None and exc.status_code >= 500:
                # A server error can happen after the contract was saved.
                self.ledger.mark_outcome_unknown(reference, f"HTTP {exc.status_code}")
                raise OutcomeUnknown(reference, f"HTTP {exc.status_code}") from exc
            # Only the status: the error text could echo customer data.
            self.ledger.mark_failed(reference, f"refused: HTTP {exc.status_code}")
            raise

        try:
            result = normalize.contract_result(body)
        except normalize.UnexpectedResponse as exc:
            self.ledger.mark_outcome_unknown(reference, "answer without contractNo")
            raise OutcomeUnknown(reference, "answer without a contract number") from exc
        self.ledger.mark_created(reference, result.contractNo)
        log.info("Contract %s created (reference %s)", result.contractNo, reference)
        return result

    async def cancel_contract(self, contract_no: str) -> dict:
        """Cancel a contract. Not retried automatically either: it changes data.

        Success only on an answer with status "cancelled". A timeout, a server error or any
        other answer is an unknown outcome: the cancellation may or may not have happened.
        """
        try:
            body = await self._call(CANCEL, {"contractNo": contract_no}, retry=False)
        except NOT_SENT as exc:
            raise JubileeError(
                "Could not reach the API, so the cancellation was not sent."
            ) from exc
        except httpx.TransportError as exc:
            raise CancelOutcomeUnknown(contract_no, type(exc).__name__) from exc
        except JubileeError as exc:
            if exc.status_code is not None and exc.status_code >= 500:
                raise CancelOutcomeUnknown(contract_no, f"HTTP {exc.status_code}") from exc
            raise
        if not isinstance(body, dict) or body.get("status") != "cancelled":
            raise CancelOutcomeUnknown(contract_no, "an answer without status 'cancelled'")
        self.ledger.mark_cancelled(contract_no)
        return body
