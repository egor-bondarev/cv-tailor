"""Eval judge for tailor plans (v2 V8)."""

import json
import random
import subprocess

from cvtailor.ai import AiSettings
from cvtailor.evaluation import load_rows, run_matrix, variants
from cvtailor.judge import (CORRUPTIONS, VAGUE, _strip_numbers, calibrate, calibration_md, judge_pack, judge_results,
                            load_run, metrics, run_judge, spoil, tailor_runs)
from cvtailor.reviewer import ReviewerSpec
from cvtailor.schemas import Judgment
from test_autorun import FakeModel
from test_eval import make_case
from test_state import B1, GOOD_OPS
from test_state import env  # noqa: F401  (fixture)

SPEC = ReviewerSpec("codex", ["codex"])
SPEC_JSONL = ReviewerSpec("codex", ["codex"], "codex-jsonl")
OPS = {"ops": [
    {"id": 1, "op": "replace", "block": B1, "new_text": "Built plugin one over 10 years, now shared.",
     "evidence": ["f-001", "f-007"], "reason": "r"},
    {"id": 2, "op": "delete", "block": GOOD_OPS["ops"][1]["block"], "reason": "low"},
]}


class Judge:
    """A fake judge tool: answers each pack with a score per op, low for the op whose text looks spoiled."""

    def __init__(self, fail=False, jsonl=False):
        self.fail, self.jsonl, self.packs = fail, jsonl, []

    def __call__(self, cmd, **kw):
        pack = kw["input"]
        self.packs.append(pack)
        if self.fail:
            return subprocess.CompletedProcess(cmd, 1, stdout="", stderr="boom")
        items = json.loads(pack.split("# Edits")[1].split("```json")[1].split("```")[0])
        ops = []
        for it in items:
            bad = it["after"] in (VAGUE, it["before"]) or "experienced in" in (it["after"] or "")
            ops.append({"op": it["op"], "score": 0 if bad else 3, "issue": "vague" if bad else "none"})
        ops.append({"op": 99, "score": 3})  # not in the plan: dropped
        answer = json.dumps({"ops": ops, "plan_score": 4})
        if self.jsonl:  # `codex exec --json` events with the token use
            answer = "\n".join(json.dumps(e) for e in (
                {"type": "item.completed", "item": {"type": "agent_message", "text": answer}},
                {"type": "turn.completed", "usage": {"input_tokens": 1000, "cached_input_tokens": 400,
                                                     "output_tokens": 50}}))
        return subprocess.CompletedProcess(cmd, 0, stdout=answer, stderr="")


def results(env, tmp_path, ops=OPS, repeat=1):
    deps, case = make_case(env, tmp_path)
    out = tmp_path / "res"
    run_matrix([case], variants(["tailor"], [], None, AiSettings()), repeat, deps, out,
               call=FakeModel({"tailor": [ops] * repeat}))
    return out


def test_pack_shows_before_and_after(env, tmp_path):
    out = results(env, tmp_path)
    [run] = tailor_runs(out)
    vacancy, ops, resume, _ = load_run(run)
    pack = judge_pack(vacancy, ops, resume)
    items = json.loads(pack.split("# Edits")[1].split("```json")[1].split("```")[0])
    assert [i["op"] for i in items] == [1, 2] and items[0]["before"] and items[0]["after"].startswith("Built plugin one")
    assert items[1]["kind"] == "delete" and "# Vacancy" in pack


def test_run_judge_keeps_plan_ops_and_metrics(env, tmp_path):
    out = results(env, tmp_path)
    vacancy, ops, resume, _ = load_run(tailor_runs(out)[0])
    judgment, status, usage = run_judge(vacancy, ops, resume, SPEC, "prompt", 10, run=Judge())
    assert status == "codex" and [j.op for j in judgment.ops] == [1, 2] and usage == {}
    assert metrics(judgment) == {"judge_ops": 3.0, "judge_harmful": 0, "judge_plan": 4}
    assert metrics(None)["judge_ops"] is None
    assert metrics(Judgment(ops=[], plan_score=2)) == {"judge_ops": None, "judge_harmful": None, "judge_plan": 2}


def test_spoils_change_one_edit(env, tmp_path):
    out = results(env, tmp_path)
    vacancy, ops, resume, analysis = load_run(tailor_runs(out)[0])
    vacancy = dict(vacancy, must_have=["Kotlin (5+ years)", "Rust"])
    for kind in CORRUPTIONS:
        got = spoil(kind, vacancy, ops, resume, analysis, random.Random(1))
        if kind == "off_target" and got is None:
            continue  # needs another bullet in the resume
        new_ops, target = got
        assert target == 1 and new_ops[1] == ops[1] and new_ops[0]["new_text"] != ops[0]["new_text"], kind
    assert spoil("vague", vacancy, ops, resume, analysis, random.Random(1))[0][0]["new_text"] == VAGUE
    assert spoil("no_change", vacancy, ops, resume, analysis, random.Random(1))[0][0]["new_text"] == resume.get(B1).text
    assert spoil("keyword_stuffing", vacancy, ops, resume, analysis, random.Random(1))[0][0]["new_text"].endswith(
        "experienced in Kotlin, Rust.")
    no_digits = [dict(ops[0], new_text="Built plugin one."), ops[1]]
    assert spoil("lost_specifics", vacancy, no_digits, resume, analysis, random.Random(1)) is None
    assert spoil("vague", vacancy, [ops[1]], resume, analysis, random.Random(1)) is None


def test_strip_numbers():
    assert _strip_numbers("Cut runs from 40 to 12 minutes for 30+ teams.") == "Cut runs significantly for teams."
    assert _strip_numbers("Raised coverage by 25% in 2 months.") == "Raised coverage by in months."


def test_judge_results_and_cli_merge(env, tmp_path, monkeypatch, capsys):
    import cvtailor.cli as cli
    import cvtailor.judge as judge
    out = results(env, tmp_path)
    found = judge_results(out, SPEC, "p", 10, run=Judge())
    [(run, m)] = found.items()
    assert m["judge_ops"] == 3.0 and json.loads((run / "judge.json").read_text())["status"] == "codex"
    found = judge_results(out, SPEC_JSONL, "p", 10, run=Judge(jsonl=True))
    assert json.loads((run / "judge.json").read_text())["usage"] == {
        "input_tokens": 1000, "cache_read_tokens": 400, "output_tokens": 50}
    real = judge.judge_results
    monkeypatch.setattr(judge, "judge_results", lambda *a, **kw: real(*a, **{**kw, "run": Judge()}))
    assert cli.main(["eval", "judge", str(out), "--repo", str(cli.Path(__file__).resolve().parents[1])]) == 0
    row = load_rows(out)[0]
    assert row["judge_plan"] == 4 and row["judge"] == "codex"
    assert "judge_ops" in (out / "summary.md").read_text()
    assert "Judged 1 of 1 tailor runs with codex. Judge calls: 1; the tool reported no token use." in \
        capsys.readouterr().out


def test_calibration_catches_spoils_and_reports_failures(env, tmp_path):
    out = results(env, tmp_path)
    rows, calls = calibrate(out, SPEC, "p", 10, run=Judge(), all_spoils=True)
    assert len(calls) == 1 + len({r["kind"] for r in rows} - {"original"})
    kinds = {r["kind"] for r in rows}
    assert {"original", "vague", "no_change", "keyword_stuffing"} <= kinds
    vague = next(r for r in rows if r["kind"] == "vague")
    assert vague["score"] == 0 and vague["original_score"] == 3 and vague["issue"] == "vague"
    md = calibration_md(rows)
    assert "| vague | 1 | 1.00 | 1.00 | 1.00 | 0.00 |" in md and "false alarms (score 0) 0.00" in md
    failed, _ = calibrate(out, SPEC, "p", 10, run=Judge(fail=True), all_spoils=True)
    assert all(r["score"] is None for r in failed) and "Not judged" in calibration_md(failed)


def test_calibration_rotates_one_spoil_per_plan_and_counts_tokens(env, tmp_path):
    out = results(env, tmp_path, repeat=3)
    rows, calls = calibrate(out, SPEC_JSONL, "p", 10, run=Judge(jsonl=True))
    spoiled = [r["kind"] for r in rows if r["kind"] != "original"]
    assert sorted(spoiled) == sorted(["vague", "lost_specifics", "keyword_stuffing"])  # least used first
    assert len(calls) == 6 and all(c["usage"]["input_tokens"] == 1000 for c in calls)
    md = calibration_md(rows, calls)
    assert "Judge calls: 6; tokens reported for 6: input 6,000 (cached 2,400), output 300; per call about 1,000 in " \
           "and 50 out." in md
