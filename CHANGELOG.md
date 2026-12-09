# Changelog

All notable changes to this project. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and versions follow
[Semantic Versioning](https://semver.org/).

## [Unreleased]

### Added

- Hosting on Azure West Europe (`infra/`, Terraform): the stand-in on one small VM behind HTTPS
  (Caddy, Let's Encrypt), SSH from one IP only, nightly shutdown and a monthly budget alert.
  Written, validated and planned; not deployed, because Azure had no capacity for this new
  subscription (see the README).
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
