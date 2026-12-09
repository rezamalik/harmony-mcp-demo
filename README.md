# harmony-mcp-demo

An MCP server that lets an AI assistant find device insurance cover and create **test** policies through Harmony's Jubilee API.

Work in progress. Full README follows in Stage 4.

## Run the stand-in

The stand-in is a fake version of the Jubilee API (STAND-IN, not Harmony), built from Harmony's
published spec. Every response carries the header `X-Stand-In: true`.

```bash
uv sync
uv run uvicorn standin.app:app --port 8000   # API docs at http://127.0.0.1:8000/docs
```

Demo login: `demo` / `demo-password` (override with `STANDIN_USERNAME` / `STANDIN_PASSWORD`).
Tokens expire after 10 minutes (`STANDIN_TOKEN_TTL_SECONDS`). `STANDIN_SLOW_CREATE_SECONDS=15`
makes CreateContract create the contract but answer late, to show the "outcome unknown" case.

## Assumptions

Where the spec is silent or unclear, the stand-in takes the safest reading:

- **Response shapes the spec does not define**: SearchItemCategory and SearchObjectConditions
  return `[{code, description}]`; SearchManufacturer returns `[{code, name}]`; SearchItem returns
  `[{itemNo, itemCategoryCode, manufacturerCode, manufacturer, model, retailPrice}]`;
  SearchAddress returns an array of `{street, houseNo, houseNoAddition, zipCode, city, countryCode}`;
  CancelContract returns `{contractNo, status: "cancelled"}`.
- **`itemNo`** is category plus brand (`PHONE-APPLE`), as the spec says. The model is a separate field.
- **Start date in the future** is refused: the spec says it must be the delivery date.
- **Template codes** are checked against the device's category and price band.
- **Tokens** are opaque random strings, not real JWTs. Clients must treat them as opaque anyway.
- **Terms and conditions** (`includeTermsOfConditions`) return a short base64 text, not a real PDF.
- **Phone check**: `+31` and 9 digits, `0` and 9 digits, or `+32` and 8–9 digits.

## Notes on the spec

- The IMEI in the spec's code examples, `353456789012345`, fails the Luhn check, so a real API
  should reject it. The tests use Luhn-valid test IMEIs such as `490154203237518`.
- The spec's example IBAN `NL70ABNA00000000` is too short to be valid. The tests use the
  well-known test IBAN `NL91ABNA0417164300`.
- `model` is at most 20 characters in SearchTemplates but 50 in CreateContract, so the client
  must shorten long model names for SearchTemplates.
