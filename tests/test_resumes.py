import pytest
import yaml

import cvtailor.cli as cli
from conftest import resume_elements
from cvtailor.resumes import add_entry, check_layout, doc_id_from, new_entry
from cvtailor.setup_steps import backup
from docbuilder import doc, para


def _text(e):
    return "".join(t for t, _ in e["runs"])


def _without(elements, *texts):
    return [e for e in elements if _text(e) not in texts]


def test_good_resume():
    layout = check_layout(doc(*resume_elements()))
    assert not layout.problems and not layout.warnings
    assert layout.summary == "2 companies, 3 roles, 6 bullets"


def test_parser_error_gets_a_docs_hint():
    els = _without(resume_elements(), "TECHNICAL SKILLS", "Development: Python", "Testing: pytest")
    layout = check_layout(doc(*els))
    assert layout.parsed is None and "missing section: TECHNICAL SKILLS" in layout.problems[0]
    assert "Heading 1" in layout.problems[0]


def test_typed_bullets_and_missing_headings_are_warnings():
    els = [e if _text(e) != "Built plugin one." else para("- Built plugin one.") for e in resume_elements()]
    els = [e if _text(e) != "Globex" else para("Globex") for e in els]  # company as plain text
    w = " | ".join(check_layout(doc(*els)).warnings)
    assert "look like bullets but are not a list, first: '- Built plugin one.'" in w
    assert "Bullets & numbering" in w
    no_roles = [e if e.get("style") != "HEADING_3" else para(_text(e)) for e in resume_elements()]
    assert any("has no roles" in x for x in check_layout(doc(*no_roles)).warnings)


@pytest.mark.parametrize("link, doc_id", [
    ("https://docs.google.com/document/d/1AbCdEfGhIjKlMnOpQrStUv/edit?tab=t.0", "1AbCdEfGhIjKlMnOpQrStUv"),
    ("https://docs.google.com/document/u/1/d/1AbCdEfGhIjKlMnOpQrStUv/edit", "1AbCdEfGhIjKlMnOpQrStUv"),
    ("1AbCdEfGhIjKlMnOpQrStUv", "1AbCdEfGhIjKlMnOpQrStUv"),
    ("https://drive.google.com/drive/folders/1AbC", None),
    ("my resume", None),
])
def test_doc_id_from(link, doc_id):
    assert doc_id_from(link) == doc_id


def test_new_entry_from_the_subtitle():
    parsed = check_layout(doc(*resume_elements())).parsed
    assert new_entry("d1", parsed, None, None, None) == {
        "id": "senior-sdet", "label": "Senior SDET", "doc_id": "d1",
        "target_role": "Senior SDET | Test Infrastructure"}
    assert new_entry("d1", parsed, "QA Lead", "lead", "QA lead")["id"] == "lead"
    no_subtitle = check_layout(doc(*[e for e in resume_elements() if e.get("style") != "SUBTITLE"])).parsed
    with pytest.raises(ValueError, match="--label"):
        new_entry("d1", no_subtitle, None, None, None)


def test_add_entry(tmp_path):
    path = tmp_path / "resumes.yaml"
    assert add_entry(path, {"id": "a", "label": "A", "doc_id": "d1"}, backup) == "created resumes.yaml"
    said = add_entry(path, {"id": "b", "label": "B", "doc_id": "d2"}, backup)
    assert "added" in said and len(list(tmp_path.glob("resumes.yaml.bak-*"))) == 1
    assert [e["id"] for e in yaml.safe_load(path.read_text())] == ["a", "b"]
    assert path.read_text().startswith("# Base resumes")  # comments kept

    example = tmp_path / "example.yaml"
    example.write_text("# from the example\n- id: x\n  label: X\n  doc_id: \"<google-doc-id>\"\n")
    assert "replaced the example entries" in add_entry(example, {"id": "a", "label": "A", "doc_id": "d1"}, backup)
    assert [e["id"] for e in yaml.safe_load(example.read_text())] == ["a"]


class _Client:
    def __init__(self, document):
        self.document = document

    def get_doc(self, doc_id):
        return self.document


def test_resumes_add_command(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(cli, "_google_for_docs", lambda repo, ids: _Client(doc(*resume_elements())))
    link = "https://docs.google.com/document/d/1AbCdEfGhIjKlMnOpQrStUv/edit"
    assert cli.main(["resumes", "add", link, "--repo", str(tmp_path)]) == 0
    assert "created resumes.yaml" in capsys.readouterr().out
    assert cli.main(["resumes", "add", link, "--repo", str(tmp_path)]) == 1  # the same document twice
    assert "already in resumes.yaml as 'senior-sdet'" in capsys.readouterr().out
    # a resume that cannot be parsed is not added
    broken = _without(resume_elements(), "SUMMARY", "Senior SDET with 10 years in testing.")
    monkeypatch.setattr(cli, "_google_for_docs", lambda repo, ids: _Client(doc(*broken)))
    assert cli.main(["resumes", "add", "1ZyXwVuTsRqPoNmLkJiHgFe", "--id", "other", "--repo", str(tmp_path)]) == 1
    assert "Not added" in capsys.readouterr().out
    assert [e["id"] for e in yaml.safe_load((tmp_path / "resumes.yaml").read_text())] == ["senior-sdet"]
