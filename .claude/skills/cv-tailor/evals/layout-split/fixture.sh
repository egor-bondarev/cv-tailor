#!/bin/bash
set -euo pipefail
bash "$(dirname "$0")/../_lib/setup.sh"
cat > .cvtailor-stub/final.out <<'OUT'
{"action": "say", "step": "final", "text": "Final check OK. Edits: 3 accepted, 0 edited, 0 rejected. Layout: Senior SDET (Acme) is split across pages 1-2; run `cvtailor final --fix-layout` to move it to the next page. PDF not exported: a role is split across pages. Run `cvtailor final --fix-layout` to move it and export, or `cvtailor final --keep-layout` to export as it is."}
OUT
