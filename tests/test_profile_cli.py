from pathlib import Path

import pytest
import yaml

import cvtailor.cli as cli
from cvtailor import profile as pf
from cvtailor.config import ConfigError

EXAMPLE = (Path(__file__).resolve().parents[1] / "profile.example.yaml").read_text()


def test_init_text_drops_the_example_person():
    text = pf.init_text(EXAMPLE)
    p = pf.Profile.model_validate(yaml.safe_load(text))
    assert p.contacts == pf.Contacts() and p.motivation == [] and p.relocation is None
    assert "Jane" not in text and "jane@example.com" not in text
    assert "# relocation:" in text and "never invents motivation" in text  # comments kept for guidance
    assert text.startswith("# Your profile (git-ignored).")


def test_set_motivation_keeps_the_rest_of_the_file():
    text = ("contacts:\n  name: \"Mira\"\n\n# what I want\nmotivation:\n  - id: a\n    text: First.\n\n"
            "# where I live\nrelocation:\n  base: Lisbon\n")
    new = pf.set_motivation(text, [{"id": "a", "text": "First."}, {"id": "b", "text": 'Say "why": clearly.'}])
    assert new.startswith('contacts:\n  name: "Mira"\n\n# what I want\nmotivation:\n')
    assert new.endswith("\n\n# where I live\nrelocation:\n  base: Lisbon\n")
    assert yaml.safe_load(new)["motivation"][1] == {"id": "b", "text": 'Say "why": clearly.'}
    assert yaml.safe_load(pf.set_motivation(new, []))["motivation"] == []
    with pytest.raises(ConfigError, match="duplicate"):
        pf.set_motivation(text, [{"id": "a", "text": "x"}, {"id": "a", "text": "y"}])
    with pytest.raises(ConfigError, match="lowercase"):
        pf.set_motivation(text, [{"id": "Bad Id", "text": "x"}])
    assert "motivation:\n  - id: c" in pf.set_motivation("contacts: {}\n", [{"id": "c", "text": "x"}])


def test_motivation_id():
    assert pf.motivation_id("Build test infrastructure other engineers rely on.") == "build-test-infrastructure-other"
    assert pf.motivation_id("…") == "item"


def test_profile_commands(tmp_path, capsys):
    (tmp_path / "profile.example.yaml").write_text(EXAMPLE)
    repo = ["--repo", str(tmp_path)]
    assert cli.main(["profile", "init", *repo]) == 0
    assert cli.main(["profile", "init", *repo]) == 0 and "nothing changed" in capsys.readouterr().out
    assert cli.main(["profile", "motivation", "add", "--text", "Build platforms people rely on.", *repo]) == 0
    assert "added motivation 'build-platforms-people-rely'" in capsys.readouterr().out
    assert cli.main(["profile", "motivation", "add", "--text", "Build platforms people rely on again.", *repo]) == 1
    assert cli.main(["profile", "motivation", "remove", "nope", *repo]) == 1
    capsys.readouterr()
    assert cli.main(["profile", "check", *repo]) == 0
    out = capsys.readouterr().out
    assert "contacts filled: none" in out and "motivation: 1 items" in out and "no name" in out
    assert cli.main(["profile", "motivation", "remove", "build-platforms-people-rely", *repo]) == 0
    assert len(list(tmp_path.glob("profile.yaml.bak-*"))) == 2  # two changes, two copies, even in one second


def test_set_name_changes_only_that_line():
    text = '# top\ncontacts:\n  name: ""\n  email: "a@b.c"\n\n# what I want\nmotivation: []\n'
    new = pf.set_name(text, "  Mira   Santos ")
    assert new == text.replace('name: ""', 'name: "Mira Santos"')
    assert 'contacts:\n  name: "Mira"\n  email: x' in pf.set_name("contacts:\n  email: x\n", "Mira")
    assert pf.set_name("motivation: []\n", "Mira").endswith('contacts:\n  name: "Mira"\n')
    with pytest.raises(ConfigError, match="empty"):
        pf.set_name(text, " ")
    with pytest.raises(ConfigError, match="one line"):
        pf.set_name("contacts: {email: x}\n", "Mira")


def test_profile_name_command(tmp_path, capsys):
    (tmp_path / "profile.example.yaml").write_text(EXAMPLE)
    repo = ["--repo", str(tmp_path)]
    assert cli.main(["profile", "init", *repo]) == 0
    assert cli.main(["profile", "name", "Mira Santos", *repo]) == 0
    assert pf.load_profile(tmp_path / "profile.yaml").contacts.name == "Mira Santos"
    assert len(list(tmp_path.glob("profile.yaml.bak-*"))) == 1
