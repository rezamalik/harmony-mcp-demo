"""Mask personal data (IBAN, email, phone, date of birth) before anything is logged.

Two layers:
  1. `masked()` / `masked_body()` mask known fields when the client logs a request.
  2. `MaskingFilter` is a safety net on the log handler: it scrubs IBAN-, email- and
     phone-shaped text from every log line, whatever code wrote it.
"""

import logging
import re
from typing import Any


def mask_iban(value: str) -> str:
    v = value.replace(" ", "")
    return v[:4] + "*" * (len(v) - 8) + v[-4:] if len(v) > 8 else "****"


def mask_email(value: str) -> str:
    local, at, domain = value.partition("@")
    return f"{local[:1]}***@{domain}" if at else "***"


def mask_phone(value: str) -> str:
    v = value.replace(" ", "")
    return v[:3] + "*" * (len(v) - 5) + v[-2:] if len(v) > 5 else "***"


def mask_date(value: str) -> str:
    return "****-**-**"


# Field name -> how to mask it. Used for JSON objects such as the CreateContract body.
FIELD_MASKS = {
    "ibanCode": mask_iban,
    "emailAddress": mask_email,
    "phoneNumber": mask_phone,
    "dateOfBirth": mask_date,
}

# The validation endpoints take a plain JSON string, so mask by endpoint instead.
PATH_MASKS = {
    "/api/data/ValidateIban": mask_iban,
    "/api/data/ValidateEmailAddress": mask_email,
    "/api/data/ValidatePhoneNumber": mask_phone,
}


def masked(data: Any) -> Any:
    """Return a copy of `data` with sensitive fields masked (works on nested dicts/lists)."""
    if isinstance(data, dict):
        return {
            key: FIELD_MASKS[key](str(value))
            if key in FIELD_MASKS and value is not None
            else masked(value)
            for key, value in data.items()
        }
    if isinstance(data, list):
        return [masked(item) for item in data]
    return data


def masked_body(path: str, body: Any) -> Any:
    if isinstance(body, str) and path in PATH_MASKS:
        return PATH_MASKS[path](body)
    return masked(body)


# --- Safety net for every log line ------------------------------------------------------

IBAN_TEXT = re.compile(r"\b[A-Z]{2}\d{2}(?: ?[A-Z0-9]{4}){2,7}(?: ?[A-Z0-9]{1,4})?\b")
EMAIL_TEXT = re.compile(r"\b[\w.+-]+@[\w-]+(?:\.[\w-]+)+\b")
PHONE_TEXT = re.compile(r"(?<![\w*])\+?\d[\d -]{8,}\d\b")


def scrub(text: str) -> str:
    text = IBAN_TEXT.sub(lambda m: mask_iban(m.group()), text)
    text = EMAIL_TEXT.sub(lambda m: mask_email(m.group()), text)
    return PHONE_TEXT.sub(lambda m: mask_phone(m.group()), text)


class MaskingFilter(logging.Filter):
    """Attach to a log handler: rewrites each record's message with `scrub()`."""

    def filter(self, record: logging.LogRecord) -> bool:
        record.msg = scrub(record.getMessage())
        record.args = None
        return True
