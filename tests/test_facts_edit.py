import json

import pytest
import yaml

import cvtailor.cli as cli
from cvtailor import facts_edit as fe
from test_facts import facts_data


def _data():
    d = facts_data()
    d["facts"][1]["verified"] = False
    d["facts"][2]["metrics"] = [{"value": "3", "meaning": "teams"}]
    d["facts"][2]["claim"] = "Own the QA platform used by 3 teams."
    d["education"] = [{"id": "edu-001", "title": "CTFL"}]  # outside the schema: must survive a write
    return d


def test_verify_and_undo():
    d = _data()
    assert fe.verify(d, ["f-002", "f-001"]) == 1  # f-001 was verified already
    assert all(f["verified"] for f in d["facts"])
    assert fe.verify(d, ["f-001"], value=False) == 1
    with pytest.raises(fe.EditError, match="unknown fact ids: f-999"):
        fe.verify(d, ["f-999"])


def test_reject_drops_a_skill_left_without_evidence():
    d = _data()
    d["facts"][1]["skills"] = ["Python"]
    assert fe.reject(d, ["f-001"]) == ["Python"]
    assert [f["id"] for f in d["facts"]] == ["f-002", "f-003", "f-004"]
    assert [s["name"] for s in d["skills"]] == ["Git"]  # basic skills need no evidence
    assert d["facts"][0]["skills"] == []  # the dropped skill is gone from the facts too


def test_edit_claim_warns_about_a_number_without_a_metric():
    d = _data()
    assert fe.edit_claim(d, "f-003", "Own the shared QA platform of 3 product teams.") == []
    warned = fe.edit_claim(d, "f-003", "Own the QA platform used by 4 teams.")
    assert d["facts"][2]["claim"] == "Own the QA platform used by 4 teams."  # the person's words: kept
    assert len(warned) == 1 and "number '4'" in warned[0] and "facts metric f-003" in warned[0]


def test_review_and_stats():
    d = _data()
    lines = fe.review(d, unverified=True)
    assert lines[0].startswith("## acme-sdet:") and lines[1].startswith("f-002 [--] achievement: Built plugin two")
    assert len(lines) == 3
    assert "metrics: 3 = teams" in "\n".join(fe.review(d, role="acme-sdet"))
    with pytest.raises(fe.EditError, match="unknown role"):
        fe.review(d, role="nope")
    assert fe.stats(d)[0] == "3 of 4 facts verified, 2 skills"
    assert "<- to review" in fe.stats(d)[1]


def test_write_backs_up_once_a_day_and_validates(tmp_path):
    path = tmp_path / "facts.json"
    path.write_text(json.dumps(_data()))
    d = fe.read(path)
    fe.verify(d, ["f-002"])
    made = fe.write(path, d)
    assert made and (tmp_path / made).exists() and fe.write(path, d) is None  # one backup per day
    assert fe.read(path)["education"] == [{"id": "edu-001", "title": "CTFL"}]
    d["facts"][0]["type"] = "nonsense"
    with pytest.raises(fe.FactsError):
        fe.write(path, d)
    assert fe.read(path)["facts"][0]["type"] != "nonsense"  # nothing written


def test_facts_commands(tmp_path, capsys):
    (tmp_path / "docs").mkdir()
    (tmp_path / "docs" / "facts.json").write_text(json.dumps(_data()))
    (tmp_path / "config.yaml").write_text(yaml.safe_dump({"output_folder_id": "out"}))
    repo = ["--repo", str(tmp_path)]
    assert cli.main(["facts", "review", "--unverified", *repo]) == 0
    assert "f-002 [--]" in capsys.readouterr().out
    assert cli.main(["facts", "verify", "f-002", *repo]) == 0
    assert "1 facts marked verified" in capsys.readouterr().out
    assert cli.main(["facts", "edit", "f-004", "--claim", "Migrated the tests.", "--verify", *repo]) == 0
    assert cli.main(["facts", "reject", "f-999", *repo]) == 1
    assert "unknown fact ids" in capsys.readouterr().out
    assert cli.main(["facts", "stats", *repo]) == 0
    assert capsys.readouterr().out.startswith("4 of 4 facts verified")


BLOCKS = [type("B", (), {"text": t})() for t in (
    "Own the shared test platform of the payments API: test data service, mock providers and CI templates, used by "
    "40 engineers.",
    "Raised automated coverage of payment API endpoints from 40% to 85%.",
    "Senior SDET with 11 years in software testing; I own the shared test platform used by 40 engineers.",
)]


def test_find_paragraph_exact_typography_and_approximate():
    assert fe.find_paragraph(BLOCKS, "used by 40 engineers.") == "used by 40 engineers."  # exact: kept as given
    assert fe.find_paragraph(BLOCKS, "RAISED automated  coverage") == BLOCKS[1].text  # typography: the paragraph
    approx = "Raised automated coverage of the payment API endpoints from 40% to 85 %"
    assert fe.find_paragraph(BLOCKS, approx) == BLOCKS[1].text
    with pytest.raises(fe.EditError, match="no paragraph matches the quote clearly"):
        fe.find_paragraph(BLOCKS, "Built a mobile app in Swift.")
    long = [type("B", (), {"text": t})() for t in (
        "Designed the release process, onboarding guides, load tests and a reporting pipeline for a large program "
        "of teams across regions; ran retros and planning; mentored engineers on testing and landing changes.",
        "Raised automated coverage of payment API endpoints from 40% to 85%.",
    )]
    with pytest.raises(fe.EditError):  # letters scattered over a long paragraph are no match
        fe.find_paragraph(long, "Designed rockets for a lunar landing program.")


def test_link_and_unlink():
    d = _data()
    assert fe.link(d, "f-001", "cv", "Built plugin one, again.") and not fe.link(d, "f-001", "cv", "Built plugin one, again.")
    assert fe.unlink(d, "f-001", "cv", "Built plugin one, again.") == 1
    assert fe.unlink(d, "f-001", "cv") == 1  # every remaining link to that resume
    with pytest.raises(fe.EditError, match="no such link"):
        fe.unlink(d, "f-001", "cv")


def test_metric_must_be_stated_by_the_fact():
    d = _data()
    fe.add_metric(d, "f-003", "3 teams", "teams that use it")
    assert d["facts"][2]["metrics"][-1] == {"value": "3 teams", "meaning": "teams that use it"}
    with pytest.raises(fe.EditError, match="5 is not in the claim"):
        fe.add_metric(d, "f-003", "5 teams", "teams")
    with pytest.raises(fe.EditError, match="has no number"):
        fe.add_metric(d, "f-003", "many teams", "teams")
    fe.remove_metric(d, "f-003", "3 teams")
    with pytest.raises(fe.EditError, match="no metric"):
        fe.remove_metric(d, "f-003", "3 teams")


def test_set_skill():
    d = _data()
    assert fe.set_skill(d, "git", basic=False) == "skill 'Git': no longer basic"
    assert "evidence f-002" in fe.set_skill(d, "Git", evidence=["f-002"])
    assert "Git" in d["facts"][1]["skills"] and d["skills"][1]["evidence"] == ["f-002"]
    assert fe.set_skill(d, "py", remove=True) == "removed skill 'Python'"  # by alias
    assert all("Python" not in f["skills"] for f in d["facts"])
    with pytest.raises(fe.EditError, match="say what to change"):
        fe.set_skill(d, "Git")


def test_link_metric_skill_commands(tmp_path, monkeypatch, capsys):
    from cvtailor.resumes import Layout
    (tmp_path / "docs").mkdir()
    (tmp_path / "docs" / "facts.json").write_text(json.dumps(_data()))
    (tmp_path / "config.yaml").write_text(yaml.safe_dump({"output_folder_id": "out"}))
    (tmp_path / "resumes.yaml").write_text(yaml.safe_dump([{"id": "cv", "label": "SDET", "doc_id": "doc-1"}]))
    parsed = type("P", (), {"blocks": BLOCKS})()
    monkeypatch.setattr(cli, "_google_for_docs", lambda repo, ids: object())
    monkeypatch.setattr(cli, "_read_layout", lambda client, doc_id, ed=None: (Layout([], [], "", parsed), None))
    repo = ["--repo", str(tmp_path)]
    assert cli.main(["facts", "link", "f-003", "--resume", "cv", "--quote",
                     "Raised automated coverage of the payment API endpoints from 40% to 85 %", *repo]) == 0
    assert "linked to cv: 'Raised automated coverage" in capsys.readouterr().out
    assert {"resume_id": "cv", "quote": BLOCKS[1].text} in fe.read(tmp_path / "docs" / "facts.json")["facts"][2]["used_in"]
    assert cli.main(["facts", "link", "f-003", "--resume", "nope", "--quote", "x", *repo]) == 1
    assert cli.main(["facts", "metric", "f-003", "--value", "85%", "--meaning", "coverage", *repo]) == 0
    assert cli.main(["facts", "skill", "Git", "--evidence", "f-003", *repo]) == 0
    assert cli.main(["facts", "link", "f-003", "--resume", "cv", "--remove", *repo]) == 0
    assert "removed 2 link(s) to cv" in capsys.readouterr().out.splitlines()[-1]


def test_metric_matches_the_number_written_another_way():
    d = _data()
    d["facts"][2]["claim"] = "Own the QA platform used by 1,000 engineers in a five-person team."
    fe.add_metric(d, "f-003", "1000 engineers", "platform users")
    fe.add_metric(d, "f-003", "5 people", "team size")
