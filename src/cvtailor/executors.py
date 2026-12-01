"""Model command-line tools that run the AI steps and the review (v2 V7): command presets and output parsing.

Every executor gets the whole message (on stdin, or as the `{message}` argument for a tool that does not read
stdin), runs in an empty temp dir and must print the model's answer.

The vacancy text is untrusted input, so a step must not be able to read files: a prompt injection could
otherwise pull `token.json` or `facts.json` into the answer. Claude runs with its tools off and Codex with its
shell, apps and plugins off (both checked live with a file outside the temp dir). The Antigravity CLI has no
documented switch for that and can read files, so `tools_off` is False and the run summary says so.
`custom` runs any command that prints the answer as plain text.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Literal

Output = Literal["claude-json", "codex-jsonl", "antigravity-json", "text"]
EXECUTORS = ("claude", "codex", "antigravity", "custom")

SYSTEM_PROMPT = ("You are one step of a scripted pipeline. Follow the step instructions in the user message. "
                 "You cannot read or write files: answer with exactly one JSON object and nothing else.")


@dataclass(frozen=True)
class Preset:
    command: list[str]
    output: Output
    system_flag: bool  # the command passes SYSTEM_PROMPT itself; otherwise it goes at the top of the message
    models: dict[str, str] = field(default_factory=dict)  # model per step; empty: the tool's own default
    review_model: str | None = None
    tools_off: bool = True  # checked live: the call cannot read files outside its temp dir


PRESETS: dict[str, Preset] = {
    "claude": Preset(
        command=["claude", "-p", "{model_args}", "--output-format", "json", "--tools", "", "--no-session-persistence",
                 "--strict-mcp-config", "--setting-sources", "project", "--system-prompt", SYSTEM_PROMPT],
        output="claude-json", system_flag=True,
        models={"extract": "sonnet", "route": "sonnet", "analyze": "sonnet", "tailor": "opus", "letter": "opus",
                "*": "sonnet"},
        review_model="opus"),
    # --ignore-user-config drops config.toml (MCP servers; auth still comes from CODEX_HOME); plugins are loaded
    # from their cache unless disabled; without shell_tool and unified_exec the agent cannot run commands
    "codex": Preset(
        command=["codex", "exec", "--skip-git-repo-check", "-s", "read-only", "--ephemeral", "--ignore-user-config",
                 "--disable", "plugins", "--disable", "shell_tool", "--disable", "unified_exec", "--disable", "apps",
                 "--json", "{model_args}", "-"],
        output="codex-jsonl", system_flag=False),
    # Antigravity CLI (`agy`, replaced Gemini CLI): `-p` does not read stdin, so the message is the -p value;
    # --sandbox restricts its terminal tool. Models: `agy models`
    "antigravity": Preset(
        command=["agy", "--output-format", "json", "--disable-slash-commands", "--sandbox", "{model_args}",
                 "-p", "{message}"],
        output="antigravity-json", system_flag=False, tools_off=False),
}
MODEL_FLAGS = {"claude": "--model", "codex": "-m", "antigravity": "--model"}


def build_command(template: list[str], model: str | None, model_flag: str = "--model") -> list[str]:
    """`{model_args}` becomes `<flag> <model>` (or nothing without a model); `{model}` inside a part is replaced."""
    out: list[str] = []
    for part in template:
        if part == "{model_args}":
            out += [model_flag, model] if model else []
        else:
            out.append(part.replace("{model}", model or ""))
    return out


def invocation(command: list[str], message: str) -> tuple[list[str], str]:
    """The command and its stdin: the message goes into a `{message}` argument if there is one, else on stdin."""
    if "{message}" in command:
        return [message if p == "{message}" else p for p in command], ""
    return command, message


@dataclass
class Parsed:
    text: str = ""
    error: str = ""
    cost_usd: float | None = None
    input_tokens: int | None = None
    cache_read_tokens: int | None = None
    cache_creation_tokens: int | None = None
    output_tokens: int | None = None


def _claude(stdout: str) -> Parsed:
    try:
        obj = json.loads(stdout)
    except ValueError:
        return Parsed(text=stdout)
    if not (isinstance(obj, dict) and obj.get("type") == "result"):
        return Parsed(text=stdout)
    if obj.get("is_error"):
        return Parsed(error=str(obj.get("result") or obj.get("subtype") or "error"))
    usage = obj.get("usage") or {}
    return Parsed(text=str(obj.get("result") or ""), cost_usd=obj.get("total_cost_usd"),
                  input_tokens=usage.get("input_tokens"), cache_read_tokens=usage.get("cache_read_input_tokens"),
                  cache_creation_tokens=usage.get("cache_creation_input_tokens"),
                  output_tokens=usage.get("output_tokens"))


def _codex(stdout: str) -> Parsed:
    """`codex exec --json`: JSONL events; the answer is the last `agent_message` item."""
    out, events = Parsed(), 0
    for line in stdout.splitlines():
        try:
            ev = json.loads(line)
        except ValueError:
            continue
        if not isinstance(ev, dict) or "type" not in ev:
            continue
        events += 1
        item = ev.get("item") or {}
        if ev.get("type") == "item.completed" and item.get("type") == "agent_message":
            out.text = str(item.get("text") or "")
        elif ev.get("type") == "turn.completed":
            usage = ev.get("usage") or {}
            out.input_tokens = usage.get("input_tokens")
            out.cache_read_tokens = usage.get("cached_input_tokens")
            out.output_tokens = usage.get("output_tokens")
        elif ev.get("type") in ("turn.failed", "error"):
            err = ev.get("error") if isinstance(ev.get("error"), dict) else {}
            out.error = str(err.get("message") or ev.get("message") or ev.get("type"))
    if not events:
        return Parsed(text=stdout)  # not JSONL: a command without --json
    if out.text:
        out.error = ""  # an answer after a recoverable error event
    elif not out.error:
        out.error = "no answer in the output"
    return out


def _antigravity(stdout: str) -> Parsed:
    """`agy --output-format json`: {"status": "SUCCESS", "response": ..., "usage": {...}}."""
    try:
        obj = json.loads(stdout)
    except ValueError:
        return Parsed(text=stdout)
    if not isinstance(obj, dict) or "response" not in obj and "status" not in obj:
        return Parsed(text=stdout)
    if obj.get("status") != "SUCCESS":
        err = obj.get("error")
        msg = err.get("message") if isinstance(err, dict) else err
        return Parsed(error=str(msg or obj.get("response") or obj.get("status") or "error")[:300])
    usage = obj.get("usage") or {}
    out = (usage.get("output_tokens") or 0) + (usage.get("thinking_tokens") or 0)
    return Parsed(text=str(obj.get("response") or ""), input_tokens=usage.get("input_tokens"),
                  cache_read_tokens=usage.get("cache_read_tokens"), output_tokens=out if usage else None)


def error_tail(stdout: str, stderr: str) -> str:
    """A short reason for a failed command: the `message` of a JSON error if the tool printed one,
    else the last line with words."""
    for text in (stderr or "", stdout or ""):
        start = text.find("{")
        if start < 0:
            continue
        try:
            obj = json.loads(text[start:])
        except ValueError:
            continue
        err = obj.get("error") if isinstance(obj, dict) else None
        msg = err.get("message") if isinstance(err, dict) else obj.get("message") if isinstance(obj, dict) else None
        if not msg and isinstance(obj, dict) and obj.get("result"):
            msg = obj["result"]  # `claude -p --output-format json` puts the reason of a failed call here
        if msg:
            return str(msg)
    lines = [ln.strip() for ln in (stderr or stdout or "").splitlines() if any(c.isalpha() for c in ln)]
    return lines[-1] if lines else ""


PARSERS = {"claude-json": _claude, "codex-jsonl": _codex, "antigravity-json": _antigravity,
           "text": lambda s: Parsed(text=s)}


def parse_output(kind: Output, stdout: str) -> Parsed:
    return PARSERS[kind](stdout or "")
