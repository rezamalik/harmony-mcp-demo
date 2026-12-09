# harmony-mcp-demo

[![CI](https://github.com/rezamalik/harmony-mcp-demo/actions/workflows/ci.yml/badge.svg?branch=develop)](https://github.com/rezamalik/harmony-mcp-demo/actions/workflows/ci.yml)

An MCP server that lets an AI assistant (Claude Desktop) find device insurance cover and create
**test** policies through Harmony's Jubilee API.

You ask in plain language: *"I just bought an iPhone 17 Pro for €1,299. What cover can I get?"*
The assistant looks up the device, shows the plans with premium and excess, checks the IMEI,
IBAN, email and phone, shows a preview of the policy, and creates it only after you say yes.

> This is an independent demo, built from Harmony's public API documentation. It is not made,
> endorsed or run by Harmony. It works against a local **stand-in** with fake data, or against
> Harmony's **test** environment. Production is blocked in code.

## How it fits together

```mermaid
flowchart LR
    U[You] --> CD[Claude Desktop]
    CD -- "MCP over stdio" --> S["MCP server<br/>server.py: 9 tools"]
    S --> C["API client<br/>client.py"]
    C --> R["rules.py<br/>local checks"]
    C --> L[("ledger.db<br/>SQLite")]
    C -- "HTTPS / JSON" --> T{HARMONY_TARGET}
    T -- "standin (default)" --> SI["Stand-in<br/>standin/app.py, fake data"]
    T -- test --> HT["Harmony test API<br/>jubilee-ws.test.harmony.nl"]
    T -. "production" .-> HP["Harmony production<br/>REFUSED in code"]
```

| File | Job |
|---|---|
| `src/harmony_mcp/server.py` | The MCP server and its nine tools |
| `src/harmony_mcp/client.py` | Jubilee API client: login, retries, CreateContract safety |
| `src/harmony_mcp/rules.py` | Local checks of the business rules, before anything is sent |
| `src/harmony_mcp/normalize.py` | Turns the API's varying response shapes into one shape |
| `src/harmony_mcp/ledger.py` | SQLite record of every CreateContract attempt |
| `src/harmony_mcp/models.py` | Pydantic models for the request and responses |
| `src/harmony_mcp/masking.py` | Masks IBAN, email, phone and date of birth in logs |
| `src/harmony_mcp/config.py` | Settings; credentials from the macOS Keychain |
| `standin/` | FastAPI stand-in of the Jubilee API, built from the spec |

## Run it

Needs [uv](https://docs.astral.sh/uv/). It installs Python 3.12 and every dependency.

```bash
uv sync                                       # install
uv run pytest                                 # 160 tests, no network, no secrets
uv run uvicorn standin.app:app --port 8000    # the stand-in; API docs at /docs
```

Stand-in login: `demo` / `demo-password` (`STANDIN_USERNAME`, `STANDIN_PASSWORD`). Tokens expire
after 10 minutes (`STANDIN_TOKEN_TTL_SECONDS`), so the client's re-login can be shown. Every
response carries the header `X-Stand-In: true`.

### Use it from Claude Desktop

1. Start the stand-in (above) and leave it running.
2. Open `~/Library/Application Support/Claude/claude_desktop_config.json`
   (Claude Desktop: Settings > Developer > Edit Config) and add an `mcpServers` entry next to
   the keys already in the file:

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

The server uses the official MCP Python SDK. In SDK version 2, FastMCP was renamed `MCPServer`;
it is the same thing.

### Harmony's test environment

Set `HARMONY_TARGET=test`. The client then reads the username and password from the macOS
Keychain (service `harmony-jubilee-test`), never from files, and never logs them. Add them
yourself in Terminal; it asks for the password, so it is not in your shell history:

```bash
security add-generic-password -s harmony-jubilee-test -a '<your-api-username>' -w
```

| Variable | Default | Meaning |
|---|---|---|
| `HARMONY_TARGET` | `standin` | `standin` or `test`. `production` is refused. |
| `HARMONY_STANDIN_URL` | `http://127.0.0.1:8000/` | Where the stand-in runs |
| `HARMONY_LEDGER_PATH` | `~/.harmony-mcp/ledger.db` | The SQLite ledger |
| `STANDIN_SLOW_CREATE_SECONDS` | `0` | Stand-in creates the contract but answers late |

## Design choices

**No automatic retry of CreateContract.** A timeout does not mean the request failed: Harmony
may have created the policy and the answer got lost. Resending could insure the customer twice.
Search and validation calls change nothing, so those are retried up to 2 times on network errors.

**A ledger, written before sending.** Each CreateContract attempt gets a unique
`externalReference` and a row in SQLite with state `submitting` *before* the request goes out.
Then it becomes `created`, `failed` (refused, or never left the machine) or `outcome_unknown`
(timeout or server error). An unknown outcome stops the flow and asks a person to check with
Harmony. The same reference is never sent twice. No customer data is stored in the ledger.

**One re-login on 401, then stop.** A 401 means the server refused the request before doing
anything, so one resend after a fresh login is safe. A second 401 is an error, not a loop.

**A preview, then a confirmation.** `preview_policy` sends nothing. It runs the local rules,
checks that the plan is really offered for this device and price, and that the condition code
is one the API knows. `create_policy` takes only a `preview_id`, so it sends exactly what the
customer saw, once, and only with `customer_confirmed=true`. The three consents (direct debit,
policy terms, privacy policy) are explicit parameters that default to false.

**Personal data is masked.** IBAN, email, phone and date of birth are masked in every log line:
first by field when a request is logged, then by a filter on the log handler as a safety net.
Logs go to stderr, because stdout carries the MCP protocol.

**Production is blocked.** `HARMONY_TARGET=production` is refused, the production host is refused
in config and again in the client, and the test URL is fixed so an environment variable cannot
redirect it.

**The stand-in does not share code with the client.** It plays Harmony's side, so the tests
compare two independent versions of the rules instead of testing code against itself.

**Unknown response shapes fail loudly.** An unexpected validation answer is never read as
"valid", and a create answer without a contract number is `outcome_unknown`, not success.

## Branching and releases

Gitflow with plain `git` and `gh` commands:

- `main` holds released versions only, each tagged `vX.Y.Z`.
- `develop` is the integration branch and the default branch on GitHub.
- `feature/<name>` branches come from `develop` and return to it by pull request, after CI passes.
- `release/<X.Y.Z>` branches come from `develop`, merge into `main`, and are merged back into `develop`.
- `hotfix/<X.Y.Z>` branches come from `main` and merge into both `main` and `develop`.

Branch protection is not available for private repositories on GitHub's free plan, so these
rules are kept by discipline: no direct pushes to `main` or `develop`, no force-pushes.

Release steps:

```bash
git switch develop && git pull
git switch -c release/0.1.0
uv version 0.1.0          # sets the version in pyproject.toml and uv.lock
# in CHANGELOG.md, move the Unreleased entries under "## [0.1.0] - <date>"
git commit -am "chore: release 0.1.0"
git push -u origin release/0.1.0
gh pr create --base main --title "Release 0.1.0" && gh pr checks --watch
gh pr merge --merge --delete-branch
git switch main && git pull && git tag -a v0.1.0 -m "v0.1.0" && git push origin v0.1.0
gh pr create --base develop --head main --title "Merge 0.1.0 back into develop"
gh pr checks --watch && gh pr merge --merge          # keep main: no --delete-branch
```

## CI

- **`ci.yml`** runs on pushes to `develop`, `feature/**`, `release/**`, `hotfix/**` and on pull
  requests into `develop` and `main`: `uv sync --frozen`, `ruff check`, `ruff format --check`,
  `pytest` with coverage, then `uv build`, uploaded as the `dist` artifact. It runs against the
  in-process stand-in: it never calls Harmony and needs no secrets. Read-only permissions; a new
  push cancels the older run on the same branch.
- **`release.yml`** runs when a `v*` tag is pushed. It reruns `ci.yml` itself, checks the tag
  matches the version in `pyproject.toml`, and creates a GitHub Release with the built files and
  that version's section of `CHANGELOG.md`. Only this job has write permission, through the
  workflow's built-in token.

## Assumptions

Where the spec is silent or unclear, this project takes the safest reading:

- **Response shapes the spec does not define**: SearchItemCategory and SearchObjectConditions
  return `[{code, description}]`; SearchManufacturer returns `[{code, name}]`; SearchItem returns
  `[{itemNo, itemCategoryCode, manufacturerCode, manufacturer, model, retailPrice}]`;
  SearchAddress returns an array of `{street, houseNo, houseNoAddition, zipCode, city, countryCode}`;
  CancelContract returns `{contractNo, status: "cancelled"}`.
- **`itemNo`** is category plus brand (`PHONE-APPLE`), as the spec says. The model is a separate field.
- **Start date in the future** is refused: the spec says it must be the delivery date.
- **Template codes** are checked against the device's category and price band.
- **Tokens** are opaque random strings in the stand-in, not real JWTs. The client treats them as
  opaque either way.
- **Terms and conditions** (`includeTermsOfConditions`) return a short base64 text in the
  stand-in, not a real PDF.
- **List responses** (categories, manufacturers, items, conditions) may in reality come wrapped
  in an object. The client accepts a bare array or `{"<name>": [...]}`, and refuses anything else.
- **A 401 on CreateContract** is treated as "refused before processing", so the client logs in
  again and sends it once more. Timeouts and 5xx answers are never resent.
- **Phone check** (stand-in): `+31` and 9 digits, `0` and 9 digits, or `+32` and 8 or 9 digits.
- **Premiums and excess fees** in the stand-in are made-up numbers, not Harmony's prices.

## Notes on the spec

- The IMEI in the spec's code examples, `353456789012345`, fails the Luhn check, so a real API
  should reject it. The tests use Luhn-valid test IMEIs such as `490154203237518`.
- The spec's example IBAN `NL70ABNA00000000` is too short to be valid. The tests use the
  well-known test IBAN `NL91ABNA0417164300`.
- `model` is at most 20 characters in SearchTemplates but 50 in CreateContract, so the client
  shortens long model names for SearchTemplates.

## Differences found on Harmony's test environment

Not run yet: waiting for test credentials. When they arrive, the end-to-end flow runs once with
`HARMONY_TARGET=test`, and every difference from the spec is listed here, without changing code
to hide it.

## What AI wrote and what I checked

<!-- To be filled in by Reza. -->

## Licence

MIT. See [LICENSE](LICENSE).
