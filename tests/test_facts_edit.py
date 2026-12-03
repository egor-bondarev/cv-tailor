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


def test_edit_claim_keeps_numbers_honest():
    d = _data()
    fe.edit_claim(d, "f-003", "Own the shared QA platform of 3 product teams.")
    assert d["facts"][2]["claim"] == "Own the shared QA platform of 3 product teams."
    with pytest.raises(fe.EditError, match="number '4'"):
        fe.edit_claim(d, "f-003", "Own the QA platform used by 4 teams.")
    assert d["facts"][2]["claim"] == "Own the shared QA platform of 3 product teams."  # unchanged on refusal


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
