"""Stand-in of Harmony's Jubilee API. STAND-IN, not Harmony.

Built from Harmony's published spec (docs.harmony.nl, "AI system prompt" page) so the
MCP server and its tests can run without Harmony's test environment and without secrets.

It copies the spec on purpose, including the awkward parts the client must handle:
  * every call is POST with a JSON body (some bodies are a plain JSON string),
  * SearchTemplates returns an envelope {"templates": [...]} or a bare array,
  * validation endpoints answer true/false, {"success": ...} or {"isValid": ...},
  * error bodies are not standard: an object, an array or plain text.

Run it:  uv run uvicorn standin.app:app --port 8000
"""

import base64
import os
import re
import secrets
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import date, timedelta
from typing import Annotated, Any

from fastapi import APIRouter, Body, Depends, FastAPI, Header, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import HTMLResponse, JSONResponse, PlainTextResponse
from pydantic import BaseModel, Field, StrictStr

from standin import catalog

# --------------------------------------------------------------------------------------
# Settings and in-memory state
# --------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Settings:
    username: str = "demo"
    password: str = "demo-password"
    token_ttl_seconds: float = 600  # 10 minutes, so a re-login can be shown in the demo
    slow_create_seconds: float = 0  # >0: CreateContract succeeds but answers late

    @classmethod
    def from_env(cls) -> "Settings":
        return cls(
            username=os.environ.get("STANDIN_USERNAME", cls.username),
            password=os.environ.get("STANDIN_PASSWORD", cls.password),
            token_ttl_seconds=float(os.environ.get("STANDIN_TOKEN_TTL_SECONDS", 600)),
            slow_create_seconds=float(os.environ.get("STANDIN_SLOW_CREATE_SECONDS", 0)),
        )


@dataclass
class State:
    tokens: dict[str, float] = field(default_factory=dict)  # token -> expiry time
    contracts: dict[str, dict] = field(default_factory=dict)  # contractNo -> record
    next_contract_no: int = 101
    lock: threading.Lock = field(default_factory=threading.Lock)


class ApiError(Exception):
    """An error answer. `body` may be a dict, a list or a str, like the real API."""

    def __init__(self, status_code: int, body: Any):
        self.status_code = status_code
        self.body = body


def _state(request: Request) -> State:
    return request.app.state.standin


# --------------------------------------------------------------------------------------
# Checks the stand-in uses. Deliberately NOT shared with the client's rules.py:
# the stand-in plays Harmony's side, so the tests compare two independent versions.
# --------------------------------------------------------------------------------------


def luhn_ok(digits: str) -> bool:
    """Luhn check: double every second digit from the right, the sum must end in 0."""
    total = 0
    for i, ch in enumerate(reversed(digits)):
        d = int(ch)
        if i % 2 == 1:
            d *= 2
            if d > 9:
                d -= 9
        total += d
    return total % 10 == 0


def imei_ok(value: str) -> bool:
    return bool(re.fullmatch(r"\d{15}", value)) and luhn_ok(value)


IBAN_LENGTHS = {"NL": 18, "BE": 16}


def iban_ok(value: str) -> bool:
    """Basic IBAN check: shape, length for NL/BE, and the ISO 13616 mod-97 checksum."""
    iban = value.replace(" ", "").upper()
    if not re.fullmatch(r"[A-Z]{2}\d{2}[A-Z0-9]{11,30}", iban):
        return False
    expected = IBAN_LENGTHS.get(iban[:2])
    if expected and len(iban) != expected:
        return False
    rearranged = iban[4:] + iban[:4]
    as_number = "".join(str(int(ch, 36)) for ch in rearranged)  # A=10 ... Z=35
    return int(as_number) % 97 == 1


def phone_ok(value: str) -> bool:
    """Dutch or Belgian number: +31 and 9 digits, 0 and 9 digits, or +32 and 8-9 digits."""
    compact = re.sub(r"[\s-]", "", value)
    return bool(re.fullmatch(r"\+31\d{9}|0\d{9}|\+32\d{8,9}", compact))


def email_ok(value: str) -> bool:
    return bool(re.fullmatch(r"[^@\s]+@[^@\s]+\.[A-Za-z]{2,}", value))


def serial_ok(value: str) -> bool:
    return bool(re.fullmatch(r"[A-Za-z0-9-]{10,30}", value.strip()))


def age_on(birth: date, today: date) -> int:
    before_birthday = (today.month, today.day) < (birth.month, birth.day)
    return today.year - birth.year - int(before_birthday)


# --------------------------------------------------------------------------------------
# Request bodies (field names and limits as in the spec)
# --------------------------------------------------------------------------------------


class Login(BaseModel):
    username: str
    password: str


class ManufacturerSearch(BaseModel):
    itemCategoryCode: str = Field(max_length=20)
    searchTerm: str
    exactMatch: bool


class ItemSearch(BaseModel):
    itemCategoryCode: str = Field(max_length=20)
    manufacturerCode: str | None = Field(default=None, max_length=100)
    searchTerm: str | None = Field(default=None, max_length=50)
    exactMatch: bool = False


class TemplateSearch(BaseModel):
    itemNo: str | None = Field(default=None, max_length=20)
    manufacturerCode: str | None = Field(default=None, max_length=20)
    itemCategoryCode: str | None = Field(default=None, max_length=20)
    model: str | None = Field(default=None, max_length=20)
    # A number here (a string is refused), minimum 1. In CreateContract it is a string.
    retailPrice: Annotated[float, Field(ge=1, strict=True)]
    includeTermsOfConditions: bool = False


class AddressSearch(BaseModel):
    zipCode: str
    houseNo: StrictStr  # the spec says houseNo is always a string


class SerialCheck(BaseModel):
    manufacturer: str
    serialNo: str


class Customer(BaseModel):
    companyName: str | None = Field(default=None, max_length=50)
    chambresOfCommerceNumber: str | None = Field(default=None, max_length=30)
    gender: str
    initials: str | None = Field(default=None, max_length=30)
    firstname: str | None = Field(default=None, max_length=30)
    middleName: str | None = Field(default=None, max_length=30)
    lastName: str = Field(max_length=50)
    dateOfBirth: date
    addressLine1: str  # street
    addressLine2: str  # house number
    addressLine3: str | None = None  # house number addition
    zipCode: str
    city: str
    countryCode: str = Field(max_length=2)
    phoneNumber: str
    emailAddress: str
    ibanCode: str


class Insurance(BaseModel):
    startDate: date
    templateCode: str = Field(max_length=20)
    discountCode: str | None = Field(default=None, max_length=30)
    acceptAutomaticPaymentCollection: bool
    acceptPolicyTerms: bool
    acceptPrivacyPolicy: bool


class DeviceIn(BaseModel):
    itemNo: str = Field(max_length=20)
    itemCategoryCode: str = Field(max_length=20)
    objectConditionCode: str = Field(max_length=20)
    manufacturer: str = Field(max_length=100)
    model: str = Field(max_length=50)
    serialNo: str | None = Field(default=None, max_length=30)
    imeiNo: str | None = Field(default=None, max_length=15)
    ean: str | None = Field(default=None, max_length=20)
    productType: str | None = None
    retailPrice: StrictStr  # a string with a dot, e.g. "1299.00"; a number is refused
    purchaseDate: date
    includeTermsOfConditions: bool = False


class ContractIn(BaseModel):
    customer: Customer
    insurance: Insurance
    device: DeviceIn
    employeeNo: str | None = None
    shopNo: str | None = None
    externalReference: str | None = None


class CancelIn(BaseModel):
    contractNo: str = Field(max_length=20)


# --------------------------------------------------------------------------------------
# Authentication
# --------------------------------------------------------------------------------------


def require_token(request: Request, authorization: Annotated[str | None, Header()] = None) -> None:
    """Every endpoint except login needs `Authorization: Bearer <token>`."""
    state, clock = _state(request), request.app.state.clock
    if not authorization or not authorization.startswith("Bearer "):
        raise ApiError(401, "Unauthorized: missing bearer token")  # plain-text error
    token = authorization.removeprefix("Bearer ")
    expires_at = state.tokens.get(token)
    if expires_at is None:
        raise ApiError(401, "Unauthorized: invalid token")
    if clock() >= expires_at:
        state.tokens.pop(token, None)
        raise ApiError(401, "Unauthorized: token expired")


public = APIRouter()
protected = APIRouter(dependencies=[Depends(require_token)])


@public.post("/api/token/login/")
def login(body: Login, request: Request) -> dict:
    settings: Settings = request.app.state.settings
    good_user = secrets.compare_digest(body.username, settings.username)
    good_pass = secrets.compare_digest(body.password, settings.password)
    if not (good_user and good_pass):
        raise ApiError(401, ["Invalid username or password"])  # array-shaped error
    # The real API issues a JWT. Clients must treat it as opaque, so a random string
    # is enough here.
    token = "standin-" + secrets.token_urlsafe(24)
    _state(request).tokens[token] = request.app.state.clock() + settings.token_ttl_seconds
    return {"token": token}


# --------------------------------------------------------------------------------------
# Search endpoints
# --------------------------------------------------------------------------------------

EmptyBody = Annotated[dict | None, Body()]


@protected.post("/api/insurance/SearchItemCategory")
def search_item_category(body: EmptyBody = None) -> list[dict]:
    return catalog.CATEGORIES


def _matches(text: str, term: str | None, exact: bool) -> bool:
    if not term:
        return True
    return text.lower() == term.lower() if exact else term.lower() in text.lower()


@protected.post("/api/insurance/SearchManufacturer")
def search_manufacturer(body: ManufacturerSearch) -> list[dict]:
    codes = {d.manufacturer_code for d in catalog.DEVICES if d.category == body.itemCategoryCode}
    return [
        {"code": code, "name": catalog.MANUFACTURERS[code]}
        for code in sorted(codes)
        if _matches(catalog.MANUFACTURERS[code], body.searchTerm, body.exactMatch)
    ]


@protected.post("/api/insurance/SearchItem")
def search_item(body: ItemSearch) -> list[dict]:
    return [
        d.as_json()
        for d in catalog.DEVICES
        if d.category == body.itemCategoryCode
        and (not body.manufacturerCode or d.manufacturer_code == body.manufacturerCode.upper())
        and _matches(d.model, body.searchTerm, body.exactMatch)
    ]


@protected.post("/api/insurance/SearchObjectConditions")
def search_object_conditions(body: EmptyBody = None) -> list[dict]:
    return catalog.OBJECT_CONDITIONS


FAKE_TERMS = base64.b64encode(b"STAND-IN terms and conditions. Not Harmony. Not a PDF.").decode()


@protected.post("/api/insurance/SearchTemplates")
def search_templates(body: TemplateSearch) -> Any:
    # Either itemNo alone, or both manufacturerCode and itemCategoryCode.
    if body.itemNo:
        item_no = body.itemNo
    elif body.manufacturerCode and body.itemCategoryCode:
        item_no = f"{body.itemCategoryCode}-{body.manufacturerCode}"
    else:
        raise ApiError(400, {"message": "Give itemNo, or manufacturerCode and itemCategoryCode"})
    if item_no not in catalog.ITEM_NOS:
        raise ApiError(400, {"message": f"Unknown item {item_no}", "code": "UNKNOWN_ITEM"})

    category = item_no.split("-")[0]
    templates = catalog.templates_for(category, body.retailPrice)
    if body.includeTermsOfConditions:
        templates = [{**t, "termsOfConditions": FAKE_TERMS} for t in templates]

    # Fixed rule so both shapes get exercised: an envelope when called with itemNo,
    # a bare array when called with manufacturerCode + itemCategoryCode.
    return {"templates": templates} if body.itemNo else templates


@protected.post("/api/data/SearchAddress")
def search_address(body: AddressSearch) -> list[dict]:
    zip_code = body.zipCode.replace(" ", "").upper()
    if not re.fullmatch(r"[1-9]\d{3}[A-Z]{2}", zip_code):
        raise ApiError(400, {"message": "zipCode must look like 1234AB"})
    found = catalog.ADDRESSES.get((zip_code, body.houseNo.strip()))
    if not found:
        return []
    return [
        {
            "street": found["street"],
            "houseNo": body.houseNo.strip(),
            "houseNoAddition": "",
            "zipCode": zip_code,
            "city": found["city"],
            "countryCode": "NL",
        }
    ]


# --------------------------------------------------------------------------------------
# Validation endpoints. Each uses one fixed response shape; the shapes differ on purpose.
# --------------------------------------------------------------------------------------

PlainString = Annotated[str, Body()]  # the body is a JSON string such as "+31612345678"


@protected.post("/api/data/ValidateSerialNo")
def validate_serial_no(body: SerialCheck) -> dict:
    return {"success": serial_ok(body.serialNo)}


@protected.post("/api/data/ValidateImei")
def validate_imei(value: PlainString) -> bool:
    return imei_ok(value)


@protected.post("/api/data/ValidateIban")
def validate_iban(value: PlainString) -> dict:
    return {"isValid": iban_ok(value)}


@protected.post("/api/data/ValidatePhoneNumber")
def validate_phone_number(value: PlainString) -> dict:
    return {"success": phone_ok(value)}


@protected.post("/api/data/ValidateEmailAddress")
def validate_email_address(value: PlainString) -> bool:
    return email_ok(value)


# --------------------------------------------------------------------------------------
# Contracts
# --------------------------------------------------------------------------------------

GENDERS = {"Unknown", "Male", "Female"}
CONDITION_CODES = {c["code"] for c in catalog.OBJECT_CONDITIONS}


def contract_problems(c: ContractIn, today: date) -> list[dict]:
    """Check every business rule from the spec. Returns all problems, not just the first."""
    problems: list[dict] = []

    def problem(prop: str, error: str) -> None:
        problems.append({"property": prop, "error": error})

    cu, ins, dev = c.customer, c.insurance, c.device

    # Customer
    for name in ("lastName", "addressLine1", "addressLine2", "zipCode", "city"):
        if not getattr(cu, name).strip():
            problem(f"customer.{name}", "Required")
    if cu.gender not in GENDERS:
        problem("customer.gender", "Must be Unknown, Male or Female")
    if cu.countryCode not in ("NL", "BE"):
        problem("customer.countryCode", "Only NL and BE are supported")
    if cu.countryCode == "NL" and not (cu.initials or "").strip():
        problem("customer.initials", "Required for NL customers")
    if age_on(cu.dateOfBirth, today) < 18:
        problem("customer.dateOfBirth", "Customer must be at least 18 years old")
    if not phone_ok(cu.phoneNumber):
        problem("customer.phoneNumber", "Invalid phone number")
    if not email_ok(cu.emailAddress):
        problem("customer.emailAddress", "Invalid email address")
    if not iban_ok(cu.ibanCode):
        problem("customer.ibanCode", "Invalid IBAN")

    # Insurance
    if ins.startDate > today:
        problem("insurance.startDate", "Start date cannot be in the future")
    elif ins.startDate < today - timedelta(days=14):
        problem("insurance.startDate", "Start date can be at most 14 days in the past")
    for flag in ("acceptAutomaticPaymentCollection", "acceptPolicyTerms", "acceptPrivacyPolicy"):
        if getattr(ins, flag) is not True:
            problem(f"insurance.{flag}", "Must be true")

    # Device
    if dev.itemNo not in catalog.ITEM_NOS:
        problem("device.itemNo", "Unknown itemNo")
    elif dev.itemNo.split("-")[0] != dev.itemCategoryCode:
        problem("device.itemCategoryCode", "Does not match itemNo")
    if dev.objectConditionCode not in CONDITION_CODES:
        problem("device.objectConditionCode", "Use a code from SearchObjectConditions")
    for name in ("manufacturer", "model"):
        if not getattr(dev, name).strip():
            problem(f"device.{name}", "Required")
    if dev.purchaseDate > today:
        problem("device.purchaseDate", "Purchase date cannot be in the future")

    price: float | None = None
    if re.fullmatch(r"\d+(\.\d{1,2})?", dev.retailPrice):
        price = float(dev.retailPrice)
        if price < 1:
            problem("device.retailPrice", "Must be at least 1")
    else:
        problem("device.retailPrice", 'Use a string with a dot, e.g. "1299.00"')

    if dev.itemCategoryCode == "PHONE":
        if not dev.imeiNo:
            problem("device.imeiNo", "Required for phones")
        elif not imei_ok(dev.imeiNo):
            problem("device.imeiNo", "IMEI must be 15 digits and pass the Luhn check")
    elif not dev.serialNo or len(dev.serialNo.strip()) < 10:
        problem("device.serialNo", "Required for this category, at least 10 characters")

    # The template must come from SearchTemplates for this category and price.
    parsed = catalog.parse_template_code(ins.templateCode)
    if parsed is None:
        problem("insurance.templateCode", "Unknown template; use a code from SearchTemplates")
    else:
        category, band, _plan = parsed
        if category != dev.itemCategoryCode:
            problem("insurance.templateCode", "Template is for another device category")
        elif price is not None and catalog.price_band(price) != band:
            problem("insurance.templateCode", "Template does not match the device retail price")

    return problems


@protected.post("/api/insurance/CreateContract")
def create_contract(body: ContractIn, request: Request) -> dict:
    problems = contract_problems(body, request.app.state.today())
    if problems:
        raise ApiError(400, problems)  # array of {property, error}

    state = _state(request)
    with state.lock:
        contract_no = f"TEST-{state.next_contract_no:06d}"
        state.next_contract_no += 1
        # Store only what the stand-in needs; no customer details are kept.
        state.contracts[contract_no] = {
            "status": "created",
            "templateCode": body.insurance.templateCode,
            "externalReference": body.externalReference,
        }

    # Optional: the contract IS created, but the answer comes late. This lets the demo
    # show why the client must never resend CreateContract after a timeout.
    delay = request.app.state.settings.slow_create_seconds
    if delay > 0:
        time.sleep(delay)
    return {"contractNo": contract_no, "status": "created"}


@protected.post("/api/insurance/CancelContract")
def cancel_contract(body: CancelIn, request: Request) -> dict:
    state = _state(request)
    with state.lock:
        record = state.contracts.get(body.contractNo)
        if record is None:
            raise ApiError(404, {"message": f"Contract {body.contractNo} not found"})
        if record["status"] == "cancelled":
            raise ApiError(409, f"Contract {body.contractNo} is already cancelled")
        record["status"] = "cancelled"
    return {"contractNo": body.contractNo, "status": "cancelled"}


# --------------------------------------------------------------------------------------
# The app
# --------------------------------------------------------------------------------------


REPO_URL = "https://github.com/rezamalik/harmony-mcp-demo"
LANDING_PAGE = f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Jubilee API stand-in (demo, not Harmony)</title>
<style>
  body {{ font-family: system-ui, sans-serif; max-width: 40rem; margin: 4rem auto;
         padding: 0 1rem; line-height: 1.5; color: #1a1a1a; }}
  ul {{ padding-left: 1.2rem; }}
  footer {{ margin-top: 2rem; color: #666; font-size: 0.9rem; }}
</style>
</head>
<body>
<h1>Jubilee API stand-in (demo, not Harmony)</h1>
<p>A fake version of Harmony's Jubilee insurance API, with made-up data only,
for demonstrating an MCP server that sells device cover.</p>
<ul>
  <li><a href="/docs">/docs</a>: the API reference</li>
  <li><a href="/health">/health</a>: status check</li>
  <li><a href="{REPO_URL}">GitHub repository</a></li>
</ul>
<footer>Built by Reza Malik</footer>
</body>
</html>
"""


def create_app(
    settings: Settings | None = None,
    clock: Callable[[], float] = time.time,
    today: Callable[[], date] = date.today,
) -> FastAPI:
    """Build a fresh stand-in. Tests pass their own settings, clock and date."""
    app = FastAPI(
        title="Jubilee API (STAND-IN, not Harmony)",
        description="Fake version of Harmony's Jubilee API for demos and tests. Fake data only.",
    )
    app.state.settings = settings or Settings.from_env()
    app.state.standin = State()
    app.state.clock = clock
    app.state.today = today

    @app.middleware("http")
    async def mark_as_stand_in(request: Request, call_next):
        response = await call_next(request)
        response.headers["X-Stand-In"] = "true"
        return response

    @app.exception_handler(ApiError)
    async def api_error(request: Request, exc: ApiError):
        if isinstance(exc.body, str):
            return PlainTextResponse(exc.body, status_code=exc.status_code)
        return JSONResponse(exc.body, status_code=exc.status_code)

    @app.exception_handler(RequestValidationError)
    async def bad_request(request: Request, exc: RequestValidationError):
        # A non-standard object, shaped like an ASP.NET problem response.
        errors: dict[str, list[str]] = {}
        for err in exc.errors():
            where = ".".join(str(part) for part in err["loc"][1:]) or "body"
            errors.setdefault(where, []).append(err["msg"])
        body = {"title": "One or more validation errors occurred.", "status": 400}
        return JSONResponse({**body, "errors": errors}, status_code=400)

    @app.get("/", response_class=HTMLResponse, include_in_schema=False)
    async def landing() -> str:
        """A short page for people who open the URL in a browser. No login, no data."""
        return LANDING_PAGE

    @app.get("/health")
    async def health() -> dict[str, Any]:
        """For Docker, Caddy and the smoke test. No login, no data."""
        return {"status": "ok", "standIn": True}

    app.include_router(public)
    app.include_router(protected)
    return app


app = create_app()
