#!/usr/bin/env python3
"""Write docs/cli.md from the argparse definitions: `python scripts/gen_cli_docs.py` (v2 V9).

A test fails when docs/cli.md differs from what this script writes, so run it after changing a command.
"""

import os
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
WIDTH = "100"  # argparse wraps to the terminal width: fixed so the file is the same on every machine


def render() -> str:
    os.environ["COLUMNS"] = WIDTH
    from cvtailor.cli import build_parser, walk_parsers
    parser = build_parser()
    parts = ["# cvtailor command reference",
             "",
             "Generated from the command definitions by `scripts/gen_cli_docs.py`; do not edit by hand.",
             "",
             "```text", parser.format_help().rstrip(), "```"]
    for path, sp in walk_parsers(parser):
        parts += ["", f"## cvtailor {' '.join(path)}", "", "```text", sp.format_help().rstrip(), "```"]
    return "\n".join(parts) + "\n"


def main() -> int:
    target = REPO / "docs" / "cli.md"
    target.write_text(render())
    print(f"wrote {target.relative_to(REPO)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
