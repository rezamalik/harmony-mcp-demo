#!/usr/bin/env bash
# Smoke test for any running stand-in: the health check, then the full end-to-end flow
# (categories -> cover -> checks -> preview -> create -> cancel) through the MCP server.
#
#   scripts/smoke.sh http://127.0.0.1:8000
#   scripts/smoke.sh https://harmony-demo-xxxxxx.westeurope.cloudapp.azure.com
#
# A hosted (non-local) stand-in must use HTTPS. Its login is read from the macOS Keychain,
# service harmony-standin-hosted (see infra/ and the README). Production stays blocked.
set -euo pipefail

url="${1:?usage: scripts/smoke.sh <stand-in URL>}"
url="${url%/}"

echo "1. Health check: $url/health"
curl --fail --silent --show-error --max-time 10 "$url/health"
echo

echo "2. End-to-end flow through the MCP server"
cd "$(dirname "$0")/.."
HARMONY_LIVE=1 HARMONY_TARGET=standin HARMONY_STANDIN_URL="$url/" \
  uv run pytest tests/test_live.py -v -s --no-header -p no:cacheprovider
