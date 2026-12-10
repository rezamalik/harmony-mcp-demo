# harmony-mcp-demo

[![CI](https://github.com/rezamalik/harmony-mcp-demo/actions/workflows/ci.yml/badge.svg?branch=develop)](https://github.com/rezamalik/harmony-mcp-demo/actions/workflows/ci.yml)

An MCP server that lets an AI assistant (Claude Desktop) find device insurance cover and create
**test** policies through Harmony's Jubilee API.

You ask in plain language: *"I just bought an iPhone 17 Pro for €1,299. What cover can I get?"*
The assistant looks up the device, shows the plans with premium and excess, checks the IMEI,
IBAN, email and phone, shows a preview of the policy, and creates it only after you say yes.
You type the IBAN into a small form the app shows, or on a one-time page in your browser if the
app has no forms (Claude Desktop); the assistant only ever sees its last 4 characters.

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
    T -- "standin (default)" --> SI["Stand-in on this Mac<br/>standin/app.py, fake data"]
    T -- "standin + HARMONY_STANDIN_URL" --> AZ
    subgraph AZ ["Azure Container Apps, Sweden Central"]
        IN["HTTPS ingress<br/>Azure-managed certificate"] --> SC["Stand-in container<br/>from ghcr.io, pinned"]
    end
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
| `src/harmony_mcp/bank_account.py` | Asks the customer for the IBAN (form or link), so the assistant never handles it |
| `src/harmony_mcp/iban_page.py` | The one-time IBAN page on 127.0.0.1, for apps without forms |
| `src/harmony_mcp/masking.py` | Masks IBAN, email, phone and date of birth in logs |
| `src/harmony_mcp/config.py` | Settings; credentials from the macOS Keychain |
| `standin/` | FastAPI stand-in of the Jubilee API, built from the spec |
| `Dockerfile` | The stand-in as a container image (stand-in only, non-root) |
| `infra-containerapps/` | Terraform: the stand-in on Azure Container Apps (deployed) |
| `infra/` | Terraform: the stand-in on one small VM, behind HTTPS (planned, kept for when quota is approved) |
| `scripts/smoke.sh` | Health check plus the end-to-end flow against any running stand-in |

## Run it

Needs [uv](https://docs.astral.sh/uv/). It installs Python 3.12 and every dependency.

```bash
uv sync                                       # install
uv run pytest                                 # 211 tests, no network, no secrets
uv run uvicorn standin.app:app --port 8000    # the stand-in; API docs at /docs
```

The page at `/` says what the stand-in is and links to `/docs`, `/health` and this repository;
it needs no login. Stand-in login: `demo` / `demo-password` (`STANDIN_USERNAME`, `STANDIN_PASSWORD`). Tokens expire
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
| `check_customer_details` | IBAN (asked in a form or on a page), email and phone checks | No |
| `lookup_dutch_address` | Street and city from postcode and house number | No |
| `preview_policy` | Builds and checks the full policy, stores it under a `preview_id` | No, sends nothing |
| `create_policy` | Sends a stored preview once, only with `customer_confirmed=true` | Yes |
| `cancel_policy` | Cancels a policy, only with `confirmed=true` | Yes |

The server uses the official MCP Python SDK. In SDK version 2, FastMCP was renamed `MCPServer`;
it is the same thing.

#### Entering the IBAN

`check_customer_details` and `preview_policy` take no IBAN from the assistant. The customer
enters it themselves, and the tools return it masked (`NL91**********4300`). `preview_policy`
reuses the IBAN from `check_customer_details`, so the customer enters it once. An invalid
IBAN is not kept.

How the customer enters it depends on the app:

| App | How |
|---|---|
| Supports MCP forms (*elicitation*), e.g. the MCP Inspector | A form pops up in the app |
| No form support, e.g. Claude Desktop (December 2026) | The tool returns a one-time link to a page on your own computer (`http://127.0.0.1:<port>/iban/<code>`). Open it, enter the IBAN, then tell the assistant you are done |

The page listens on 127.0.0.1 only. Each link has a random 128-bit code, works once and expires
after 15 minutes; requests with another `Host` header are refused (DNS rebinding), and so is
a form posted from another site (`Sec-Fetch-Site` and `Origin`), even one that knows the link.
The page never shows the IBAN back in full, and nothing about it is logged. It does not protect
against malware running as the same user, which could read the link anyway.

- To see what an app supports, look for `Client elicitation capability` in the server log
  (Claude Desktop: `~/Library/Logs/Claude/mcp-server-harmony-jubilee.log`). `None` means no
  form support, so the link is used.
- The `iban` parameter still exists for clients without a form, such as the MCP Inspector and
  `scripts/smoke.sh`. Results show it masked there too.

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
| `HARMONY_STANDIN_URL` | `http://127.0.0.1:8000/` | Where the stand-in runs. Any host other than this Mac must be `https://`, and its login then comes from the Keychain (service `harmony-standin-hosted`) |
| `HARMONY_LEDGER_PATH` | `~/.harmony-mcp/ledger.db` | The SQLite ledger |
| `STANDIN_SLOW_CREATE_SECONDS` | `0` | Stand-in creates the contract but answers late |

## Hosting on Azure Container Apps (deployed)

The stand-in also runs in Azure, so the demo does not depend on a laptop process. The MCP server
stays on the Mac (stdio, Claude Desktop) and points at the local or the hosted stand-in with
`HARMONY_STANDIN_URL`. Production stays blocked either way.

**Live until the teardown after Friday 11 December 2026:**
`https://ca-harmony-standin.icystone-bc1d781f.swedencentral.azurecontainerapps.io/`
(health check at `/health`). Every API call needs the generated login; the page at `/` and
`/health` do not.

**What runs there:** one container app (0.25 vCPU, 0.5 GiB) in a Container Apps environment on
the consumption plan. Always exactly one replica (min 1, max 1): no cold start in the demo, and
the stand-in keeps its in-memory policies between calls. Azure terminates HTTPS with a managed
certificate and redirects HTTP to HTTPS. Liveness and readiness probes use `/health`. No VM,
network or certificate to look after, and no Log Analytics workspace (the console log stream is
enough for a demo).

**Why Sweden Central and not West Europe:** Harmony's own API runs in West Europe (Amsterdam),
so that was the first choice. On 9 December 2026 Azure refused it for this new subscription:
`RequestDisallowedByAzure: The selected region is currently not accepting new customers`. The
few resources created before the refusal were removed with `terraform destroy`, and the same
plan was applied in Sweden Central, which accepted it. The extra distance adds a few
milliseconds, which does not matter for a demo.

| File | What it does |
|---|---|
| `infra-containerapps/versions.tf` | Terraform and provider versions (`azurerm` 5.x, `random`); Azure CLI login; local state |
| `infra-containerapps/variables.tf` | Inputs: subscription, budget email, region, image (must be a version tag or a digest, not `edge` or `latest`) |
| `infra-containerapps/main.tf` | Resource group, Container Apps environment, the container app with its secrets, ingress and probes, the generated login |
| `infra-containerapps/cost.tf` | €10 monthly budget on the resource group, with an email at 80% |
| `infra-containerapps/outputs.tf` | HTTPS URL, health URL, Keychain and restart commands, the login (sensitive) |

All resources sit in `rg-harmony-demo-aca`, tagged `project=harmony-mcp-demo`, `owner=reza`,
`delete-after=2026-12-12`.

**Costs** (Azure list prices, consumption plan): about $0.000003 per vCPU-second while idle
($0.000024 while busy) and $0.000003 per GiB-second. Each subscription gets 180,000
vCPU-seconds, 360,000 GiB-seconds and 2 million requests free every month, which covers this
size running day and night for about 8 days. So **about €0 until the teardown**; a full month
mostly idle would be about €4, and busy all month about €14. The environment itself is free:
it only has the serverless "Consumption" workload profile, no Dedicated profile.

### Deploy

```bash
cd infra-containerapps
cp terraform.tfvars.example terraform.tfvars   # fill in: subscription, email
terraform init
terraform plan -out tfplan                     # read it
terraform apply tfplan                         # the environment takes 5 to 15 minutes
```

Once, before the first plan: `az provider register -n Microsoft.App` (Terraform is told not to
register providers itself).

The app pulls the image without credentials, so the GitHub package `harmony-mcp-demo-standin`
must be public. It contains only the stand-in and fake data. The image is pinned to a version
tag (`:0.2.0`), so a new push to `edge` cannot change what runs.

The hosted stand-in has a generated login, stored as two Container App secrets, not the local
demo one. Put it in your Keychain yourself. Copy and paste this as **one** line, so that nothing
else lands on the clipboard before the prompt; then paste the password at both prompts:

```bash
terraform -chdir=infra-containerapps output -raw standin_password | pbcopy; security add-generic-password -s harmony-standin-hosted -a "$(terraform -chdir=infra-containerapps output -raw standin_username)" -U -w
pbcopy </dev/null   # clear the clipboard afterwards
```

Then test it end to end, and point Claude Desktop at it by changing `HARMONY_STANDIN_URL` in
`claude_desktop_config.json` to the `standin_url` output:

```bash
scripts/smoke.sh "$(terraform -chdir=infra-containerapps output -raw standin_url)"
```

The login also sits in the local `terraform.tfstate`, in plain text. That is why the state file
and `terraform.tfvars` are git-ignored. A real set-up keeps state in an Azure Storage account
(with locking and encryption at rest), not on a laptop.

### Restart

```bash
terraform -chdir=infra-containerapps output -raw restart_command | sh
```

Tested on 9 December 2026: the restart started a new replica next to the old one and switched
over once the new one passed its readiness probe, so `/health` answered 200 throughout. The
smoke test passed before and after. Same URL and same login afterwards; contracts created in the
stand-in are not kept (it keeps them in memory, like a test environment that is reset).

### Tear down

After the interview, remove everything (app, environment, budget, resource group):

```bash
terraform -chdir=infra-containerapps destroy
```

## Alternative: one VM (planned, kept for when quota is approved)

`infra/` is the first design: the stand-in on one small VM with Caddy for HTTPS, a nightly
shutdown and an Azure Automation runbook that starts the VM before the demo. It is kept for a
set-up that needs a VM (for example a fixed IP address), and for when Azure grants the quota.

> **Status: not deployed. Azure did not have capacity for this new subscription.**
>
> What was done: the Terraform below is written, passes `terraform validate`, and
> `terraform plan` was run against the real subscription (19 resources, reviewed).
>
> What Azure refused, on 9 December 2026:
>
> 1. **West Europe**: `terraform apply` failed on the network resources with
>    `RequestDisallowedByAzure: The selected region is currently not accepting new customers`.
>    That is a capacity restriction for new subscriptions, not a quota or code problem. The
>    VM-size quota there had been granted automatically.
> 2. **North Europe**, West Europe's paired region: the network would be accepted (checked with
>    Azure's deployment validation, which creates nothing), but the VM-size quota request was
>    not granted automatically ("contact support"), and the size is not offered to this
>    subscription there.
> 3. **Sweden Central**: the quota request was not granted automatically either.
>
> The few free resources the failed apply had created were removed with `terraform destroy`.
> To deploy later: ask Azure support for Basv2 quota (or West Europe access) for the
> subscription, then follow "Deploy" below. Container Apps needs no VM quota, which is why it
> was used instead.

**Why Azure West Europe:** Harmony's own Jubilee API and documentation site run on Microsoft
Azure in Amsterdam (West Europe). The stand-in runs in the same cloud and region.

**What runs there:** one small Linux VM (`Standard_B2ats_v2`: 2 vCPU, 1 GB, Ubuntu 24.04 LTS)
with two containers: the stand-in image from GitHub Container Registry, and Caddy, which gets a
Let's Encrypt certificate for the VM's `*.westeurope.cloudapp.azure.com` name and is the only
thing listening on the internet. SSH is open to one IP address only, with key login only.

| File | What it does |
|---|---|
| `infra/versions.tf` | Terraform and provider versions (`azurerm` 5.x, `random`); Azure CLI login; local state |
| `infra/variables.tf` | Inputs: subscription, your IP for SSH, budget email, region, VM size, image |
| `infra/main.tf` | Resource group, VNet and subnet, firewall rules (443, 80, SSH from one IP), static public IP with DNS name, network card |
| `infra/vm.tf` | The VM (SSH key only, Trusted Launch, Standard SSD) and the generated stand-in login |
| `infra/cloud-init.yaml.tftpl` | First boot: Docker and Compose, automatic security updates, the two containers |
| `infra/cost.tf` | Shutdown every night at 23:00 Amsterdam time; €10 monthly budget with an email at 80% |
| `infra/automation.tf` | Azure Automation: starts the VM once, Friday 11 December 2026 at 08:00 Amsterdam time |
| `infra/start-vm.ps1.tftpl` | The runbook: starts the VM through the Azure REST API and waits until it runs |
| `infra/outputs.tf` | HTTPS URL, SSH command, and the stand-in login (sensitive) |

All resources sit in `rg-harmony-demo-weu`, tagged `project=harmony-mcp-demo`, `owner=reza`,
`delete-after=2026-12-12`.

**Costs** (Azure retail prices, West Europe, December 2026): the VM €0.0098 an hour (about €7 a
month), the Standard SSD about €2.20 a month, the static IP €0.0046 an hour (about €3.40 a month).
About €12.70 a month if it runs all the time; **about €3 for one week**. The Automation
account is free up to 500 job minutes a month; the start takes about 2. The nightly shutdown
lowers the VM part. A stopped (deallocated) VM still costs money for its disk and IP address.

### Deploy the VM

```bash
cd infra
cp terraform.tfvars.example terraform.tfvars   # fill in: subscription, your IP, email
terraform init
terraform plan -out tfplan                     # read it
terraform apply tfplan
```

The VM pulls the image without credentials, so the GitHub package
`harmony-mcp-demo-standin` must be public (GitHub: Packages, Package settings, Change
visibility). It contains only the stand-in and fake data.

The hosted stand-in has a generated login, not the local demo one. Put it in your Keychain
yourself. The first command copies the password to the clipboard without showing it; the second
asks for the password, so paste it there:

```bash
terraform -chdir=infra output -raw standin_password | pbcopy
security add-generic-password -s harmony-standin-hosted -a "$(terraform -chdir=infra output -raw standin_username)" -w
```

Then test it end to end, and point Claude Desktop at it by changing `HARMONY_STANDIN_URL` in
`claude_desktop_config.json` to the `standin_url` output:

```bash
scripts/smoke.sh "$(terraform -chdir=infra output -raw standin_url)"
```

The login also sits in the local `terraform.tfstate`, in plain text. That is why the state file
and `terraform.tfvars` are git-ignored. A real set-up keeps state in an Azure Storage account
(with locking and encryption at rest), not on a laptop.

### Stop and start the VM

The VM shuts down every night at 23:00 Amsterdam time. On Friday 11 December 2026 at 08:00 an
Azure Automation runbook starts it again, before the 09:30 interview. The runbook runs as the
Automation account's managed identity, which has a custom role that can only read and start
this one VM: it cannot stop, change or delete anything, and there are no keys to store.

To start it by hand at any other time:

```bash
az vm start -g rg-harmony-demo-weu -n vm-harmony-demo-weu
```

What a stop and start must keep working, without anyone logging in:

- **Same address and name**: the public IP is static, so the `cloudapp.azure.com` name and the
  URL in Claude Desktop do not change.
- **The containers come back by themselves**: Docker starts at boot, and both containers have
  `restart: unless-stopped`.
- **Same HTTPS certificate**: Caddy keeps it in a Docker volume on the disk, so a restart does not
  ask Let's Encrypt for a new one.
- **Same login**: the generated stand-in login is in a file on the disk, so the Keychain entry
  stays valid.
- **Not kept**: contracts created in the stand-in (it keeps them in memory, like a test
  environment that is reset).

Not tested on Azure, because nothing was deployed (see "Status" above). The test to run after a
deploy: stop the VM (`az vm deallocate`), start it with the runbook
(`terraform -chdir=infra output -raw runbook_start_command`), then run `scripts/smoke.sh` again.

### Tear down the VM

Remove everything (VM, disk, IP, network, budget):

```bash
terraform -chdir=infra destroy
```

Only stopping the VM is not enough: the disk and the IP address keep costing money.

### Next steps in a real set-up

- **Remote state** in an Azure Storage account with locking, instead of a local file.
- **Deploy from GitHub Actions with OpenID Connect**: Azure trusts the workflow's identity
  directly, so no Azure secret is stored in GitHub.
- **Azure Monitor** alerts on the health check and on errors, not only a budget alert.
- **Key Vault** for the stand-in login, instead of passing it through cloud-init.
- **Start and stop schedules** for working hours (Automation or Azure Functions), instead of one
  fixed start for one morning.
- **Scale to zero** on Container Apps (min replicas 0) when a few seconds of cold start is fine.

## Design choices

**No automatic retry of CreateContract.** A timeout does not mean the request failed: Harmony
may have created the policy and the answer got lost. Resending could insure the customer twice.
Search and validation calls change nothing, so those are retried up to 2 times on network errors.

**A ledger, written before sending.** Each CreateContract attempt gets a unique
`externalReference` and a row in SQLite with state `submitting` *before* the request goes out.
Then it becomes `created`, `failed` (refused, or never left the machine) or `outcome_unknown`
(timeout or server error). An unknown outcome stops the flow and asks a person to check with
Harmony. A reference is never reused for a new attempt (the one resend is after a 401, below).

**No second policy while an outcome is unknown.** A new preview gets a new reference, so the
per-reference check alone would not stop the assistant from previewing again and creating a
second policy after a timeout. So `create_policy` refuses while any attempt on the same target
is unresolved, until a person has checked it with Harmony and closed it:

```bash
uv run python -m harmony_mcp.ledger list
uv run python -m harmony_mcp.ledger resolve <reference> created <contract number>
uv run python -m harmony_mcp.ledger resolve <reference> failed
```

No customer data is stored in the ledger: only references, codes, states and notes such as
`refused: HTTP 400`, never the API's error text.

**Cancellation is not assumed.** `cancel_policy` is not retried either. A timeout or server error
is reported as an unknown outcome, and only an answer with status `cancelled` counts as success.

**The API's words are data, not instructions.** Error text from the API is masked (IBAN, email,
phone) and cut to 300 characters before the assistant sees it, because a real API could echo
customer data back or return text that tries to steer the assistant.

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

**The IBAN never goes through the assistant.** The customer enters it in a form the app shows
(MCP form elicitation) or, in apps without forms, on a one-time page on their own computer.
Every tool result masks it. The page is the idea of MCP's URL mode, done by the server itself
because Claude Desktop supports neither mode yet. This uses the SDK's resolvers, which
follow the protocol version: a mid-call `elicitation/create` request up to 2025-11-25, and an
`InputRequiredResult` plus retry from 2026-07-28 (the answer then travels in a `requestState`
the SDK encrypts with a key only this process holds). Both are tested.

One caveat. The MCP spec says servers must not use form mode for "passwords, API keys, access
tokens, or payment credentials", and must use URL mode for those. An IBAN is not a credential:
on its own it cannot authorise a payment. But a strict reading could count it as payment data,
and in form mode the value does pass through the app (just not the model). For production I
would use URL mode: the app opens a page hosted by Harmony, the customer enters the IBAN there,
and the MCP server only ever handles a reference to the stored bank account.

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

`main` and `develop` are protected on GitHub (since the repository went public on 9 December
2026; before that, GitHub's free plan offered no protection for private repositories and the
rules were kept by discipline). Both branches need a pull request with the CI checks `test` and
`image` passing on an up-to-date branch. Force-pushes and deletion are blocked, and the rules
apply to admins too. No approving review is required: GitHub does not let you approve your own
pull request, and this is a one-person project.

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
- **The `image` job in `ci.yml`** builds the stand-in's container image on every run, starts it
  and checks `/health`. After the tests pass it pushes the image to GitHub Container Registry as
  `ghcr.io/rezamalik/harmony-mcp-demo-standin`: from `develop` as `edge`, from `main` and version
  tags as the version and `latest`. Only this job may write packages, with the workflow's
  built-in token.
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
- **The `edge` image from `develop`**: the plan pushes images only from `main` and version tags,
  but the hosted stand-in has to be tested before it is released. So `develop` also pushes, under
  the separate tag `edge`; `latest` and version tags still come only from releases.
- **A hosted stand-in must use HTTPS** and reads its login from the Keychain, because that login
  is a generated password, not the public demo one. Only a stand-in on this Mac may use plain HTTP.
- **Azure set-up**: the subscription had no quota for the `Basv2` VM family. 2 vCPUs were
  requested and granted automatically in West Europe, but that region then refused new
  resources for this subscription (see "Alternative: one VM"). The VM size is not offered in zones 2 and 3 for this
  subscription, so the VM is not pinned to a zone. The resource providers (Compute, Network,
  DevTestLab, Automation) were registered once by hand, and Terraform is told not to register any.
- **The automatic start** is one fixed time (Friday 11 December 2026, 08:00 Amsterdam), not a
  daily schedule: the demo needs the VM on that one morning, and a daily start would cost money
  every day. The runbook calls the Azure REST API with the managed identity instead of using the
  Az PowerShell modules, so it does not depend on module versions in the Automation sandbox.
- **Container Apps instead of the VM**: Container Apps needs no VM-family quota, so it worked
  where the VM could not. The image is pinned to a version tag rather than `edge`; the first
  deploy used the digest of the `edge` image, because no version tag existed until release
  0.2.0. Azure now creates every environment with workload profiles and adds the serverless
  "Consumption" profile; Terraform declares it so a later plan shows no changes.
- **The budget** is in the subscription's billing currency; it only sends an email, it does not
  stop anything.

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
