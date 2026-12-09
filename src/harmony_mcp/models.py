"""Pydantic models for the Jubilee API: the CreateContract request and the responses we rely on.

Field names follow the API exactly (camelCase), so a model dumps straight to the JSON body.
Types are kept simple on purpose: the business rules live in rules.py, which gives clearer
messages than a type error would.
"""

from datetime import date
from decimal import ROUND_HALF_UP, Decimal
from typing import Any

from pydantic import BaseModel, ConfigDict


def price_text(value: float | int | str | Decimal) -> str:
    """Format a price the way CreateContract wants it: a string with a dot, e.g. "1299.00"."""
    return str(Decimal(str(value)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))


# --- CreateContract request -------------------------------------------------------------


class Customer(BaseModel):
    model_config = ConfigDict(extra="forbid")

    companyName: str | None = None
    chambresOfCommerceNumber: str | None = None
    gender: str = "Unknown"  # Unknown, Male or Female
    initials: str | None = None  # required for NL, optional for BE
    firstname: str | None = None
    middleName: str | None = None  # Dutch "tussenvoegsel", e.g. "van"
    lastName: str
    dateOfBirth: date
    addressLine1: str  # street
    addressLine2: str  # house number
    addressLine3: str | None = None  # house number addition
    zipCode: str
    city: str
    countryCode: str  # NL or BE
    phoneNumber: str
    emailAddress: str
    ibanCode: str


class Insurance(BaseModel):
    model_config = ConfigDict(extra="forbid")

    startDate: date  # delivery date: today or up to 14 days back
    templateCode: str  # from SearchTemplates
    discountCode: str | None = None
    acceptAutomaticPaymentCollection: bool
    acceptPolicyTerms: bool
    acceptPrivacyPolicy: bool


class Device(BaseModel):
    model_config = ConfigDict(extra="forbid")

    itemNo: str  # "<CATEGORY>-<MANUFACTURER>", e.g. PHONE-APPLE
    itemCategoryCode: str
    objectConditionCode: str  # from SearchObjectConditions, e.g. NIEUW
    manufacturer: str
    model: str
    serialNo: str | None = None  # required for non-phones
    imeiNo: str | None = None  # required for phones
    ean: str | None = None
    productType: str | None = None
    retailPrice: str  # a STRING here, e.g. "1299.00" (see price_text)
    purchaseDate: date
    includeTermsOfConditions: bool = False


class ContractRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    customer: Customer
    insurance: Insurance
    device: Device
    employeeNo: str | None = None
    shopNo: str | None = None
    externalReference: str | None = None  # set by the client for duplicate protection

    def to_payload(self) -> dict[str, Any]:
        """The JSON body: dates as YYYY-MM-DD, empty optional fields left out."""
        return self.model_dump(mode="json", exclude_none=True)


# --- Responses ----------------------------------------------------------------------------
# The spec says responses "may contain additional properties", so extra fields are kept.


class Template(BaseModel):
    """One insurance plan from SearchTemplates."""

    model_config = ConfigDict(extra="allow")

    code: str
    name: str = ""
    title: str = ""
    packageName: str = ""
    planName: str = ""
    invoicePeriodAmount: float  # premium per billing period
    invoicePeriodLength: int = 1  # billing period, in months
    excessFeeDamage: float | None = None
    excessFeeTheft: float | None = None
    insuredComponents: dict[str, Any] = {}


class ContractResult(BaseModel):
    model_config = ConfigDict(extra="allow")

    contractNo: str
    status: str | None = None
