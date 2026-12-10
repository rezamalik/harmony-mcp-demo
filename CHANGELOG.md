# Changelog

All notable changes to this project. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and versions follow
[Semantic Versioning](https://semver.org/).

## [Unreleased]

## [0.3.1] - 2026-12-11

Fixes from a code review on 11 Dec.

### Fixed

- No second policy after an unknown outcome: `create_policy` now refuses while an earlier
  CreateContract on the same target has an unknown outcome. Before, a new preview (with a new
  reference) could create a second policy. A person closes the attempt after checking it with
  Harmony: `uv run python -m harmony_mcp.ledger list` / `resolve`.
- API error text is masked (IBAN, email, phone) and cut to 300 characters before the assistant
  sees it, and is no longer stored in the ledger (only the HTTP status). It could have echoed
  customer data, against the README's "no customer data in the ledger".
- `cancel_policy`: a timeout or server error is now an unknown outcome (it was a "start the
  stand-in" message), and an answer without status `cancelled` is no longer reported as
  cancelled.
- The IBAN page refuses a form posted from another site (`Sec-Fetch-Site`, `Origin`).
- README: "the same reference is never sent twice" was wrong; the client resends once after a
  401. The text now says so.

## [0.3.0] - 2026-12-10

### Added

- The IBAN form: `check_customer_details` and `preview_policy` no longer need the IBAN from the
  assistant. The server asks the customer for it in a form shown by the app (MCP form
  elicitation, via the SDK's resolvers, so it works on both the 2025-11-25 and 2026-07-28
  protocol). Tool results show the IBAN masked. Claude Desktop refused to put even a test IBAN
  into a tool call; now it never has to.
- The IBAN page, for apps without forms (Claude Desktop declares no elicitation support): the
  tool returns a one-time link to a page on 127.0.0.1 where the customer enters the IBAN, and
  the next call picks it up. Random 128-bit code, single use, 15-minute expiry, `Host` header
  check. A normal tool result, not an error.

### Changed

- The policy preview shows the IBAN masked (`NL91**********4300`), also when the assistant
  passed it.
- The MCP server's instructions now say what the data is, per target: the stand-in is a fake
  API on made-up data that never contacts a bank, and Harmony's test environment takes
  fictitious test data only. Claude Desktop had refused to pass the example IBAN on, because
  nothing told it the details were test data.

## [0.2.0] - 2026-12-09

### Added

- Hosting on Azure Container Apps (`infra-containerapps/`, Terraform): the stand-in as one
  always-on container app (0.25 vCPU, 0.5 GiB) with Azure-managed HTTPS, the generated login as
  Container App secrets, health probes and a €10 monthly budget alert. Deployed in Sweden
  Central, because West Europe refused new customers for this subscription.
- A landing page at `/` on the stand-in: what it is, links to `/docs`, `/health` and the
  repository. No login needed.
- Hosting on one VM in Azure (`infra/`, Terraform): the stand-in behind Caddy and Let's Encrypt,
  SSH from one IP only, nightly shutdown and a monthly budget alert. Written, validated and
  planned; not deployed, because Azure had no VM capacity for this new subscription. Kept for
  when the quota is approved.
- `Dockerfile` for the stand-in, and a CI job that builds it, checks `/health` and pushes it to
  GitHub Container Registry (`edge` from `develop`; version and `latest` from releases).
- `/health` endpoint on the stand-in.
- `scripts/smoke.sh`: health check and the end-to-end flow against any running stand-in.
- Azure Automation runbook that starts the VM on Friday 11 December 2026 at 08:00 Amsterdam
  time, with a managed identity that may only read and start that VM.

### Changed

- A stand-in on another host than this Mac must use HTTPS, and its login comes from the
  Keychain (service `harmony-standin-hosted`).

## [0.1.0] - 2026-12-09

### Added

- Stand-in of the Jubilee API (STAND-IN, not Harmony), built from Harmony's published spec,
  with all 14 endpoints, the business rules and the documented quirks.
- Async Jubilee API client: token caching with one re-login, 10-second timeouts, retries for
  search and validation only, and no automatic retry of CreateContract.
- SQLite ledger that records each CreateContract attempt before it is sent.
- Local business-rule checks, response normalisation and masking of personal data in logs.
- MCP server for Claude Desktop with nine tools, including a preview step and explicit
  confirmation before a policy is created or cancelled.
- CI (lint, format check, tests with coverage, package build) and a release workflow.
