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
    (tmp_path / "profile.yaml").write_text(yaml.safe_dump({"contacts": {"name": "Mira"}}))
    (tmp_path / ".gitignore").write_text("credentials.json\ntoken.json\nconfig.yaml\nresumes.yaml\nprofile.yaml\n"
                                         "runs/\nfacts.json\n")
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
    assert r["gitignore"].status == "fail" and "git rm --cached token.json" in r["gitignore"].fix


def _http_error(status, body):
    resp = type("Resp", (), {"status": status, "reason": ""})()
    return HttpError(resp, json.dumps(body).encode())


def test_disabled_api_gets_the_enable_link():
    exc = _http_error(403, {"error": {"status": "PERMISSION_DENIED", "message": "docs.googleapis.com SERVICE_DISABLED",
                                      "details": [{"metadata": {"consumer": "projects/123"}}]}})
    message, fix = steps._google_error(exc)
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
