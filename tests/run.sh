#!/usr/bin/env bash
set -euo pipefail
ROOT=$(CDPATH='' cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)
cd "$ROOT"
shellcheck -x androidctl lib/*.sh tests/test_bash.sh
python3 -m unittest discover -s tests -v
bash tests/test_bash.sh
echo "all tests ok"
