#!/bin/bash
# Save an API key into Skyhop's private test profile (~/.skyhop-test), for tests on this computer.
# Usage: scripts/save-test-key.sh [provider]     The key is typed hidden and never printed.
set -euo pipefail
cd "$(dirname "$0")/.."
SKYHOP_HOME="$HOME/.skyhop-test" .venv/bin/python - "${1:-anthropic}" 3<&0 <<'PY'
import getpass, os, sys
from skyhop import secrets
provider = sys.argv[1]
key = getpass.getpass(f"Paste the {provider} key and press Enter (it stays hidden): ").strip()
if not key:
    sys.exit("Nothing saved.")
secrets.set_key(provider, key)
print("Saved for testing in ~/.skyhop-test. Delete that folder to remove it.")
PY
