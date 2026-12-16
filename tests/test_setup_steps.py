import json
import subprocess

import pytest
import yaml
from googleapiclient.errors import HttpError

import cvtailor.cli as cli
import cvtailor.setup_steps as steps
from test_facts import facts_data


def _which(name):
    return f"/bin/{name}"


@pytest.fixture
def repo(tmp_path):
    (tmp_path / "docs").mkdir()
    (tmp_path / "docs" / "facts.json").write_text(json.dumps(facts_data()))
    (tmp_path / "config.yaml").write_text(yaml.safe_dump({"output_folder_id": "out"}))
    (tmp_path / "resumes.yaml").write_text(yaml.safe_dump([{"id": "cv", "label": "SDET", "doc_id": "doc-1"}]))
    (tmp_path / "credentials.json").write_text(json.dumps(
        {"installed": {"client_id": "id", "client_secret": "s", "token_uri": "https://t", "project_id": "p"}}))
    (tmp_path / "token.json").write_text(json.dumps({"scopes": steps.SCOPES}))
    (tmp_path / "profile.yaml").write_text(yaml.safe_dump({"contacts": {"name": "Mira"}, "motivation": [{"id": "platform", "text": "Build platforms."}]}))
    (tmp_path / ".gitignore").write_text("credentials.json\ntoken.json\nconfig.yaml\nresumes.yaml\nprofile.yaml\n"
                                         "runs/\nfacts.json\nfacts_report.md\n*.bak-*\n")
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    return tmp_path


def _by_step(results):
    return {r.step: r for r in results}


def test_offline_all_ok(repo):
    r = _by_step(steps.run_checks(repo, offline=True, which=_which))
    assert [x.step for x in steps.run_checks(repo, offline=True, which=_which)] == [s for s, _, _ in steps.STEPS]
    assert {k: v.status for k, v in r.items()} == {
        "python": "ok", "config": "ok", "model": "ok", "credentials": "ok", "token": "ok", "folder": "skip",
        "resumes": "ok", "facts": "ok", "profile": "ok", "gitignore": "ok"}


def test_missing_files_fail_with_a_fix(repo):
    for name in ("config.yaml", "credentials.json", "token.json", "profile.yaml"):
        (repo / name).unlink()
    r = _by_step(steps.run_checks(repo, offline=True, which=_which))
    assert r["config"].status == "fail" and "config.example.yaml" in r["config"].fix
    assert r["model"].status == "skip" and r["facts"].status == "skip"
    assert r["credentials"].status == "fail" and r["token"].fix == "cvtailor login"
    assert r["profile"].status == "warn"  # the profile is optional: only letters need it


def test_web_client_and_placeholder_folder(repo):
    (repo / "credentials.json").write_text(json.dumps({"web": {"client_id": "id", "client_secret": "s"}}))
    (repo / "config.yaml").write_text(yaml.safe_dump({"output_folder_id": "<drive-folder-id>"}))
    r = _by_step(steps.run_checks(repo, offline=True, which=_which))
    assert r["credentials"].status == "fail" and "'web'" in r["credentials"].message
    assert "s" not in r["credentials"].message.split()  # the secret is never printed
    assert r["config"].status == "fail" and "placeholder" in r["config"].message


def test_missing_model_command(repo):
    r = _by_step(steps.run_checks(repo, offline=True, which=lambda name: None))
    assert r["model"].status == "fail" and "claude" in r["model"].message


def test_tracked_private_file(repo):
    subprocess.run(["git", "-C", str(repo), "add", "-f", "token.json"], check=True)
    r = _by_step(steps.run_checks(repo, offline=True, which=_which))
    assert r["gitignore"].status == "fail" and r["gitignore"].command == "git rm --cached token.json"


def _http_error(status, body):
    resp = type("Resp", (), {"status": status, "reason": ""})()
    return HttpError(resp, json.dumps(body).encode())


def test_disabled_api_gets_the_enable_link():
    exc = _http_error(403, {"error": {"status": "PERMISSION_DENIED", "message": "docs.googleapis.com SERVICE_DISABLED",
                                      "details": [{"metadata": {"consumer": "projects/123"}}]}})
    message, fix = steps.google_error(exc)
    assert "docs.googleapis.com" in message
    assert "https://console.cloud.google.com/apis/library/docs.googleapis.com?project=123" in fix


class _Drive:
    def __init__(self, meta):
        self.meta = meta

    def files(self):
        return self

    def get(self, **kw):
        return self

    def execute(self):
        if isinstance(self.meta, Exception):
            raise self.meta
        return self.meta


def _online_ctx(repo, meta):
    ctx = steps.Ctx(repo, offline=False)
    steps._config(ctx)
    ctx.client = steps.GoogleClient(None, _Drive(meta), set(), "out", sleep=lambda s: None)
    return ctx


def test_folder_checks(repo):
    folder = "application/vnd.google-apps.folder"
    ok = steps._folder(_online_ctx(repo, {"name": "CVs", "mimeType": folder, "capabilities": {"canAddChildren": True}}))
    assert ok.status == "ok"
    ro = steps._folder(_online_ctx(repo, {"name": "CVs", "mimeType": folder, "capabilities": {}}))
    assert ro.status == "fail" and "cannot add files" in ro.message
    gone = steps._folder(_online_ctx(repo, _http_error(404, {"error": {"message": "not found"}})))
    assert gone.status == "fail" and "HTTP 404" in gone.message


def test_doctor_exit_code_and_json(repo, monkeypatch, capsys):
    monkeypatch.setattr(steps.shutil, "which", _which)  # any machine: claude and codex need not be installed
    assert cli.main(["doctor", "--offline", "--json", "--repo", str(repo)]) == 0
    assert {x["step"] for x in json.loads(capsys.readouterr().out)} == {s for s, _, _ in steps.STEPS}
    (repo / "credentials.json").unlink()
    assert cli.main(["doctor", "--offline", "--repo", str(repo)]) == 1
    assert "-> create a Desktop OAuth client" in capsys.readouterr().out


def _r(step, status, fix="", command=""):
    return steps.Result(step, status, f"{step} is {status}", fix, command)


def test_setup_actions():
    ok = [_r("config", "ok"), _r("profile", "warn", "fill in profile.yaml")]
    done = steps.next_setup_action(ok)
    assert done["action"] == "done" and done["warnings"] == ["profile: profile is warn -> fill in profile.yaml"]

    act = steps.next_setup_action([_r("config", "fail", "copy it", "cp -n config.example.yaml config.yaml"),
                                   _r("facts", "fail", "fix", "cvtailor facts check")])
    assert act == {"action": "run", "step": "config", "text": "config is fail. Copy it",
                   "command": "cp -n config.example.yaml config.yaml", "then": "cvtailor setup",
                   "docs": "docs/setup.md#setup-config"}
    # login opens a browser: the user signs in, so it is never a plain `run`
    login = steps.next_setup_action([_r("token", "fail", "cvtailor login", "cvtailor login")])
    assert login["action"] == "user_action" and login["command"] == "cvtailor login"
    assert login["text"].endswith(". cvtailor login")  # a command in the text keeps its case
    assert steps.next_setup_action([_r("credentials", "fail", "download it")])["action"] == "user_action"

    assert steps.next_setup_action(ok, "config") == {"action": "done", "step": "config", "text": "ok: config is ok"}
    assert steps.next_setup_action(ok, "profile")["action"] == "user_action"  # a warn shown on request
    assert "unknown step" in steps.next_setup_action(ok, "nope")["text"]


def test_unfilled_resume_doc_id(repo):
    (repo / "resumes.yaml").write_text(yaml.safe_dump([{"id": "cv", "label": "SDET", "doc_id": "<google-doc-id>"}]))
    r = _by_step(steps.run_checks(repo, offline=True, which=_which))
    assert r["resumes"].status == "fail" and r["resumes"].question == steps.RESUME_QUESTION  # only the example's
    (repo / "resumes.yaml").write_text(yaml.safe_dump([{"id": "cv", "label": "SDET", "doc_id": "doc-1"},
                                                       {"id": "lead", "label": "Lead", "doc_id": "<google-doc-id>"}]))
    r = _by_step(steps.run_checks(repo, offline=True, which=_which))
    assert r["resumes"].status == "fail" and "doc_id not filled in for lead" in r["resumes"].message


def test_setup_command_walks_a_fresh_repo(tmp_path, monkeypatch, capsys):
    """From an empty folder setup asks for the folder link; `setup folder` creates config.yaml with it."""
    root = cli.Path(cli.__file__).resolve().parents[2]
    (tmp_path / "config.example.yaml").write_text((root / "config.example.yaml").read_text())
    monkeypatch.setattr(steps.shutil, "which", _which)
    cli.main(["setup", "--json", "--repo", str(tmp_path)])
    act = json.loads(capsys.readouterr().out)
    assert act["action"] == "ask_user" and act["question"] == steps.FOLDER_QUESTION
    assert act["command"] == "cvtailor setup folder {answer}"
    link = "https://drive.google.com/drive/folders/1AbCdEfGhIjK_lm-no?usp=sharing"
    assert cli.main(["setup", "folder", link, "--repo", str(tmp_path)]) == 0
    out = capsys.readouterr().out
    assert "created config.yaml" in out and "not checked yet" in out  # no token.json: checked later by doctor
    text = (tmp_path / "config.yaml").read_text()
    assert 'output_folder_id: "1AbCdEfGhIjK_lm-no"' in text and "# Copy to config.yaml" in text  # comments kept
    cli.main(["setup", "--json", "--repo", str(tmp_path)])
    assert json.loads(capsys.readouterr().out)["step"] == "credentials"


@pytest.mark.parametrize("link, folder_id", [
    ("https://drive.google.com/drive/folders/1AbCdEfGhIjK?usp=sharing", "1AbCdEfGhIjK"),
    ("https://drive.google.com/drive/u/0/folders/1AbCdEfGhIjK", "1AbCdEfGhIjK"),
    ("https://drive.google.com/open?id=1AbCdEfGhIjK", "1AbCdEfGhIjK"),
    (" 1AbCdEfGhIjK ", "1AbCdEfGhIjK"),
    ("https://docs.google.com/document/d/", None),
    ("my folder", None),
])
def test_folder_id_from(link, folder_id):
    assert steps.folder_id_from(link) == folder_id


def test_set_output_folder_backs_up_and_is_idempotent(repo):
    (repo / "config.yaml").write_text('# mine\noutput_folder_id: "out"\nfacts_path: docs/facts.json\n')
    assert steps.set_output_folder(repo, "out") == "config.yaml already has this folder"
    assert not list(repo.glob("config.yaml.bak-*"))
    said = steps.set_output_folder(repo, "new-folder")
    backups = list(repo.glob("config.yaml.bak-*"))
    assert len(backups) == 1 and backups[0].name in said and 'output_folder_id: "out"' in backups[0].read_text()
    assert (repo / "config.yaml").read_text() == '# mine\noutput_folder_id: "new-folder"\nfacts_path: docs/facts.json\n'


def test_setup_folder_refuses_a_bad_link_or_folder(repo, monkeypatch, capsys):
    assert cli.main(["setup", "folder", "my folder", "--repo", str(repo)]) == 1
    assert "no folder id" in capsys.readouterr().out
    monkeypatch.setattr(cli.GoogleClient, "from_token", classmethod(lambda cls, *a: "client"))
    monkeypatch.setattr(steps, "check_folder", lambda client, fid: steps.Result("folder", "fail", "not a folder", "x"))
    before = (repo / "config.yaml").read_text()
    assert cli.main(["setup", "folder", "1AbCdEfGhIjK", "--repo", str(repo)]) == 1
    assert (repo / "config.yaml").read_text() == before  # a failed check writes nothing


def test_backups_must_be_ignored_and_fix_adds_them(repo, capsys):
    (repo / ".gitignore").write_text("credentials.json\ntoken.json\nconfig.yaml\nresumes.yaml\nprofile.yaml\nruns/\n")
    r = _by_step(steps.run_checks(repo, offline=True, which=_which))
    assert r["gitignore"].status == "fail" and r["gitignore"].command == "cvtailor setup gitignore --fix"
    assert "*.bak-*" in r["gitignore"].message and "facts_report.md" in r["gitignore"].message
    assert cli.main(["setup", "gitignore", "--repo", str(repo)]) == 1  # without --fix: only reported
    assert cli.main(["setup", "gitignore", "--fix", "--repo", str(repo)]) == 0
    assert "added to .gitignore: facts_report.md, *.bak-*, docs/facts.json" in capsys.readouterr().out
    assert cli.main(["setup", "gitignore", "--repo", str(repo)]) == 0
    assert _by_step(steps.run_checks(repo, offline=True, which=_which))["gitignore"].status == "ok"


def test_every_step_has_a_docs_section():
    doc = (cli.Path(cli.__file__).resolve().parents[2] / "docs" / "setup.md").read_text()
    for step, _, _ in steps.STEPS:
        assert f'<a id="setup-{step}"></a>' in doc, f"docs/setup.md has no section for setup step {step!r}"
    act = steps.next_setup_action([_r("token", "fail", "cvtailor login", "cvtailor login")])
    assert act["docs"] == "docs/setup.md#setup-token"


class _Docs:
    def __init__(self, error):
        self.error = error

    def get_doc(self, doc_id):
        raise self.error


@pytest.mark.parametrize("error, fix", [
    (_http_error(404, {"error": {"message": "not found"}}), "share it with the account you signed in with"),
    (_http_error(403, {"error": {"message": "docs.googleapis.com SERVICE_DISABLED"}}),
     "enable it: https://console.cloud.google.com/apis/library/docs.googleapis.com"),
])
def test_unreadable_resume_waits_for_the_user(repo, error, fix):
    ctx = steps.Ctx(repo, offline=False)
    steps._config(ctx)
    ctx.client = _Docs(error)
    resumes = steps._resumes(ctx)
    assert resumes.status == "fail" and resumes.fix.startswith(fix)
    assert resumes.fix.endswith(", then cvtailor resumes check")
    act = steps.next_setup_action([resumes])
    assert act["action"] == "user_action"  # running `resumes check` again would not fix it: the agent would loop
    facts = steps._facts(ctx)  # the unread resume is not reported again as an unknown one in every quote
    assert facts.status == "ok", facts.message
