#!/bin/bash
# Builds assets/float.node for both kinds of Mac. Needed only after a change to native/float.m.
set -euo pipefail
cd "$(dirname "$0")/.."
clang -O2 -Wall -Werror -fobjc-arc -fvisibility=hidden -bundle -undefined dynamic_lookup -mmacosx-version-min=12.0 \
  -arch arm64 -arch x86_64 -framework AppKit -framework ApplicationServices native/float.m -o assets/float.node
codesign --force --sign - assets/float.node
