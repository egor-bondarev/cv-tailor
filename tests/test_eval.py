"""Eval set and model matrix (v2 V8)."""

import json
from pathlib import Path

import pytest
import yaml

from cvtailor.ai import AiSettings
from cvtailor.config import ResumeConfig
from cvtailor.evaluation import (
    EvalError, OfflineClient, add_case, aggregate, load_case, load_cases, load_rows, run_matrix, run_step, summary_md,
    variants,
)
from test_autorun import FakeModel
from test_letter import PROFILE, VACANCY_TEXT, letter_dict
from test_revise import finished_run
from test_state import GOOD_OPS, analysis
from test_state import env  # noqa: F401  (fixture)

CV = ResumeConfig(id="cv", label="Senior SDET", doc_id="doc-1", editable_companies=["acme"])
ROUTE_ITEMS = [{"cfg": CV.model_dump(), "summary": "SDET"},
               {"cfg": ResumeConfig(id="qa", label="QA", doc_id="doc-2").model_dump(), "summary": "QA"}]


def make_case(env, tmp_path, labels=None, route=False):
    deps = env.make()
    state = finished_run(env, deps)
    run = Path(state.run_dir)
    (run / "vacancy.txt").write_text(VACANCY_TEXT)
    a = analysis()
    a["requirements"].append({"text": "Kotlin services", "kind": "must", "status": "gap"})
    (run / "analysis.json").write_text(json.dumps(a))
    if route:
        (run / "route_resumes.json").write_text(json.dumps(ROUTE_ITEMS))
    case = add_case(run, tmp_path / "set", resumes=[CV])
    if labels:
        data = yaml.safe_load((case.path / "labels.yaml").read_text())
        data.update(labels)
        (case.path / "labels.yaml").write_text(yaml.safe_dump(data))
    return deps, load_case(case.path)


def test_add_case_freezes_the_run_and_drafts_labels(env, tmp_path):
    deps, case = make_case(env, tmp_path)
    for f in ("vacancy.txt", "copy.json", "vacancy.json", "analysis.json", "case.json", "labels.yaml"):
        assert (case.path / f).exists(), f
    labels = yaml.safe_load((case.path / "labels.yaml").read_text())
    assert labels["draft"] is True and labels["class"] == "TODO" and labels["expected_resume"] == ["cv"]
    assert labels["expected_gaps"] == ["Kotlin services"]
    assert case.resume_cfg["id"] == "cv"
    source = env.tmp / "runs" / json.loads((case.path / "case.json").read_text())["source_run"]
    with pytest.raises(EvalError, match="already exists"):
        add_case(source, tmp_path / "set", resumes=[CV])


def test_add_case_needs_a_copy(env, tmp_path):
    from cvtailor.state import init_run
    from datetime import date
    state = init_run(env.tmp, "Acme", "text", None, [CV], date(2026, 11, 30))
    with pytest.raises(EvalError, match="no resume copy"):
        add_case(Path(state.run_dir), tmp_path / "set", resumes=[CV])


def test_tailor_runs_offline_on_frozen_inputs(env, tmp_path):
    deps, case = make_case(env, tmp_path)
    calls_before = list(env.client.calls)
    model = FakeModel({"tailor": [GOOD_OPS]})
    row = run_step(case, "tailor", AiSettings(), deps, tmp_path / "out", call=model)
    assert row["done"] and row["ops"] == 2 and row["supported"] == 1 and row["dropped"] == 0
    assert [c[0] for c in model.calls] == ["tailor"] and row["model"] == "opus" and row["executor"] == "claude"
    assert env.client.calls == calls_before  # nothing reached the Google client
    assert isinstance(json.loads((tmp_path / "out" / "review.json").read_text())["seconds"], float)
    assert json.loads((tmp_path / "out" / "analysis.json").read_text()) == json.loads(
        (case.path / "analysis.json").read_text())  # the reference analysis, not a new one


def test_analyze_gaps_against_labels(env, tmp_path):
    deps, case = make_case(env, tmp_path, labels={"expected_gaps": ["Kotlin services", "Rust"], "draft": False})
    found = analysis()
    found["requirements"].append({"text": "Kotlin services", "kind": "must", "status": "gap"})
    found["requirements"].append({"text": "Go microservices", "kind": "must", "status": "gap"})
    row = run_step(case, "analyze", AiSettings(), deps, tmp_path / "out", call=FakeModel({"analyze": [found]}))
    assert row["done"] and row["gaps"] == 2 and row["gap_precision"] == 0.5 and row["gap_recall"] == 0.5
    assert row["draft_labels"] is False


def test_route_choice_is_scored(env, tmp_path):
    deps, case = make_case(env, tmp_path, route=True)
    answer = {"choice": "qa", "confidence": "medium", "ranking": ["qa", "cv"], "reason": "close"}
    row = run_step(case, "route", AiSettings(), deps, tmp_path / "out", call=FakeModel({"route": [answer]}))
    assert row["done"] and row["choice"] == "qa" and row["route_correct"] is False and row["expected_in_top2"] is True


def test_extract_and_letter(env, tmp_path):
    from test_checks import VAC
    deps, case = make_case(env, tmp_path)
    deps.profile = PROFILE
    row = run_step(case, "extract", AiSettings(), deps, tmp_path / "x", call=FakeModel({"extract": [VAC]}))
    assert row["done"] and row["must_have"] == 1
    row = run_step(case, "letter", AiSettings(), deps, tmp_path / "l", call=FakeModel({"letter": [letter_dict()]}))
    assert row["done"] and row["letter_ok"] and row["hook"] == "strong" and row["chars"] > 1300
    assert isinstance(json.loads((tmp_path / "l" / "letter_review.json").read_text())["seconds"], float)


def test_offline_client_keeps_the_letter():
    c = OfflineClient({"documentId": "x"})
    doc_id = c.create_doc("CL", "f")
    c.batch_update(doc_id, {"requests": [{"insertText": {"location": {"index": 1}, "text": "Dear team"}}]})
    assert c.letter_text == "Dear team" and c.list_doc_names("f") == set()


def test_variants():
    base = AiSettings()
    v = variants(["tailor"], ["default", "sonnet"], None, base)
    assert [x.label for x in v] == ["claude-opus", "claude-sonnet"]
    v = variants(["extract"], ["default"], "codex", AiSettings(models={"extract": "sonnet"}))
    assert v[0].label == "codex-default" and v[0].settings.command_for("extract")[:2] == ["codex", "exec"]
    with pytest.raises(EvalError, match="unknown step"):
        variants(["review"], [], None, base)


def test_matrix_summary_and_baseline(env, tmp_path):
    deps, case = make_case(env, tmp_path)
    plan = variants(["tailor"], ["sonnet", "opus"], None, AiSettings())
    out = tmp_path / "res"
    rows = run_matrix([case], plan, 2, deps, out, jobs=2, call=FakeModel({"tailor": [GOOD_OPS]}))
    assert len(rows) == 4 and all(r["done"] for r in rows) and (out / "results.jsonl").exists()
    agg = aggregate(rows)
    assert agg[("tailor", "claude-sonnet")]["n"] == 2 and agg[("tailor", "claude-opus")]["ops"] == 2.0
    worse = [dict(r, ops=r["ops"] + 1) for r in load_rows(out)]
    md = summary_md(worse, rows)
    assert "## tailor" in md and "| claude-sonnet |" in md and "(+1.00)" in md
    assert "Labels still drafted" in md


def test_route_is_skipped_without_summaries(env, tmp_path):
    deps, case = make_case(env, tmp_path)
    logs = []
    rows = run_matrix([case], variants(["route"], [], None, AiSettings()), 1, deps, tmp_path / "r",
                      call=FakeModel({}), log=logs.append)
    assert rows == [] and "nothing to choose from" in logs[0]


def test_cli_eval_add_and_report(env, tmp_path, monkeypatch, capsys):
    import cvtailor.cli as cli
    deps = env.make()
    state = finished_run(env, deps)
    monkeypatch.setattr(cli, "load_resumes", lambda repo: [CV])
    assert cli.main(["eval", "add", "--from", state.run_dir, "--set", str(tmp_path / "set")]) == 0
    assert "check labels.yaml" in capsys.readouterr().out
    assert [c.name for c in load_cases(tmp_path / "set")] == [Path(state.run_dir).name]
    (tmp_path / "results.jsonl").write_text(json.dumps({"case": "a", "class": "core", "step": "extract",
                                                        "variant": "claude-sonnet", "done": True, "must_have": 5}))
    assert cli.main(["eval", "report", str(tmp_path / "results.jsonl")]) == 0
    assert "## extract" in capsys.readouterr().out


def test_retries_count_validator_rejections_not_fix_rounds(env, tmp_path):
    import subprocess
    deps, case = make_case(env, tmp_path)
    bad = {"ops": [{"id": 1, "op": "replace", "block": "nope", "new_text": "x", "evidence": ["f-001"]}]}
    answers = iter(['{"verdicts": [{"op": 1, "verdict": "partial", "quote": "now shared", "comment": "c"}]}',
                    '{"verdicts": [{"op": 1, "verdict": "supported"}]}'])
    deps.reviewer_run = lambda cmd, **kw: subprocess.CompletedProcess(cmd, 0, stdout=next(answers), stderr="")
    row = run_step(case, "tailor", AiSettings(), deps, tmp_path / "out",
                   call=FakeModel({"tailor": [bad, GOOD_OPS, GOOD_OPS]}))
    assert row["done"] and row["calls"] == 3 and row["fix_rounds"] == 1 and row["retries"] == 1


def test_case_from_a_vacancy_text(env, tmp_path):
    from cvtailor.evaluation import add_vacancy_case, build_reference
    from test_checks import VAC
    deps, donor = make_case(env, tmp_path)
    case = add_vacancy_case("We need a frontend engineer: React, TypeScript.", "Acme", tmp_path / "set",
                            "far-acme-frontend", "far")
    assert case.resume_id == donor.resume_id and case.has("copy.json") and not case.has("analysis.json")
    assert case.labels["expected_resume"] == [] and case.labels["class"] == "far"
    with pytest.raises(EvalError, match="no reference vacancy.json"):
        run_step(case, "tailor", AiSettings(), deps, tmp_path / "early", call=FakeModel({}))
    found = analysis()
    found["requirements"].append({"text": "React and TypeScript", "kind": "must", "status": "gap"})
    rows = build_reference(case, deps, AiSettings(), tmp_path / "ref",
                           call=FakeModel({"extract": [VAC], "analyze": [found]}))
    assert rows["extract"]["done"] and rows["analyze"]["done"] and case.has("analysis.json")
    assert load_case(case.path).labels["expected_gaps"] == ["React and TypeScript"]
    answer = {"choice": "cv", "confidence": "low", "ranking": ["cv", "qa"], "reason": "nothing fits"}
    (case.path / "route_resumes.json").write_text(json.dumps(ROUTE_ITEMS))
    row = run_step(load_case(case.path), "route", AiSettings(), deps, tmp_path / "r", call=FakeModel({"route": [answer]}))
    assert row["route_correct"] is None and row["confidence"] == "low"  # no right resume for a far vacancy


def test_vacancy_case_needs_a_donor_and_text(env, tmp_path):
    from cvtailor.evaluation import add_vacancy_case
    make_case(env, tmp_path)
    with pytest.raises(EvalError, match="empty"):
        add_vacancy_case("  ", "Acme", tmp_path / "set", "x")
    with pytest.raises(EvalError, match="no case of resume 'nope'"):
        add_vacancy_case("text", "Acme", tmp_path / "set", "x", resume_id="nope")


PUBLIC = Path(__file__).parent.parent / "eval" / "public"


def test_public_candidate_resumes_match_its_facts():
    from cvtailor.evaluation import candidate_resumes
    from cvtailor.facts import check_facts, load_facts, role_map
    from cvtailor.parse import parse_resume
    facts = load_facts(PUBLIC / "candidate" / "facts.json")
    resumes = {c.id: (c, parse_resume(d, c.editable_companies)) for c, d in candidate_resumes(PUBLIC)}
    assert len(resumes) == 3
    report = check_facts(facts, {k: r for k, (_, r) in resumes.items()})
    assert report.problems == [] and not any("not verified" in w for w in report.warnings)
    for c, r in resumes.values():
        assert role_map(facts, r, c.role_map)  # every editable role has its facts role


def test_case_from_a_vacancy_uses_the_set_candidate(env, tmp_path):
    import shutil
    from cvtailor.evaluation import CANDIDATE, add_vacancy_case, with_candidate
    from cvtailor.parse import parse_resume
    shutil.copytree(PUBLIC / CANDIDATE, tmp_path / "set" / CANDIDATE)
    case = add_vacancy_case("QA lead for a bank.", "Bank", tmp_path / "set", "lead-bank", "core", "qa-lead")
    assert case.resume_cfg["doc_id"] == "public-qa-lead" and case.labels["expected_resume"] == ["qa-lead"]
    copy = json.loads((case.path / "copy.json").read_text())
    assert parse_resume(copy, ["fernhill-payments"]).get("title").text.startswith("QA Lead")
    assert [i["cfg"]["id"] for i in json.loads((case.path / "route_resumes.json").read_text())] == [
        "senior-sdet", "qa-platform", "qa-lead"]
    assert load_cases(tmp_path / "set") == [case]  # the candidate folder is not a case
    with pytest.raises(EvalError, match="unknown resume 'nope'"):
        add_vacancy_case("text", "X", tmp_path / "set", "x", resume_id="nope")
    deps = env.make()
    swapped = with_candidate(tmp_path / "set", deps)
    assert swapped.profile.contacts.name == "Mira Santos" and swapped.facts.roles[0].employer == "Fernhill Payments"
    assert with_candidate(tmp_path / "empty", deps) is deps


def test_resume_text_renders_sections_roles_and_skills():
    from cvtailor.docbuilder import from_text
    from cvtailor.parse import parse_resume
    text = ("TITLE: Jane Doe\nSUBTITLE: Senior SDET\nBerlin\n# SUMMARY\nTen years.\n# TECHNICAL SKILLS\n"
            "Development: Python\n# EXPERIENCE\n## Acme | Berlin\n### SDET | 2022 – now\nIntro.\n- one\n  - sub\n")
    doc = from_text(text)
    blocks = {b.id: b for b in parse_resume(doc, ["acme"]).blocks}
    assert blocks["title"].text == "Senior SDET" and blocks["skills.development"].label_len == len("Development: ")
    assert blocks["exp.acme.sdet.intro"].editable and blocks["exp.acme.sdet.b01"].has_children
    para_runs = doc["body"]["content"][7]["paragraph"]["elements"]
    assert para_runs[0]["textRun"]["textStyle"].get("bold") is True


def test_failed_model_call_is_retried_after_a_pause(env, tmp_path):
    from cvtailor.ai import CallRecord
    deps, case = make_case(env, tmp_path)
    good = FakeModel({"tailor": [GOOD_OPS]})
    outcomes = iter([False, True])

    def flaky(step, prompt, inp, out, errors, settings):
        if not next(outcomes):
            return CallRecord(step=step, model="m", ok=False, error="rate limit")
        return good(step, prompt, inp, out, errors, settings)

    pauses = []
    row = run_step(case, "tailor", AiSettings(), deps, tmp_path / "out", call=flaky, sleep=pauses.append)
    assert row["done"] and pauses == [30] and row["calls"] == 1


def test_claude_json_failure_reason_is_reported():
    from cvtailor.executors import error_tail
    out = '{"type":"result","is_error":true,"duration_api_ms":0,"result":"Claude AI usage limit reached"}'
    assert error_tail(out, "") == "Claude AI usage limit reached"


def test_tailor_with_no_edits_is_done(env, tmp_path):
    deps, case = make_case(env, tmp_path)
    row = run_step(case, "tailor", AiSettings(), deps, tmp_path / "out", call=FakeModel({"tailor": [{"ops": []}]}))
    assert row["done"] and row["ops"] == 0 and row["error"] == ""
    assert row["reviewed"] is None and row["unsupported"] == 0  # nothing to review is not a missed review
    assert not (tmp_path / "out" / "letter_result.json").exists()  # stopped before the letter step


def test_runs_without_a_review_stay_out_of_reviewer_metrics():
    from cvtailor.evaluation import _reviewed
    assert _reviewed("codex (after a fix round)") is True
    assert _reviewed("none: timeout after 100s") is False and _reviewed("none: not configured") is False
    assert _reviewed("") is False and _reviewed("none: no edits") is None
    base = {"step": "letter", "variant": "claude-opus", "class": "core", "done": True, "letter_ok": True}
    rows = [dict(base, case="a", flagged=2, reviewed=True, reviewer="codex"),
            dict(base, case="b", flagged=None, reviewed=False, reviewer="none: codex exit 1 (Connection failed)"),
            dict(base, case="c", step="tailor", partial=None, unsupported=None, reviewed=False,
                 reviewer="none: timeout after 100s")]
    agg = aggregate(rows)
    assert agg[("letter", "claude-opus")]["flagged"] == 2.0 and agg[("letter", "claude-opus")]["unreviewed"] == 1
    assert agg[("tailor", "claude-opus")]["unsupported"] is None and agg[("tailor", "claude-opus")]["unreviewed"] == 1
    md = summary_md(rows)
    assert "## Not reviewed" in md and "letter claude-opus b r" in md and "Connection failed" in md
