"""Local checks of the business rules, run BEFORE anything is sent to the API.

They catch mistakes early and explain them in plain words. The API stays the final judge:
it still validates everything itself. Phone and email formats are only checked for
presence here; the API's ValidatePhoneNumber and ValidateEmailAddress do the real check.
"""

import re
from datetime import date, timedelta

from harmony_mcp.models import ContractRequest

PHONE_CATEGORY = "PHONE"
GENDERS = ("Unknown", "Male", "Female")
COUNTRIES = ("NL", "BE")
MAX_START_DAYS_BACK = 14
MIN_AGE = 18
TEMPLATES_MODEL_MAX = 20  # SearchTemplates accepts a model name of at most 20 characters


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


def iban_ok(value: str) -> bool:
    """IBAN shape plus the mod-97 checksum (ISO 13616). Spaces are allowed."""
    iban = value.replace(" ", "").upper()
    if not re.fullmatch(r"[A-Z]{2}\d{2}[A-Z0-9]{11,30}", iban):
        return False
    digits = "".join(str(int(ch, 36)) for ch in iban[4:] + iban[:4])
    return int(digits) % 97 == 1


def serial_ok(value: str) -> bool:
    return len(value.strip()) >= 10


def retail_price_ok(text: str) -> bool:
    """CreateContract wants a string with a dot and at most 2 decimals, at least 1."""
    return bool(re.fullmatch(r"\d+(\.\d{1,2})?", text)) and float(text) >= 1


def age_on(birth: date, today: date) -> int:
    before_birthday = (today.month, today.day) < (birth.month, birth.day)
    return today.year - birth.year - int(before_birthday)


def templates_model(model: str) -> str:
    """Shorten a model name to what SearchTemplates accepts."""
    return model.strip()[:TEMPLATES_MODEL_MAX]


def contract_problems(req: ContractRequest, today: date) -> list[str]:
    """Every rule from the spec that we can check locally. Empty list = looks fine."""
    problems: list[str] = []
    cu, ins, dev = req.customer, req.insurance, req.device

    # Customer
    for name in ("lastName", "addressLine1", "addressLine2", "zipCode", "city"):
        if not getattr(cu, name).strip():
            problems.append(f"customer.{name} is required.")
    for name in ("phoneNumber", "emailAddress"):
        if not getattr(cu, name).strip():
            problems.append(f"customer.{name} is required.")
    if cu.gender not in GENDERS:
        problems.append("customer.gender must be Unknown, Male or Female.")
    if cu.countryCode not in COUNTRIES:
        problems.append("customer.countryCode must be NL or BE.")
    if cu.countryCode == "NL" and not (cu.initials or "").strip():
        problems.append("customer.initials is required for customers in NL.")
    if age_on(cu.dateOfBirth, today) < MIN_AGE:
        problems.append("The customer must be at least 18 years old.")
    if not iban_ok(cu.ibanCode):
        problems.append("customer.ibanCode is not a valid IBAN.")

    # Insurance
    if ins.startDate > today:
        problems.append("insurance.startDate cannot be in the future (it is the delivery date).")
    elif ins.startDate < today - timedelta(days=MAX_START_DAYS_BACK):
        problems.append("insurance.startDate can be at most 14 days in the past.")
    if not ins.templateCode.strip():
        problems.append("insurance.templateCode is required (take it from SearchTemplates).")
    for flag in ("acceptAutomaticPaymentCollection", "acceptPolicyTerms", "acceptPrivacyPolicy"):
        if getattr(ins, flag) is not True:
            problems.append(f"insurance.{flag} must be true.")

    # Device
    if dev.purchaseDate > today:
        problems.append("device.purchaseDate cannot be in the future.")
    if not retail_price_ok(dev.retailPrice):
        problems.append('device.retailPrice must be a string like "1299.00", at least 1.')
    if dev.itemCategoryCode == PHONE_CATEGORY:
        if not dev.imeiNo:
            problems.append("device.imeiNo is required for phones.")
        elif not imei_ok(dev.imeiNo):
            problems.append("device.imeiNo must be 15 digits and pass the Luhn check.")
    elif not dev.serialNo or not serial_ok(dev.serialNo):
        problems.append("device.serialNo is required for this device, at least 10 characters.")
    if not dev.itemNo.startswith(f"{dev.itemCategoryCode}-"):
        problems.append("device.itemNo does not match device.itemCategoryCode.")

    return problems
