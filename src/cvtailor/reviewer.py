"""Second-model review of planned edits and of the cover letter, run as an isolated subprocess (DESIGN.md §8).

`second_reviewer` picks the tool (v2 V7): `auto` (Codex if installed), `claude`, `codex`, `antigravity`, `custom`
(the `reviewer_command` as written, answer read as plain text) or `none`. An explicit `reviewer_command` with
`auto` keeps the behaviour of earlier configs.
"""

from __future__ import annotations

import shutil
import subprocess
import tempfile
import time
from dataclasses import dataclass
from typing import Callable

from pydantic import BaseModel

from cvtailor.checks import parse_json_text
from cvtailor.config import Config
from cvtailor.executors import MODEL_FLAGS, PRESETS, Output, build_command, error_tail, invocation, parse_output
from cvtailor.schemas import Review

REVIEWERS = ("auto", "claude", "codex", "antigravity", "custom", "none")
# A review takes 6-12 s (Codex on 32 Opus plans, 2026-12-02); its failures came in short bursts when the tool hung
# or lost its connection, so one retry after a pause helps where a longer timeout would only wait longer.
RETRY_PAUSE_S = 30
_sleep = time.sleep  # tests replace it


@dataclass(frozen=True)
class ReviewerSpec:
    name: str  # executor family, for the same-model warning
    command: list[str]
    output: Output = "text"


def _preset(name: str, model: str | None) -> ReviewerSpec:
    p = PRESETS[name]
    return ReviewerSpec(name, build_command(p.command, model or p.review_model, MODEL_FLAGS[name]), p.output)


def resolve_reviewer(cfg: Config, which: Callable[[str], str | None] = shutil.which) -> ReviewerSpec | None:
    choice = cfg.second_reviewer
    if choice not in REVIEWERS:
        raise ValueError(f"second_reviewer must be one of {REVIEWERS}, not {choice!r}")
    if choice == "none":
        return None
    if choice == "custom" or (choice == "auto" and "reviewer_command" in cfg.model_fields_set):
        if not cfg.reviewer_command:
            return None
        spec = ReviewerSpec(cfg.reviewer_command[0], list(cfg.reviewer_command), "text")
    else:
        spec = _preset("codex" if choice == "auto" else choice, cfg.reviewer_model)
    return spec if which(spec.command[0]) else None


def same_family(cfg: Config, spec: ReviewerSpec | None) -> bool:
    """The reviewer is the model family that wrote the reviewed text (`tailor`, `letter` in scripted runs):
    a model notices its own mistakes less."""
    from cvtailor.ai import WRITING_STEPS
    return spec is not None and spec.name in cfg.ai.families(WRITING_STEPS) - {"custom"}


def run_review(
    spec: ReviewerSpec | list[str] | None, prompt: str, pack: str, op_ids: list[int], timeout_s: int,
    run: Callable = subprocess.run,
) -> tuple[Review | None, str]:
    """Never raises. Runs in an empty temp dir so the reviewer cannot read repository files. A failed call (timeout,
    error exit, unreadable answer) is retried once after `RETRY_PAUSE_S`; a missing command is not."""
    review, status, _ = run_json(spec, prompt, pack, Review, timeout_s, run)
    if review is None:
        return None, status
    wanted = set(op_ids)
    return review.model_copy(update={"verdicts": [v for v in review.verdicts if v.op in wanted]}), status


def run_json(spec: ReviewerSpec | list[str] | None, prompt: str, pack: str, model: type[BaseModel], timeout_s: int,
             run: Callable = subprocess.run) -> tuple[BaseModel | None, str, dict]:
    """One JSON answer of a second-model tool (the reviewer, the eval judge), with one retry. Never raises.
    The third value is the token use the tool reported, summed over both tries (empty when it reported none)."""
    usage: dict = {}
    if not spec:
        return None, "none: not configured", usage
    if isinstance(spec, list):
        spec = ReviewerSpec(spec[0], spec)
    obj, status = _once(spec, prompt, pack, model, timeout_s, run, usage)
    if obj is None and not status.startswith("none: cannot start"):
        _sleep(RETRY_PAUSE_S)
        obj, status = _once(spec, prompt, pack, model, timeout_s, run, usage)
        status += " (after a retry)"
    return obj, status, usage


USAGE_FIELDS = ("input_tokens", "cache_read_tokens", "output_tokens", "cost_usd")


def _add_usage(usage: dict, parsed) -> None:
    for f in USAGE_FIELDS:
        value = getattr(parsed, f)
        if value is not None:
            usage[f] = round(usage.get(f, 0) + value, 6)


def _once(spec: ReviewerSpec, prompt: str, pack: str, model: type[BaseModel], timeout_s: int,
          run: Callable, usage: dict) -> tuple[BaseModel | None, str]:
    command, stdin = invocation(spec.command, prompt + "\n\n" + pack)
    try:
        with tempfile.TemporaryDirectory(prefix="cvtailor-review-") as cwd:
            proc = run(command, input=stdin, capture_output=True, text=True, timeout=timeout_s, cwd=cwd)
    except subprocess.TimeoutExpired:
        return None, f"none: timeout after {timeout_s}s"
    except OSError as exc:
        return None, f"none: cannot start {command[0]} ({exc})"
    if proc.returncode != 0:
        reason = error_tail(proc.stdout or "", proc.stderr or "")
        return None, f"none: {command[0]} exit {proc.returncode}" + (f" ({reason[:120]})" if reason else "")
    out = parse_output(spec.output, proc.stdout or "")
    _add_usage(usage, out)
    if out.error:
        return None, f"none: {command[0]}: {out.error[:120]}"
    obj, errors = parse_json_text(out.text, model)
    if obj is None:
        return None, f"none: unreadable answer ({errors[0].detail})"
    return obj, spec.name
