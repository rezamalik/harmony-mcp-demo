# Changelog

All notable changes to this project. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and versions follow
[Semantic Versioning](https://semver.org/).

## [Unreleased]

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
