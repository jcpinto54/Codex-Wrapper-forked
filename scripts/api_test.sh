#!/usr/bin/env bash
# Quick smoke tests for the Codex-Wrapper API using curl.
# Usage: bash scripts/api_test.sh [BASE_URL]
#
# Requires: curl, python3 (for JSON formatting)
# The dev server must be running: uvicorn app.main:app --host 0.0.0.0 --port 8000

set -euo pipefail

BASE_URL="${1:-http://localhost:8000}"
# Uncomment if PROXY_API_KEY is configured:
# AUTH_HEADER="-H 'Authorization: Bearer YOUR_KEY'"
AUTH_HEADER=""

section() { printf '\n\033[1;36m=== %s ===\033[0m\n' "$1"; }

section "GET /v1/models"
curl -sf ${AUTH_HEADER} "${BASE_URL}/v1/models" | python3 -m json.tool

section "POST /v1/chat/completions (non-stream)"
curl -sf ${AUTH_HEADER} -X POST "${BASE_URL}/v1/chat/completions" \
  -H "Content-Type: application/json" \
  -d '{
    "model": "gpt-5.3",
    "messages": [{"role":"user","content":"Say hello world"}],
    "stream": false
  }' | python3 -m json.tool || echo "(expected to fail without Codex auth)"

section "POST /v1/chat/completions (stream)"
curl -sfN ${AUTH_HEADER} -X POST "${BASE_URL}/v1/chat/completions" \
  -H "Content-Type: application/json" \
  -d '{
    "model": "gpt-5.3",
    "messages": [{"role":"user","content":"Count 1 to 3"}],
    "stream": true
  }' || echo "(expected to fail without Codex auth)"

section "POST /v1/responses (non-stream)"
curl -sf ${AUTH_HEADER} -X POST "${BASE_URL}/v1/responses" \
  -H "Content-Type: application/json" \
  -d '{
    "model": "gpt-5.3",
    "input": "What is FastAPI?"
  }' | python3 -m json.tool || echo "(expected to fail without Codex auth)"

section "Done"
echo "All smoke tests completed."
