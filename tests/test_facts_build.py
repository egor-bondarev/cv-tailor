import json
import subprocess
from pathlib import Path

import yaml

import cvtailor.cli as cli
from conftest import resume_elements
from cvtailor import facts_build as fb
from cvtailor.config import Config
from cvtailor.resumes import check_layout
from docbuilder import doc

ROOT = Path(__file__).resolve().parents[1]


def _resumes():
    return {"cv": check_layout(doc(*resume_elements())).parsed}


def _draft():
    return {
        "schema_version": 1,
        "roles": [{"id": "acme-sdet", "employer": "Acme", "title": "Senior SDET", "employer_description": "B2B"}],
        "facts": [
            {"id": "f-001", "role_id": "acme-sdet", "type": "built", "claim": "Built plugin one.", "metrics": [],
             "skills": ["Python", "Rust"], "tags": ["plugins"], "sources": ["resume:cv"], "confidence": "stated",
             "verified": True, "notes": "",
             "used_in": [{"resume_id": "cv", "quote": "Built plugin one."},
                         {"resume_id": "cv", "quote": "Built plugin seven."}]},
            {"id": "f-002", "role_id": "acme-sdet", "type": "scope", "claim": "Own the QA platform used by 3 teams.",
             "metrics": [], "skills": [], "tags": ["platform"], "sources": ["resume:cv"], "confidence": "stated",
             "verified": False, "notes": "", "used_in": []},
        ],
        "skills": [{"name": "Python", "evidence": ["f-001", "f-099"]}],
        "report": "## Conflicts\nnone",
    }


class Claude:
    """A fake `claude -p --output-format json` that answers with `answer` and records the message."""

    def __init__(self, answer: str):
        self.answer, self.messages = answer, []

    def __call__(self, command, input, **kw):
        self.messages.append(input)
        out = json.dumps({"type": "result", "result": self.answer, "usage": {"input_tokens": 9000, "output_tokens": 800},
                          "total_cost_usd": 0.5})
        return subprocess.CompletedProcess(command, 0, out, "")


def test_prompt_is_the_manual_one_narrowed():
    text = fb.prompt(ROOT)
    assert text.startswith("You are building a structured, verifiable fact base")
    assert "## Prompt (copy from here)" not in text and "`report`" in text


def test_pack_has_every_resume_and_the_master():
    p = fb.pack(_resumes(), None)
    assert "(none: use the resumes as the only source)" in p and "## RESUME resume_id=cv" in p
    assert "Built plugin one." in p
    assert fb.pack(_resumes(), "My master CV").startswith("## MASTER_CV\n\nMy master CV")


def test_build_cleans_links_and_keeps_claims():
    run = Claude(json.dumps(_draft()))
    built = fb.build(ROOT, Config(output_folder_id="out"), _resumes(), None, 60, run)
    d = built.data
    assert built.report == "## Conflicts\nnone" and "report" not in d
    assert all(f["verified"] is False for f in d["facts"])  # a draft: the model's `true` is not trusted
    assert d["facts"][0]["used_in"] == [{"resume_id": "cv", "quote": "Built plugin one."}]
    assert d["facts"][0]["skills"] == ["Python"] and d["skills"][0]["evidence"] == ["f-001"]
    assert d["roles"][0]["employer_description"] == "B2B"  # fields outside the schema are kept
    assert len(built.cleaned) == 3
    # the number with no metric is the person's to fix: reported, the claim untouched
    assert any("number '3'" in w for w in built.warnings) and "by 3 teams" in d["facts"][1]["claim"]
    assert built.usage["output_tokens"] == 800
    assert "Built plugin one." in run.messages[0] and "You are building" in run.messages[0]


def test_build_reports_an_unreadable_answer(monkeypatch):
    monkeypatch.setattr("cvtailor.reviewer._sleep", lambda s: None)
    built = fb.build(ROOT, Config(output_folder_id="out"), _resumes(), None, 60, Claude('{"facts": [cut off'))
    assert built.data is None and "unreadable" in built.status


def _repo(tmp_path, facts=None):
    (tmp_path / "prompts").mkdir()
    (tmp_path / "prompts" / "build_facts.md").write_text((ROOT / "prompts" / "build_facts.md").read_text())
    (tmp_path / "config.yaml").write_text(yaml.safe_dump({"output_folder_id": "out"}))
    (tmp_path / "resumes.yaml").write_text(yaml.safe_dump([{"id": "cv", "label": "SDET", "doc_id": "doc-1"}]))
    if facts is not None:
        (tmp_path / "docs").mkdir()
        (tmp_path / "docs" / "facts.json").write_text(json.dumps(facts))
    return ["--repo", str(tmp_path)]


class _Client:
    def get_doc(self, doc_id):
        return doc(*resume_elements())


def test_facts_build_command(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(cli, "_google_for_docs", lambda repo, ids: _Client())
    monkeypatch.setattr(fb, "build", lambda repo, cfg, resumes, master, timeout: fb.Built(
        data={k: v for k, v in _draft().items() if k != "report"}, report="r", usage={"output_tokens": 800}))
    repo = _repo(tmp_path)
    assert cli.main(["facts", "build", *repo]) == 0
    out = capsys.readouterr().out
    assert "wrote" in out and "2 facts (all unverified)" in out and "facts review --unverified" in out
    assert "model output: 800 tokens" in out
    assert (tmp_path / "docs" / "facts_report.md").read_text() == "r\n"


def test_facts_build_keeps_a_reviewed_file(tmp_path, monkeypatch, capsys):
    repo = _repo(tmp_path, facts={"facts": [{"id": "f-001", "verified": True}]})
    assert cli.main(["facts", "build", *repo]) == 1
    assert "has 1 verified facts" in capsys.readouterr().out
