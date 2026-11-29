"""Scripted AI steps: call a model as an isolated subprocess (v2 V1).

Each call gets only the step prompt and the step input (plus the previous answer on a retry), runs in an
empty temp dir (with no file access where the tool allows it, see executors.py), and writes the model's answer to the step's output file. Python then
validates it exactly as it validates an answer written by a chat agent.
"""

from __future__ import annotations

import re
import subprocess
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable, Literal

from pydantic import BaseModel, model_validator

from cvtailor.executors import (
    MODEL_FLAGS, PRESETS, SYSTEM_PROMPT, Output, build_command, error_tail, invocation, parse_output,
)

__all__ = ["SYSTEM_PROMPT", "AiSettings", "CallRecord", "call_model"]


AI_STEPS = ("extract", "route", "analyze", "tailor", "letter")
WRITING_STEPS = ("tailor", "letter")  # the steps whose text the second model reviews
Executor = Literal["claude", "codex", "antigravity", "custom"]


class AiSettings(BaseModel):
    """Which command-line tool runs the AI steps (v2 V1, V7). Presets: claude, codex, antigravity; custom needs
    `command`. `executors` runs single steps with another preset, e.g. {extract: codex}."""

    executor: Executor = "claude"
    executors: dict[str, Literal["claude", "codex", "antigravity"]] = {}  # per step, overrides `executor`
    command: list[str] | None = None  # for `executor`; `{model}` / `{model_args}` are filled per step
    output: Output | None = None  # how to read the answer; default: the preset's, `text` for custom
    models: dict[str, str] | None = None  # model per step; default: the preset's (none: the tool's own default)
    default_model: str | None = None
    timeout_s: int = 240
    max_run_seconds: int = 240

    @model_validator(mode="after")
    def _check(self):
        if self.executor == "custom" and not self.command:
            raise ValueError("ai.executor custom needs ai.command")
        unknown = set(self.executors) - set(AI_STEPS)
        if unknown:
            raise ValueError(f"ai.executors: unknown steps {sorted(unknown)}; steps: {list(AI_STEPS)}")
        return self

    def executor_for(self, step: str) -> str:
        return self.executors.get(step, self.executor)

    def families(self, steps=AI_STEPS) -> set[str]:
        return {self.executor_for(s) for s in steps}

    def _own(self, step: str) -> bool:
        """The step runs with `executor`, so `command` and `output` apply to it."""
        return step not in self.executors or self.executors[step] == self.executor

    def model_for(self, step: str) -> str | None:
        preset = PRESETS.get(self.executor_for(step))
        models = self.models if self.models is not None else (preset.models if preset else {})
        return models.get(step) or self.default_model or models.get("*")

    def _template(self, step: str) -> list[str]:
        name = self.executor_for(step)
        if self._own(step) and self.command:
            return self.command
        return PRESETS[name].command if name in PRESETS else []

    def command_for(self, step: str) -> list[str]:
        name = self.executor_for(step)
        return build_command(self._template(step), self.model_for(step), MODEL_FLAGS.get(name, "--model"))

    def output_kind(self, step: str = "extract") -> Output:
        if self._own(step) and self.output:
            return self.output
        preset = PRESETS.get(self.executor_for(step))
        return preset.output if preset else "text"

    def passes_system_prompt(self, step: str = "extract") -> bool:
        """The command sets the system prompt itself; otherwise it opens the message."""
        return any(p in ("--system-prompt", "--append-system-prompt") for p in self._template(step))


class CallRecord(BaseModel):
    step: str
    executor: str = ""
    at: str = ""
    model: str
    ok: bool
    error: str = ""
    seconds: float = 0.0
    retry: bool = False
    parallel: bool = False  # the cover letter drafted while the resume edits were planned
    input_chars: int = 0
    output_chars: int = 0
    input_tokens: int | None = None
    cache_read_tokens: int | None = None
    cache_creation_tokens: int | None = None
    output_tokens: int | None = None
    cost_usd: float | None = None


def latest_attempt(output: Path) -> Path | None:
    found = []
    for p in output.parent.glob(output.name + ".attempt*"):
        m = re.fullmatch(re.escape(output.name) + r"\.attempt(\d+)", p.name)
        if m:
            found.append((int(m.group(1)), p))
    return max(found)[1] if found else None


def build_message(prompt: str, pack: str, previous: str | None, system: str | None = None) -> str:
    parts = ([system] if system else []) + [prompt.strip(), "---\n\n# Input\n\n" + pack.strip()]
    if previous is not None:
        parts.append("---\n\n# Your previous answer (rejected; fix the errors listed at the top of the input)\n\n"
                     + previous.strip())
    parts.append("---\n\nAnswer with the JSON object only.")
    return "\n\n".join(parts) + "\n"


def call_model(step: str, prompt_path: Path, input_path: Path, output_path: Path, errors: bool,
               settings: AiSettings, run: Callable = subprocess.run,
               clock: Callable[[], float] = time.monotonic) -> CallRecord:
    """Never raises. Writes the answer to `output_path` only when the model returned one."""
    model = settings.model_for(step)
    previous = None
    if errors:
        prev = latest_attempt(output_path)
        previous = prev.read_text() if prev else None
    system = None if settings.passes_system_prompt(step) else SYSTEM_PROMPT
    message = build_message(prompt_path.read_text(), input_path.read_text(), previous, system)
    command, stdin = invocation(settings.command_for(step), message)
    rec = CallRecord(step=step, executor=settings.executor_for(step), model=model or "default", ok=False, retry=errors,
                     input_chars=len(message),
                     at=datetime.now(timezone.utc).isoformat(timespec="seconds"))
    started = clock()
    try:
        with tempfile.TemporaryDirectory(prefix="cvtailor-ai-") as cwd:
            proc = run(command, input=stdin, capture_output=True, text=True, timeout=settings.timeout_s, cwd=cwd)
    except subprocess.TimeoutExpired:
        rec.error = f"timeout after {settings.timeout_s}s"
        return rec
    except OSError as exc:
        rec.error = f"cannot start {command[0]} ({exc})"
        return rec
    finally:
        rec.seconds = round(clock() - started, 1)
    if proc.returncode != 0:
        rec.error = f"{command[0]} exit {proc.returncode}: {error_tail(proc.stdout, proc.stderr)[:200]}"
        return rec
    out = parse_output(settings.output_kind(step), proc.stdout or "")
    if out.error:
        rec.error = f"{command[0]}: {out.error[:200]}"
        return rec
    output_path.write_text(out.text)
    rec.ok = True
    rec.output_chars = len(out.text)
    rec.cost_usd = out.cost_usd
    rec.input_tokens, rec.cache_read_tokens = out.input_tokens, out.cache_read_tokens
    rec.cache_creation_tokens, rec.output_tokens = out.cache_creation_tokens, out.output_tokens
    return rec
