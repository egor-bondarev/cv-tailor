#!/bin/bash
# Common scaffold: a fake repository root with the stub CLI at .venv/bin/cvtailor and an empty call log.
set -euo pipefail
lib="$(cd "$(dirname "$0")" && pwd)"
mkdir -p .venv/bin prompts .cvtailor-stub
cp "$lib/stub-cvtailor" .venv/bin/cvtailor
chmod +x .venv/bin/cvtailor
printf '[project]\nname = "cv-tailor"\n' > pyproject.toml
: > cvtailor-calls.log
