"""Turn the API's varying response shapes into one predictable shape.

The spec documents three quirks:
  * SearchTemplates returns {"templates": [...]} or a bare array [...].
  * Validation endpoints return true/false, {"success": bool} or {"isValid": bool}.
  * Error bodies are an object, an array or plain text.

Anything we do not recognise raises UnexpectedResponse rather than being guessed at:
for example, an unknown validation shape must never be read as "valid".
"""

import json
from typing import Any

from harmony_mcp.models import ContractResult, Template


class UnexpectedResponse(Exception):
    """The API answered with a shape this client does not know."""


def as_list(body: Any, key: str) -> list:
    """A list response that may also arrive wrapped as {key: [...]}."""
    if isinstance(body, list):
        return body
    if isinstance(body, dict) and isinstance(body.get(key), list):
        return body[key]
    raise UnexpectedResponse(f"Expected a list or {{{key!r}: [...]}}, got {type(body).__name__}")


def templates(body: Any) -> list[Template]:
    return [Template.model_validate(item) for item in as_list(body, "templates")]


def is_valid(body: Any) -> bool:
    """Validation answer as a bool: true, {"success": true} or {"isValid": true}."""
    if isinstance(body, bool):
        return body
    if isinstance(body, dict):
        for key in ("isValid", "success"):
            if isinstance(body.get(key), bool):
                return body[key]
    raise UnexpectedResponse(f"Unknown validation response: {body!r}")


def contract_result(body: Any) -> ContractResult:
    if not isinstance(body, dict) or not body.get("contractNo"):
        raise UnexpectedResponse("CreateContract answered without a contractNo")
    return ContractResult.model_validate(body)


def error_detail(text: str) -> Any:
    """Parse an error body as JSON if possible, otherwise keep the plain text."""
    try:
        return json.loads(text)
    except ValueError:
        return text


def error_message(detail: Any) -> str:
    """One readable line from any error shape, for logs and for the AI assistant."""
    if isinstance(detail, str):
        return detail.strip() or "(empty error body)"
    if isinstance(detail, list):
        return "; ".join(error_message(item) for item in detail) or "(empty error list)"
    if isinstance(detail, dict):
        # The stand-in's rule errors: {"property": ..., "error": ...}
        if "property" in detail and "error" in detail:
            return f"{detail['property']}: {detail['error']}"
        # ASP.NET-style: {"title": ..., "errors": {"field": ["msg", ...]}}
        if isinstance(detail.get("errors"), dict):
            parts = [
                f"{field}: {', '.join(map(str, msgs))}" for field, msgs in detail["errors"].items()
            ]
            return "; ".join(parts)
        for key in ("message", "title", "error", "detail"):
            if isinstance(detail.get(key), str):
                return detail[key]
    return json.dumps(detail, ensure_ascii=False)
