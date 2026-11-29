import json
import re
import subprocess
from pathlib import Path

import pytest
from pydantic import ValidationError

from cvtailor.ai import AiSettings, call_model
from cvtailor.config import Config
from cvtailor.executors import PRESETS, SYSTEM_PROMPT, build_command, parse_output
from cvtailor.reviewer import resolve_reviewer, run_review, same_family
from test_state import env  # noqa: F401  (fixture)

REPO = Path(__file__).resolve().parents[1]

CODEX_OUT = "\n".join([
    json.dumps({"type": "thread.started", "thread_id": "t"}),
    json.dumps({"type": "item.completed", "item": {"type": "error", "message": "marketplace not updated"}}),
    json.dumps({"type": "item.completed", "item": {"type": "agent_message", "text": '{"a": 1}'}}),
    json.dumps({"type": "turn.completed", "usage": {"input_tokens": 100, "cached_input_tokens": 60,
                                                    "output_tokens": 5}}),
])


def test_build_command_model_args():
    assert build_command(["x", "{model_args}", "-"], "gpt", "-m") == ["x", "-m", "gpt", "-"]
    assert build_command(["x", "{model_args}", "-"], None, "-m") == ["x", "-"]
    assert build_command(["x", "--model", "{model}"], "opus") == ["x", "--model", "opus"]


def test_parse_codex_events():
    out = parse_output("codex-jsonl", CODEX_OUT)
    assert (out.text, out.error, out.input_tokens, out.cache_read_tokens, out.output_tokens) == ('{"a": 1}', "", 100, 60, 5)
    failed = json.dumps({"type": "turn.failed", "error": {"message": "quota exceeded"}})
    assert parse_output("codex-jsonl", failed).error == "quota exceeded"
    assert parse_output("codex-jsonl", '{"verdicts": []}').text == '{"verdicts": []}'  # not an event stream
    assert parse_output("codex-jsonl", json.dumps({"type": "turn.started"})).error == "no answer in the output"


AGY_OUT = json.dumps({"conversation_id": "c", "status": "SUCCESS", "response": '{"a": 1}\n', "num_turns": 1,
                      "usage": {"input_tokens": 900, "output_tokens": 30, "thinking_tokens": 20,
                                "cache_read_tokens": 400, "total_tokens": 950}})


def test_parse_antigravity_and_claude():
    out = parse_output("antigravity-json", AGY_OUT)
    assert (out.text, out.input_tokens, out.cache_read_tokens, out.output_tokens) == ('{"a": 1}\n', 900, 400, 50)
    failed = parse_output("antigravity-json", json.dumps({"status": "ERROR", "response": "quota exhausted"}))
    assert failed.error == "quota exhausted"
    assert parse_output("claude-json", json.dumps({"type": "result", "is_error": True, "result": "x"})).error == "x"
    assert parse_output("text", "anything").text == "anything"


def test_settings_per_executor():
    claude = AiSettings()
    assert claude.model_for("tailor") == "opus" and claude.model_for("route") == "sonnet"
    assert claude.command_for("tailor")[:4] == ["claude", "-p", "--model", "opus"] and claude.passes_system_prompt()
    codex = AiSettings(executor="codex")
    assert codex.model_for("tailor") is None and "-m" not in codex.command_for("tailor")
    assert codex.output_kind() == "codex-jsonl" and not codex.passes_system_prompt()
    assert AiSettings(executor="codex", models={"tailor": "gpt-x"}).command_for("tailor")[-3:] == ["-m", "gpt-x", "-"]
    with pytest.raises(ValidationError, match="custom needs"):
        AiSettings(executor="custom")
    old = AiSettings(command=["claude", "-p", "--model", "{model}", "--system-prompt", "S"], default_model="haiku",
                     models={})
    assert old.command_for("tailor")[3] == "haiku" and old.passes_system_prompt()


def test_codex_call_puts_the_system_prompt_in_the_message(tmp_path):
    p, i, o = tmp_path / "p.md", tmp_path / "in.md", tmp_path / "out.json"
    p.write_text("PROMPT")
    i.write_text("INPUT")
    seen = {}

    def run(cmd, **kw):
        seen.update(cmd=cmd, input=kw["input"])
        return subprocess.CompletedProcess(cmd, 0, stdout=CODEX_OUT, stderr="")

    rec = call_model("tailor", p, i, o, False, AiSettings(executor="codex"), run=run)
    assert rec.ok and o.read_text() == '{"a": 1}' and rec.model == "default" and rec.executor == "codex" and rec.input_tokens == 100
    assert seen["cmd"][:2] == ["codex", "exec"] and seen["input"].startswith(SYSTEM_PROMPT)


def cfg(**kw):
    return Config(output_folder_id="o", **kw)


def test_resolve_reviewer_choices():
    found = lambda name: f"/bin/{name}"  # noqa: E731
    assert resolve_reviewer(cfg(second_reviewer="claude"), found).command[:4] == ["claude", "-p", "--model", "opus"]
    assert resolve_reviewer(cfg(second_reviewer="claude", reviewer_model="sonnet"), found).command[3] == "sonnet"
    agy = resolve_reviewer(cfg(second_reviewer="antigravity"), found)
    assert agy.output == "antigravity-json" and agy.command[-1] == "{message}"
    legacy = resolve_reviewer(cfg(reviewer_command=["codex", "exec", "-"]), found)  # an earlier config
    assert legacy.command == ["codex", "exec", "-"] and legacy.output == "text"
    custom = resolve_reviewer(cfg(second_reviewer="custom", reviewer_command=["my-llm", "--review"]), found)
    assert custom.name == "my-llm" and custom.output == "text"
    assert resolve_reviewer(cfg(second_reviewer="antigravity"), lambda n: None) is None
    with pytest.raises(ValueError, match="second_reviewer"):
        resolve_reviewer(cfg(second_reviewer="gpt"), found)


def test_same_family():
    found = lambda name: f"/bin/{name}"  # noqa: E731
    c = cfg(second_reviewer="claude")
    assert same_family(c, resolve_reviewer(c, found))
    c = cfg(second_reviewer="codex", ai={"executor": "codex"})
    assert same_family(c, resolve_reviewer(c, found))
    assert not same_family(cfg(), resolve_reviewer(cfg(), found))  # claude writes, codex reviews


def test_codex_reviewer_reads_events():
    spec = resolve_reviewer(cfg(second_reviewer="codex"), lambda n: "/bin/codex")
    out = CODEX_OUT.replace('{\\"a\\": 1}', '{\\"verdicts\\": [{\\"op\\": 1, \\"verdict\\": \\"supported\\"}]}')
    review, status = run_review(spec, "p", "k", [1], 10,
                                run=lambda cmd, **kw: subprocess.CompletedProcess(cmd, 0, stdout=out, stderr=""))
    assert status == "codex" and review.verdicts[0].verdict == "supported"


def test_same_family_note_in_scripted_run(env):
    from cvtailor.autorun import run_until_stop
    from test_autorun import ANSWERS, FakeModel
    from test_state import LOOSE, start
    deps = env.make(cfg=Config(output_folder_id="out", limits=LOOSE, second_reviewer="claude"))
    deps.which = lambda n: f"/bin/{n}"
    state = start(env, deps)
    act = run_until_stop(Path(state.run_dir), deps, call=FakeModel(ANSWERS))
    assert "same model family (claude) wrote and reviewed" in act.text


def test_agent_instructions_point_to_the_skill():
    skill = REPO / ".claude" / "skills" / "cv-tailor" / "SKILL.md"
    assert skill.exists()
    text = (REPO / "AGENTS.md").read_text()
    assert "(.claude/skills/cv-tailor/SKILL.md)" in text
    for executor in ("codex", "antigravity"):
        assert f"ai.executor: {executor}" in text and executor in PRESETS
    # commands the instructions name exist in the CLI
    from cvtailor.cli import main
    for cmd in set(re.findall(r"`cvtailor (\w+)", (REPO / "AGENTS.md").read_text())):
        with pytest.raises(SystemExit):
            main([cmd, "--help"])


def test_error_tail_reads_json_errors():
    from cvtailor.executors import error_tail
    err = '{\n  "error": {\n    "type": "Error",\n    "message": "Please set an Auth method",\n    "code": 41\n  }\n}'
    assert error_tail("", err) == "Please set an Auth method"
    assert error_tail("", "warning: x\nfatal: token expired\n}\n") == "fatal: token expired"


def test_antigravity_gets_the_message_as_an_argument(tmp_path):
    p, i, o = tmp_path / "p.md", tmp_path / "in.md", tmp_path / "out.json"
    p.write_text("PROMPT")
    i.write_text("INPUT")
    seen = {}

    def run(cmd, **kw):
        seen.update(cmd=cmd, stdin=kw["input"])
        return subprocess.CompletedProcess(cmd, 0, stdout=AGY_OUT, stderr="")

    settings = AiSettings(executor="antigravity", models={"tailor": "gemini-x"})
    rec = call_model("tailor", p, i, o, False, settings, run=run)
    assert rec.ok and o.read_text() == '{"a": 1}\n' and rec.output_tokens == 50
    assert seen["stdin"] == "" and seen["cmd"][:2] == ["agy", "--output-format"]
    assert seen["cmd"][-2] == "-p" and seen["cmd"][-1].startswith(SYSTEM_PROMPT) and "INPUT" in seen["cmd"][-1]
    assert ["--model", "gemini-x"] == seen["cmd"][seen["cmd"].index("--model"):seen["cmd"].index("--model") + 2]


def test_codex_preset_turns_off_every_way_to_read_files():
    cmd = PRESETS["codex"].command
    for feature in ("plugins", "shell_tool", "unified_exec", "apps"):
        assert ["--disable", feature] == cmd[cmd.index(feature) - 1:cmd.index(feature) + 1]
    assert PRESETS["claude"].command[PRESETS["claude"].command.index("--tools") + 1] == ""
    assert PRESETS["claude"].tools_off and PRESETS["codex"].tools_off and not PRESETS["antigravity"].tools_off


def test_antigravity_run_warns_about_file_access(env):
    from cvtailor.autorun import run_until_stop
    from test_autorun import ANSWERS, FakeModel
    from test_state import LOOSE, start
    deps = env.make(cfg=Config(output_folder_id="out", limits=LOOSE, ai={"executor": "antigravity"}))
    state = start(env, deps)
    act = run_until_stop(Path(state.run_dir), deps, call=FakeModel(ANSWERS))
    assert "antigravity: this tool can read files on this computer" in act.text


def test_same_family_note_without_resume_edits(env):
    from cvtailor.autorun import run_until_stop
    from test_autorun import ANSWERS, FakeModel
    from test_state import LOOSE, start
    deps = env.make(cfg=Config(output_folder_id="out", limits=LOOSE, second_reviewer="claude"))
    deps.which = lambda n: f"/bin/{n}"
    state = start(env, deps)
    act = run_until_stop(Path(state.run_dir), deps, call=FakeModel({**ANSWERS, "tailor": [{"ops": []}]}))
    assert "0 edits applied" in act.text and "same model family (claude)" in act.text


def test_executor_per_step():
    ai = AiSettings(executors={"extract": "codex", "route": "codex"})
    assert ai.command_for("extract")[:2] == ["codex", "exec"] and "-m" not in ai.command_for("extract")
    assert ai.output_kind("extract") == "codex-jsonl" and not ai.passes_system_prompt("extract")
    assert ai.command_for("tailor")[:4] == ["claude", "-p", "--model", "opus"] and ai.output_kind("tailor") == "claude-json"
    assert ai.families() == {"claude", "codex"} and ai.families(("tailor", "letter")) == {"claude"}
    custom = AiSettings(executor="custom", command=["my-llm"], output="text", executors={"letter": "claude"})
    assert custom.command_for("tailor") == ["my-llm"] and custom.command_for("letter")[0] == "claude"
    assert custom.output_kind("letter") == "claude-json"
    with pytest.raises(ValidationError, match="unknown steps"):
        AiSettings(executors={"review": "codex"})


def test_same_family_looks_at_the_writing_steps():
    found = lambda name: f"/bin/{name}"  # noqa: E731
    c = cfg(second_reviewer="codex", ai={"executors": {"extract": "codex"}})  # codex only reads the vacancy
    assert not same_family(c, resolve_reviewer(c, found))
    c = cfg(second_reviewer="codex", ai={"executors": {"letter": "codex"}})
    assert same_family(c, resolve_reviewer(c, found))
