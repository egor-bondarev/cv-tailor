"""Re-edits of a tailored copy: `cvtailor revise` (v2 V6)."""

import json
from pathlib import Path

from cvtailor.config import Config
from cvtailor.report import round_snapshots, rounds_acceptance
from cvtailor.state import REVISE_PENDING, RunState
from test_state import B1, B2, B3, GOOD_OPS, LOOSE, analysis, run_to_tailor, start, step, write
from test_state import env  # noqa: F401  (fixture)

ROUND1_OPS = {"ops": [{"id": 1, "op": "delete", "block": B2, "reason": "candidate asked to drop it"}]}


def round1_analysis():
    a = analysis()
    a["relevance"] = [r for r in a["relevance"] if r["block_id"] != B3]  # deleted in round 0
    return a


def finished_run(env, deps):
    state = start(env, deps)
    a = run_to_tailor(env, deps, state)
    write(a, GOOD_OPS)
    assert "2 edits applied" in step(state, deps).text
    assert step(state, deps).action == "done"
    return state


def accept_all(env, state):
    """What Google returns after the candidate accepted every suggestion."""
    copy_id = RunState.load(Path(state.run_dir)).copy_id
    env.client.docs[copy_id] = env.client.previews[copy_id]


def ask_revise(state, text):
    st = RunState.load(Path(state.run_dir))
    st.revise_request = text
    st.save()


def test_revise_refused_while_suggestions_are_pending(env):
    deps = env.make()
    state = finished_run(env, deps)
    ask_revise(state, "drop plugin two")
    a = step(state, deps, from_step="revise")
    assert a.action == "say" and a.text == REVISE_PENDING
    st = RunState.load(Path(state.run_dir))
    assert st.step == "done" and st.edit_round == 0 and not (Path(state.run_dir) / "rounds").exists()


def test_revise_round_plans_and_applies_on_the_same_copy(env):
    deps = env.make()
    state = finished_run(env, deps)
    run = Path(state.run_dir)
    accept_all(env, state)
    ask_revise(state, "drop plugin two")
    a = step(state, deps, from_step="revise")
    assert a.action == "ai" and a.step == "analyze"  # block ids moved: relevance is scored again
    write(a, round1_analysis())
    a = step(state, deps)
    assert a.action == "ai" and a.step == "tailor"
    pack = Path(a.input).read_text()
    assert "Latest request: drop plugin two" in pack and "Built plugin one, now shared." in pack
    write(a, ROUND1_OPS)
    a = step(state, deps)
    assert a.action == "say" and "1 edits applied" in a.text and "edit round 1: drop plugin two" in a.text
    assert env.client.calls.count("copy_doc") == 1 and env.client.calls.count("batch_update") == 2
    st = RunState.load(run)
    assert st.edit_round == 1 and st.resume_feedback == ["drop plugin two"] and st.revise_request is None
    assert st.step == "done" and st.applied and list(st.comments) == ["1"]
    assert len(env.client.comments) == 3  # two from round 0, one new
    r0 = run / "rounds" / "0"
    assert len(json.loads((r0 / "plan.json").read_text())["ops"]) == 2
    assert json.loads((r0 / "comments.json").read_text()) == {"1": "c1", "2": "c2"}
    assert (r0 / "copy.json").exists() and (r0 / "analysis.json").exists() and (r0 / "summary.txt").exists()
    assert json.loads((run / "verify.json").read_text())["ok"]


def test_requests_accumulate_across_rounds(env):
    deps = env.make()
    state = finished_run(env, deps)
    for n, text in enumerate(["drop plugin two", "keep it short"], 1):
        accept_all(env, state)
        ask_revise(state, text)
        a = step(state, deps, from_step="revise")
        write(a, round1_analysis() if n == 1 else
              {**round1_analysis(), "relevance": [r for r in round1_analysis()["relevance"] if r["block_id"] != B2]})
        a = step(state, deps)
        assert f"Latest request: {text}" in Path(a.input).read_text()
        write(a, ROUND1_OPS if n == 1 else {"ops": []})
        step(state, deps)
    pack = Path(state.run_dir, "tailor.pack.md").read_text()
    assert "Earlier requests:\n- drop plugin two" in pack
    st = RunState.load(Path(state.run_dir))
    assert st.edit_round == 2 and st.step == "done"
    assert sorted(p.name for p in (Path(state.run_dir) / "rounds").iterdir()) == ["0", "1"]


def test_revise_needs_a_finished_run_and_a_request(env):
    deps = env.make()
    state = start(env, deps)
    ask_revise(state, "x")
    assert "finish this run first" in step(state, deps, from_step="revise").text
    state = finished_run(env, deps)
    assert "say what to change" in step(state, deps, from_step="revise").text


def test_edit_round_cannot_restart_before_copy(env):
    deps = env.make()
    state = finished_run(env, deps)
    accept_all(env, state)
    ask_revise(state, "drop plugin two")
    step(state, deps, from_step="revise")
    a = step(state, deps, from_step="route")
    assert a.action == "say" and "edit round" in a.text
    a = step(state, deps, from_step="analyze")
    assert a.action == "ai" and a.step == "analyze"


def test_hand_edit_before_revise_is_kept_as_the_new_text(env):
    deps = env.make()
    state = finished_run(env, deps)
    accept_all(env, state)
    copy_id = RunState.load(Path(state.run_dir)).copy_id
    doc = env.client.docs[copy_id]
    for el in doc["body"]["content"]:
        for e in el.get("paragraph", {}).get("elements", []):
            tr = e.get("textRun")
            if tr and tr["content"] == "Built plugin two.":
                tr["content"] = "Wrote plugin two."  # same length: indices stay valid
    ask_revise(state, "stress the platform")
    a = step(state, deps, from_step="revise")
    write(a, round1_analysis())
    a = step(state, deps)
    assert "Wrote plugin two." in Path(a.input).read_text()


def test_acceptance_is_counted_per_round(env):
    deps = env.make()
    state = finished_run(env, deps)
    accept_all(env, state)
    ask_revise(state, "drop plugin two")
    write(step(state, deps, from_step="revise"), round1_analysis())
    write(step(state, deps), ROUND1_OPS)
    step(state, deps)
    run = Path(state.run_dir)
    copy_id = RunState.load(run).copy_id
    snaps = round_snapshots(run)
    assert [len(ops) for _, ops in snaps] == [2, 1]
    # round 1 rejected: the final doc is the copy as round 1 read it
    out = rounds_acceptance(snaps, snaps[1][0], ["acme"])
    assert [(o.round, o.op, o.outcome) for o in out] == [(0, 1, "accepted"), (0, 2, "accepted"), (1, 1, "rejected")]
    out = rounds_acceptance(snaps, env.client.previews[copy_id], ["acme"])
    assert [o.outcome for o in out] == ["accepted", "accepted", "accepted"]


def test_final_checks_read_only_parts_against_the_first_copy(env, monkeypatch, capsys):
    import cvtailor.cli as cli
    deps = env.make(cfg=Config(output_folder_id="out", limits=LOOSE))
    state = finished_run(env, deps)
    accept_all(env, state)
    ask_revise(state, "drop plugin two")
    write(step(state, deps, from_step="revise"), round1_analysis())
    write(step(state, deps), ROUND1_OPS)
    step(state, deps)
    accept_all(env, state)
    monkeypatch.setattr(cli, "_deps", lambda repo: deps)
    monkeypatch.setattr("cvtailor.layout.check_layout", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("no")))
    assert cli.main(["final", "--run", state.run_dir, "--no-export"]) == 0
    out = capsys.readouterr().out
    assert "Final check OK." in out and "Edits: 3 accepted, 0 edited, 0 rejected." in out
    final = json.loads(Path(state.run_dir, "final.json").read_text())
    assert [o["round"] for o in final["outcomes"]] == [0, 0, 1]


def test_final_waits_for_an_unfinished_edit_round(env, monkeypatch, capsys):
    import cvtailor.cli as cli
    deps = env.make()
    state = finished_run(env, deps)
    accept_all(env, state)
    ask_revise(state, "drop plugin two")
    step(state, deps, from_step="revise")
    monkeypatch.setattr(cli, "_deps", lambda repo: deps)
    assert cli.main(["final", "--run", state.run_dir]) == 1
    assert "edit round is in progress" in capsys.readouterr().out


def test_cli_revise_saves_the_request_for_manual_mode(env, monkeypatch, capsys):
    import cvtailor.cli as cli
    deps = env.make()
    state = finished_run(env, deps)
    monkeypatch.setattr(cli, "_deps", lambda repo: deps)
    assert cli.main(["revise", "--feedback", " drop plugin two ", "--run", state.run_dir, "--no-run"]) == 0
    assert "cvtailor next --from revise" in capsys.readouterr().out
    assert RunState.load(Path(state.run_dir)).revise_request == "drop plugin two"


def test_cli_revise_refuses_an_unfinished_run(env, monkeypatch, capsys):
    import cvtailor.cli as cli
    deps = env.make()
    state = start(env, deps)
    monkeypatch.setattr(cli, "_deps", lambda repo: deps)
    assert cli.main(["revise", "--feedback", "x", "--run", state.run_dir]) == 1
    assert "finish this run first" in capsys.readouterr().out


def test_fact_stated_by_an_earlier_round_counts_as_covered(env):
    deps = env.make()
    state = finished_run(env, deps)
    accept_all(env, state)
    ask_revise(state, "more about plugin one")
    write(step(state, deps, from_step="revise"), round1_analysis())
    a = step(state, deps)
    assert '"f-001"' in Path(a.input).read_text().split("# covered_by")[1]
    write(a, {"ops": [{"id": 1, "op": "insert_after", "after": B2, "new_text": "Built plugin one again.",
                       "evidence": ["f-001"], "reason": "asked"}]})
    a = step(state, deps)
    assert a.action == "ai" and a.step == "tailor"
    assert any(e.rule == "duplicate_fact" and B1 in e.detail for e in a.errors)


def test_budget_stays_tied_to_the_copy_before_the_first_round():
    from conftest import resume_elements
    from cvtailor.config import Limits
    from cvtailor.models import Op
    from cvtailor.parse import parse_resume
    from cvtailor.validate import make_context, validate_ops
    from docbuilder import doc
    from test_state import facts_obj
    lim = Limits(bullet_replace_max_ratio=10, intro_max_ratio=10, skills_line_max_ratio=10)  # total ratio 1.05
    ctx = make_context(parse_resume(doc(*resume_elements()), ["acme"]), facts_obj(), "cv", lim, {})
    now = ctx.editable_total()
    text = "Built CI."
    op = Op(id=1, op="insert_after", after=B2, new_text=text, evidence=["f-002"])
    assert len(text) <= 0.05 * now  # fits the budget of the current text alone
    assert not [e for e in validate_ops([op], ctx) if e.rule == "structure"]
    ctx.baseline_total = now - 20  # earlier rounds already grew the resume by 20 characters
    errs = [e for e in validate_ops([op], ctx) if e.rule == "structure"]
    assert errs and "before the first edit round" in errs[0].detail


def test_edit_round_takes_the_budget_from_round_zero(env):
    from cvtailor.state import Runner
    deps = env.make()
    state = finished_run(env, deps)
    accept_all(env, state)
    ask_revise(state, "drop plugin two")
    write(step(state, deps, from_step="revise"), round1_analysis())
    run = Path(state.run_dir)
    r = Runner(RunState.load(run), deps)
    assert r.ctx().baseline_total == r.baseline_total() and r.baseline_total() > r.ctx().editable_total()
    import re
    pack = Path(step(state, deps).input).read_text()
    assert int(re.search(r'"editable_total_max":\s*(\d+)', pack).group(1)) == int(10 * r.baseline_total())  # LOOSE


def test_hand_touched_edit_of_an_earlier_round_still_counts_as_covered(env):
    from cvtailor.state import same_statement
    deps = env.make()
    state = finished_run(env, deps)
    accept_all(env, state)
    copy_id = RunState.load(Path(state.run_dir)).copy_id
    blob = json.dumps(env.client.docs[copy_id]).replace("Built plugin one, now shared.", "Built plugin one; now shared.")
    env.client.docs[copy_id] = json.loads(blob)  # same length: the indices stay valid
    ask_revise(state, "more about plugin one")
    write(step(state, deps, from_step="revise"), round1_analysis())
    a = step(state, deps)
    write(a, {"ops": [{"id": 1, "op": "insert_after", "after": B2, "new_text": "Built plugin one again.",
                       "evidence": ["f-001"], "reason": "asked"}]})
    a = step(state, deps)
    assert any(e.rule == "duplicate_fact" for e in a.errors)
    assert same_statement("Built plugin one; now shared.", "Built plugin one, now shared.")
    assert not same_statement("Migrated tests.", "Built plugin one, now shared.")
