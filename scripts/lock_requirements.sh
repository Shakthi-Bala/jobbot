#!/bin/sh
# Run with Python 3.12 and pip-tools installed. Reuse existing pins unless asked to upgrade.
set -eu
cd "$(dirname "$0")/.."
export CUSTOM_COMPILE_COMMAND='sh scripts/lock_requirements.sh'
python -m piptools compile --generate-hashes --reuse-hashes --allow-unsafe --strip-extras \
  --no-emit-index-url --no-emit-trusted-host --quiet "$@" \
  -o requirements.lock requirements.txt requirements-dev.txt
