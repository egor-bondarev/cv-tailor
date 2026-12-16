"""The command line documents itself: every command has a description and examples, every argument a help text,
the examples parse, docs/cli.md is current, and the docs name only commands that exist (v2 V9)."""

import argparse
import importlib.util
import re
import shlex
from pathlib import Path

import pytest

from cvtailor.cli import build_parser, walk_parsers

ROOT = Path(__file__).resolve().parents[1]
PARSERS = list(walk_parsers(build_parser()))


def _subparsers(parser):
    return next((a for a in parser._actions if isinstance(a, argparse._SubParsersAction)), None)


def _examples(parser):
    """The commands in the epilog's `examples:` block (up to a blank line)."""
    block = (parser.epilog or "").partition("examples:\n")[2].split("\n\n")[0]
    return [line.split("cvtailor ", 1)[1] for line in block.splitlines() if "cvtailor " in line]


@pytest.mark.parametrize("path, parser", PARSERS, ids=[" ".join(p) for p, _ in PARSERS])
def test_every_command_is_documented(path, parser):
    assert parser.description, f"cvtailor {' '.join(path)} has no description"
    if _subparsers(parser) is None:  # a leaf command; a group lists its subcommands instead
        assert _examples(parser), f"cvtailor {' '.join(path)} has no examples"
    for action in parser._actions:
        if not isinstance(action, argparse._SubParsersAction):
            assert action.help, f"cvtailor {' '.join(path)}: {action.dest} has no help"


def test_examples_parse():
    parser = build_parser()
    for path, sp in PARSERS:
        for example in _examples(sp):
            args = shlex.split(example)
            assert args[:len(path)] == list(path), f"example of {' '.join(path)} runs another command: {example}"
            try:
                parser.parse_args(args)
            except SystemExit:
                pytest.fail(f"example does not parse: cvtailor {example}")


def test_top_level_help_lists_commands_in_order():
    from cvtailor.cli import COMMAND_ORDER
    listed = [a.dest for a in _subparsers(build_parser())._choices_actions]
    assert listed == list(COMMAND_ORDER)


def test_cli_docs_are_current():
    spec = importlib.util.spec_from_file_location("gen_cli_docs", ROOT / "scripts" / "gen_cli_docs.py")
    gen = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(gen)
    assert (ROOT / "docs" / "cli.md").read_text() == gen.render(), \
        "docs/cli.md is out of date: run python scripts/gen_cli_docs.py"


def _known_command(words):
    """True when the words start with a command; once a command takes arguments, the rest may be arguments."""
    parser = build_parser()
    for i, word in enumerate(words):
        sub = _subparsers(parser)
        if sub is None:
            return True
        if word not in sub.choices:
            takes_args = any(not a.option_strings and a is not sub for a in parser._actions)
            return i > 0 and takes_args
        parser = sub.choices[word]
    return True


@pytest.mark.parametrize("doc", [
    "README.md", "AGENTS.md", "docs/setup.md", "docs/usage.md", "docs/eval.md", "docs/architecture.md"])
def test_docs_name_only_existing_commands(doc):
    text = (ROOT / doc).read_text()
    mentions = re.findall(r"cvtailor((?: [a-z][a-z-]*)+)(?=[\s`'\"),.;:]|$)", text)
    assert mentions
    unknown = sorted({m.strip() for m in mentions if not _known_command(m.split())})
    assert not unknown, f"{doc} names commands that do not exist: {unknown}"


def test_docs_check_catches_a_typo():
    assert _known_command(["facts", "review"]) and _known_command(["setup"]) and _known_command(["run"])
    assert not _known_command(["facts", "verfy"]) and not _known_command(["deploy"])
