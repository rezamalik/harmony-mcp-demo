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

## Use it from Claude Desktop

1. Start the stand-in in a terminal and leave it running:
   `uv run uvicorn standin.app:app --port 8000`
2. Open Claude Desktop's config file, `~/Library/Application Support/Claude/claude_desktop_config.json`
   (Claude Desktop: Settings > Developer > Edit Config). Add an `mcpServers` entry next to the
   keys already in the file:

   ```json
   "mcpServers": {
     "harmony-jubilee": {
       "command": "/opt/homebrew/bin/uv",
       "args": ["run", "--directory", "/Users/<you>/Repo/harmony-mcp-demo", "harmony-mcp"],
       "env": {
         "HARMONY_TARGET": "standin",
         "HARMONY_STANDIN_URL": "http://127.0.0.1:8000/"
       }
     }
   }
   ```

   Claude Desktop does not use your shell's `PATH`, so `command` is the full path to `uv`
   (`which uv`).
3. Quit and reopen Claude Desktop. The nine tools appear under the tools icon.

### The tools

| Tool | What it does | Changes data? |
|---|---|---|
| `list_device_categories` | Categories that can be insured | No |
| `find_device` | Manufacturers and devices in a category | No |
| `get_cover_options` | Plans for a device and price, with a plain summary each | No |
| `check_device_id` | IMEI for phones, serial number for other devices | No |
| `check_customer_details` | IBAN, email and phone checks | No |
| `lookup_dutch_address` | Street and city from postcode and house number | No |
| `preview_policy` | Builds and checks the full policy, stores it under a `preview_id` | No, sends nothing |
| `create_policy` | Sends a stored preview once, only with `customer_confirmed=true` | Yes |
| `cancel_policy` | Cancels a policy, only with `confirmed=true` | Yes |

The server is built with the official MCP Python SDK. In SDK version 2, FastMCP was renamed
`MCPServer`; it is the same thing.

## Harmony's test environment (optional)

`HARMONY_TARGET` is `standin` (default) or `test`. Production is refused in code.
For `test`, the client reads the username and password from the macOS Keychain, never from
files. Add them yourself in Terminal (it asks for the password, so it is not in your shell history):

```bash
security add-generic-password -s harmony-jubilee-test -a '<your-api-username>' -w
```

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
- **List responses** (categories, manufacturers, items, conditions) may in reality come wrapped
  in an object. The client accepts a bare array or `{"<name>": [...]}`, and refuses anything else.
- **A 401 on CreateContract** is treated as "refused before processing", so the client logs in
  again and sends it once more. Timeouts and 5xx answers are never resent.
- **Phone check**: `+31` and 9 digits, `0` and 9 digits, or `+32` and 8–9 digits.

## Notes on the spec

- The IMEI in the spec's code examples, `353456789012345`, fails the Luhn check, so a real API
  should reject it. The tests use Luhn-valid test IMEIs such as `490154203237518`.
- The spec's example IBAN `NL70ABNA00000000` is too short to be valid. The tests use the
  well-known test IBAN `NL91ABNA0417164300`.
- `model` is at most 20 characters in SearchTemplates but 50 in CreateContract, so the client
  must shorten long model names for SearchTemplates.
