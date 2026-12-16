"""Setup steps and their checks: one list that `cvtailor doctor` runs (v2 V9).

Each check reads the local files and, unless offline, Google, and returns one `Result` per step with one line of
what to do. A check never prints a secret: credentials.json and token.json are read only for their shape.
"""

from __future__ import annotations

import json
import re
import shutil
import socket
import subprocess
import sys
from dataclasses import asdict, dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Callable

from googleapiclient.errors import HttpError

from cvtailor.config import Config, ConfigError, ResumeConfig, load_config, load_resumes
from cvtailor.facts import FactsError, check_facts, load_facts
from cvtailor.google_api import SCOPES, AuthRequired, GoogleClient
from cvtailor.profile import load_profile
from cvtailor.resumes import check_layout

NETWORK_TIMEOUT_S = 20
MIN_PYTHON = (3, 11)
# (a path to test, the .gitignore line that covers it): the files that hold secrets or private data. Backups of
# them (<name>.bak-<time>, made by the commands that change them) hold the same data.
PRIVATE = (("credentials.json", "credentials.json"), ("token.json", "token.json"), ("config.yaml", "config.yaml"),
           ("resumes.yaml", "resumes.yaml"), ("profile.yaml", "profile.yaml"), ("runs/", "runs/"),
           ("facts_report.md", "facts_report.md"), ("config.yaml.bak-0", "*.bak-*"))


@dataclass
class Result:
    step: str
    status: str  # ok | warn | fail | skip
    message: str
    fix: str = ""  # what to do, for a person
    command: str = ""  # the shell command that fixes or diagnoses it, when there is one
    question: str = ""  # asked first when the command needs the user's answer, put in place of {answer}


@dataclass
class Ctx:
    repo: Path
    offline: bool
    which: Callable[[str], str | None] = shutil.which
    cfg: Config | None = None
    resume_cfgs: list[ResumeConfig] | None = None
    client: GoogleClient | None = None
    resumes: dict = field(default_factory=dict)  # resume id -> ParsedResume, for the facts check


def _python(ctx: Ctx) -> Result:
    v = sys.version_info
    if v[:2] < MIN_PYTHON:
        return Result("python", "fail", f"Python {v.major}.{v.minor}", "install Python 3.11 or newer, then "
                      "python3 scripts/bootstrap.py")
    return Result("python", "ok", f"Python {v.major}.{v.minor}.{v.micro}")


FOLDER_QUESTION = ("Which Google Drive folder should the tailored copies go to? Paste its link "
                   "(open the folder in Drive and copy the address).")


def _config(ctx: Ctx) -> Result:
    ask = dict(command="cvtailor setup folder {answer}", question=FOLDER_QUESTION)
    if not (ctx.repo / "config.yaml").exists():
        return Result("config", "fail", "config.yaml not found",
                      "cvtailor setup folder <Drive folder link> creates it from config.example.yaml", **ask)
    try:
        ctx.cfg = load_config(ctx.repo)
    except ConfigError as exc:
        return Result("config", "fail", str(exc), "fix config.yaml; config.example.yaml shows every field")
    if ctx.cfg.output_folder_id.startswith("<"):
        ctx.cfg = None
        return Result("config", "fail", "output_folder_id is still the placeholder",
                      "cvtailor setup folder <Drive folder link>", **ask)
    return Result("config", "ok", "config.yaml")


def _model(ctx: Ctx) -> Result:
    if ctx.cfg is None:
        return Result("model", "skip", "needs config.yaml")
    from cvtailor.ai import AI_STEPS
    from cvtailor.reviewer import resolve_reviewer
    commands = sorted({ctx.cfg.ai.command_for(s)[0] for s in AI_STEPS})
    missing = [c for c in commands if not ctx.which(c)]
    if missing:
        return Result("model", "fail", f"not found: {', '.join(missing)}",
                      "install it, or pick another ai.executor in config.yaml (claude, codex, antigravity)")
    reviewer = resolve_reviewer(ctx.cfg, ctx.which)
    if reviewer is None and ctx.cfg.second_reviewer != "none":
        return Result("model", "warn", f"{', '.join(commands)}; second reviewer not found, edits go unreviewed",
                      "install codex, or set second_reviewer in config.yaml")
    return Result("model", "ok", ", ".join(commands) + (f"; reviewer {reviewer.name}" if reviewer else ""))


def _credentials(ctx: Ctx) -> Result:
    path = ctx.repo / "credentials.json"
    fix = "create a Desktop OAuth client and save its JSON as credentials.json (docs/google-setup.md)"
    if not path.exists():
        return Result("credentials", "fail", "credentials.json not found", fix)
    try:
        data = json.loads(path.read_text())
    except (json.JSONDecodeError, UnicodeDecodeError):
        return Result("credentials", "fail", "credentials.json is not JSON", fix)
    if "installed" not in data:
        kind = next(iter(data), "none") if isinstance(data, dict) else "none"
        return Result("credentials", "fail", f"client type is {kind!r}, not Desktop ('installed')", fix)
    missing = [k for k in ("client_id", "client_secret", "token_uri") if not data["installed"].get(k)]
    if missing:
        return Result("credentials", "fail", f"credentials.json lacks {', '.join(missing)}", fix)
    return Result("credentials", "ok", f"Desktop client of project {data['installed'].get('project_id', '?')}")


def _token(ctx: Ctx) -> Result:
    path = ctx.repo / "token.json"
    if not path.exists():
        return Result("token", "fail", "not signed in to Google", "cvtailor login", "cvtailor login")
    try:
        scopes = set(json.loads(path.read_text()).get("scopes") or [])
    except (json.JSONDecodeError, UnicodeDecodeError):
        return Result("token", "fail", "token.json is broken", "cvtailor login", "cvtailor login")
    if scopes and not set(SCOPES) <= scopes:
        return Result("token", "fail", "token lacks the Docs or Drive scope", "cvtailor login", "cvtailor login")
    if ctx.offline:
        return Result("token", "ok", "token.json present (not refreshed: offline)")
    if ctx.cfg is None:
        return Result("token", "skip", "needs config.yaml")
    try:
        allowed = {r.doc_id for r in load_resumes(ctx.repo)}
    except ConfigError:
        allowed = set()
    try:
        ctx.client = GoogleClient.from_token(ctx.repo, allowed, ctx.cfg.output_folder_id)
    except AuthRequired as exc:
        if "invalid_grant" in str(exc):  # an app in Testing mode gets a refresh token for 7 days
            return Result("token", "fail", "sign-in expired or revoked (Testing-mode apps sign out after 7 days)",
                          "cvtailor login", "cvtailor login")
        return Result("token", "fail", str(exc), "cvtailor login", "cvtailor login")
    except OSError as exc:
        return Result("token", "fail", f"cannot reach Google ({exc})", "check the network, then run doctor again")
    return Result("token", "ok", "token refreshes")


def google_error(exc: Exception) -> tuple[str, str]:
    """A message and a fix for a failed Google call; a disabled API gets the link to enable it."""
    content = (getattr(exc, "content", b"") or b"").decode("utf-8", "replace")
    if "accessNotConfigured" in content or "SERVICE_DISABLED" in content:
        api = "docs.googleapis.com" if "docs.googleapis.com" in content else "drive.googleapis.com"
        project = ""
        try:
            details = json.loads(content)["error"]["details"]
            project = next((d["metadata"].get("consumer", "").split("/")[-1] for d in details
                            if d.get("metadata", {}).get("consumer")), "")
        except (ValueError, KeyError, TypeError):
            pass
        link = f"https://console.cloud.google.com/apis/library/{api}" + (f"?project={project}" if project else "")
        return f"{api} is not enabled in the Google Cloud project", f"enable it: {link} (it takes a minute to apply)"
    status = getattr(getattr(exc, "resp", None), "status", None)
    if status in (403, 404):
        return f"no access (HTTP {status})", "share it with the account you signed in with, or fix the id"
    return f"Google call failed ({exc})", "run doctor again; if it repeats, check the network"


def _folder(ctx: Ctx) -> Result:
    if ctx.offline:
        return Result("folder", "skip", "offline")
    if ctx.client is None:
        return Result("folder", "skip", "needs config.yaml" if ctx.cfg is None else "needs a working token")
    return check_folder(ctx.client, ctx.cfg.output_folder_id)


def check_folder(client: GoogleClient, folder_id: str) -> Result:
    try:
        meta = client._call(client.drive.files().get(
            fileId=folder_id, fields="name,mimeType,capabilities/canAddChildren", supportsAllDrives=True))
    except (HttpError, OSError) as exc:
        message, fix = google_error(exc)
        return Result("folder", "fail", f"output folder: {message}", fix)
    if meta.get("mimeType") != "application/vnd.google-apps.folder":
        return Result("folder", "fail", f"{meta.get('name')!r} is not a folder",
                      "give the link of a Drive folder: cvtailor setup folder <Drive folder link>")
    if not meta.get("capabilities", {}).get("canAddChildren"):
        return Result("folder", "fail", f"cannot add files to {meta.get('name')!r}",
                      "pick a folder you own or can edit: cvtailor setup folder <Drive folder link>")
    return Result("folder", "ok", f"output folder {meta.get('name')!r}")


RESUME_QUESTION = ("Paste the link of a base resume in Google Docs (one per target role; you can add more "
                   "later with `cvtailor resumes add`).")


def _resumes(ctx: Ctx) -> Result:
    ask = dict(command="cvtailor resumes add {answer}", question=RESUME_QUESTION)
    if not (ctx.repo / "resumes.yaml").exists():
        return Result("resumes", "fail", "resumes.yaml not found", "cvtailor resumes add <Google Doc link>", **ask)
    try:
        ctx.resume_cfgs = load_resumes(ctx.repo)
    except ConfigError as exc:
        return Result("resumes", "fail", str(exc), "fix resumes.yaml; resumes.example.yaml shows every field")
    unfilled = [r.id for r in ctx.resume_cfgs if r.doc_id.startswith("<")]
    if not ctx.resume_cfgs or len(unfilled) == len(ctx.resume_cfgs):
        return Result("resumes", "fail", "resumes.yaml lists no resumes", "cvtailor resumes add <Google Doc link>",
                      **ask)
    if unfilled:
        return Result("resumes", "fail", f"doc_id not filled in for {', '.join(unfilled)}",
                      "set doc_id in resumes.yaml to the part of the Google Doc URL between /d/ and /edit, "
                      "or remove the entries you do not use")
    if ctx.offline:
        return Result("resumes", "ok", f"{len(ctx.resume_cfgs)} in resumes.yaml (not opened: offline)")
    if ctx.client is None:
        return Result("resumes", "skip", "needs a working token")
    problems, warnings, fixes = [], [], []
    for r in ctx.resume_cfgs:
        try:
            layout = check_layout(ctx.client.get_doc(r.doc_id), r.editable_companies)
        except (HttpError, OSError) as exc:
            message, fix = google_error(exc)
            problems.append(f"{r.id}: {message}")
            fixes.append(fix)
            continue
        if layout.problems:
            fixes.append("fix the layout in Google Docs")
        problems += [f"{r.id}: {p}" for p in layout.problems]
        warnings += [f"{r.id}: {w}" for w in layout.warnings]
        if layout.parsed:
            ctx.resumes[r.id] = layout.parsed
    if problems:
        return Result("resumes", "fail", "; ".join(problems),
                      "; ".join(dict.fromkeys(fixes)) + ", then cvtailor resumes check", "cvtailor resumes check")
    if warnings:
        return Result("resumes", "warn", "; ".join(warnings), "fix it in Google Docs, then cvtailor resumes check")
    return Result("resumes", "ok", f"{len(ctx.resume_cfgs)} resumes open and parse")


def _facts(ctx: Ctx) -> Result:
    if ctx.cfg is None:
        return Result("facts", "skip", "needs config.yaml")
    path = ctx.repo / ctx.cfg.facts_path
    try:
        facts = load_facts(path)
    except FileNotFoundError:
        return Result("facts", "fail", f"{ctx.cfg.facts_path} not found",
                      "draft it with the model from your resumes (several minutes); add --extra <file> if you have "
                      "a master CV or a LinkedIn export", "cvtailor facts build")
    except FactsError as exc:
        return Result("facts", "fail", str(exc), "fix the file, then cvtailor facts check",
                      "cvtailor facts check")
    # a resume that did not open is the resumes step's problem: its quotes are not "unknown resume" here
    unread = bool(ctx.resume_cfgs) and len(ctx.resumes) < len(ctx.resume_cfgs)
    report = check_facts(facts, ctx.resumes or None, partial=unread)
    s = report.stats
    summary = f"{s['facts']} facts, {s['verified']} verified"
    if report.problems:
        return Result("facts", "fail", f"{summary}; {len(report.problems)} problem{'s' * (len(report.problems) != 1)}, first: {report.problems[0]}",
                      "fix them: each line of cvtailor facts check names its command", "cvtailor facts check")
    review = "review them role by role, then cvtailor facts verify / reject / edit"
    if not s["verified"]:
        return Result("facts", "fail", f"{summary}: runs use only verified facts, so they cannot edit anything",
                      review, "cvtailor facts review --unverified")
    if s["verified"] < s["facts"]:
        return Result("facts", "warn", f"{summary}: {s['facts'] - s['verified']} wait for review and are not used",
                      review, "cvtailor facts review --unverified")
    return Result("facts", "ok", summary)


def _profile(ctx: Ctx) -> Result:
    path = ctx.repo / (ctx.cfg.profile_path if ctx.cfg else "profile.yaml")
    try:
        profile = load_profile(path)
    except ConfigError as exc:
        return Result("profile", "fail", str(exc), f"fix {path.name}")
    if profile is None:
        return Result("profile", "warn", f"{path.name} not found: letters go without contacts and motivation",
                      "cvtailor profile init, then cvtailor profile name '<your name>'", "cvtailor profile init")
    if not profile.contacts.name.strip():
        return Result("profile", "warn", "no name in contacts: the letter goes unsigned",
                      "cvtailor profile name '<your name>' (contacts never go to a model)")
    if not profile.motivation:
        return Result("profile", "warn", "no motivation: the letter cannot say why this company",
                      "add what you look for in work, one item each",
                      "cvtailor profile motivation add --text {answer}",
                      "What do you look for in work? One concrete thing per answer, e.g. 'Build test infrastructure "
                      "other engineers rely on.' You can add more later.")
    return Result("profile", "ok", path.name)


def gitignore_state(repo: Path, cfg: Config | None) -> tuple[list[str], list[str]] | str:
    """(.gitignore lines missing, private files tracked by git), or why it cannot be checked."""
    paths = (cfg.facts_path, cfg.profile_path) if cfg else \
        (Config.model_fields["facts_path"].default, Config.model_fields["profile_path"].default)
    private = list(PRIVATE) + [(p, p) for p in paths]
    git = ["git", "-C", str(repo)]
    try:
        if subprocess.run(git + ["rev-parse"], capture_output=True).returncode != 0:
            return "not a git repository"
        missing = list(dict.fromkeys(line for path, line in private if subprocess.run(
            git + ["check-ignore", "-q", "--no-index", path]).returncode != 0))
        tracked = subprocess.run(git + ["ls-files", "--", *{line for _, line in private}],
                                 capture_output=True, text=True).stdout.split()
    except OSError:
        return "git not found"
    return missing, tracked


def fix_gitignore(repo: Path, lines: list[str]) -> None:
    path = repo / ".gitignore"
    text = path.read_text() if path.exists() else ""
    block = "\n# Private data of cv-tailor (added by `cvtailor setup gitignore --fix`)\n" + "\n".join(lines) + "\n"
    path.write_text(text + ("\n" if text and not text.endswith("\n") else "") + block)


def _gitignore(ctx: Ctx) -> Result:
    state = gitignore_state(ctx.repo, ctx.cfg)
    if isinstance(state, str):
        return Result("gitignore", "skip", state)
    missing, tracked = state
    if tracked:
        return Result("gitignore", "fail", f"private files tracked by git: {', '.join(tracked)}",
                      "remove them from git (the files stay on disk)", f"git rm --cached {' '.join(tracked)}")
    if missing:
        return Result("gitignore", "fail", f"not in .gitignore: {', '.join(missing)}",
                      "add them to .gitignore", "cvtailor setup gitignore --fix")
    return Result("gitignore", "ok", "private files are ignored")


# Order matters: later checks use what earlier ones loaded (config, Google client, parsed resumes).
STEPS: list[tuple[str, str, Callable[[Ctx], Result]]] = [
    ("python", "Python", _python),
    ("config", "config.yaml", _config),
    ("model", "Model command", _model),
    ("credentials", "Google OAuth client", _credentials),
    ("token", "Google sign-in", _token),
    ("folder", "Output folder", _folder),
    ("resumes", "Resumes", _resumes),
    ("facts", "Facts", _facts),
    ("profile", "Profile", _profile),
    ("gitignore", ".gitignore", _gitignore),
]


def setup_doc_link(step: str) -> str:
    """The docs/setup.md section of a step: the same path by hand."""
    return f"docs/setup.md#setup-{step}"


def run_checks(repo: Path, offline: bool = False, which: Callable[[str], str | None] | None = None) -> list[Result]:
    ctx = Ctx(repo, offline, which or shutil.which)
    previous = socket.getdefaulttimeout()
    socket.setdefaulttimeout(NETWORK_TIMEOUT_S)  # httplib2 has no timeout of its own: a hung call would hang doctor
    try:
        return [check(ctx) for _, _, check in STEPS]
    finally:
        socket.setdefaulttimeout(previous)


def folder_id_from(link: str) -> str | None:
    """The folder id from a Drive folder link (…/folders/<id>, …?id=<id>) or a bare id; None if there is none."""
    link = link.strip()
    m = re.search(r"/folders/([\w-]+)", link) or re.search(r"[?&]id=([\w-]+)", link) \
        or re.fullmatch(r"([\w-]{10,})", link)
    return m.group(1) if m else None


def backup(path: Path) -> Path:
    """Copy a file to <name>.bak-<time> before it is changed; returns the copy."""
    stamp = f"{path.name}.bak-{datetime.now():%Y%m%d-%H%M%S}"
    copy, n = path.with_name(stamp), 2
    while copy.exists():  # two changes in one second must not overwrite the first copy
        copy, n = path.with_name(f"{stamp}-{n}"), n + 1
    shutil.copy2(path, copy)
    return copy


def set_output_folder(repo: Path, folder_id: str) -> str:
    """Write output_folder_id into config.yaml, keeping its comments; creates the file from the example. Says what
    it did."""
    path = repo / "config.yaml"
    if not path.exists():
        shutil.copyfile(repo / "config.example.yaml", path)
        made = "created config.yaml from config.example.yaml"
    else:
        made = ""
    text = path.read_text()
    line = f'output_folder_id: "{folder_id}"'
    new, n = re.subn(r"(?m)^output_folder_id:.*$", line, text, count=1)
    if n == 0:
        new = f"{line}\n{text}"
    if new == text:
        return made or "config.yaml already has this folder"
    saved = "" if made else f"; the old file is {backup(path).name}"
    path.write_text(new)
    return (made + "; " if made else "") + f"set output_folder_id{saved}"


# Steps the user settles even when a command exists: `login` waits for the user to sign in.
USER_STEPS = {"token", "resumes", "facts"}  # resumes: only the user can share a doc or fix it; facts: the user decides which are true
FIRST_RUN = ("Setup is complete. Paste a vacancy or a link to it into the cv-tailor skill, or run "
             "`cvtailor run --url <vacancy link>`.")


def next_setup_action(results: list[Result], step: str | None = None) -> dict:
    """The one thing to do next, like `cvtailor next`: `run` (a command to run now), `ask_user` (ask `question`, then
    run `command` with the answer in place of {answer}), `user_action` (what the user does, with a command when one
    helps), or `done`. With `step`, that step's state even when it is ok."""
    if step:
        target = next((r for r in results if r.step == step), None)
        if target is None:
            return {"action": "done", "step": step,
                    "text": f"unknown step {step!r}; steps: {', '.join(s for s, _, _ in STEPS)}"}
        if target.status in ("ok", "skip"):
            return {"action": "done", "step": step, "text": f"{target.status}: {target.message}"}
    else:
        target = next((r for r in results if r.status == "fail"), None)
        if target is None:
            warnings = [f"{r.step}: {r.message} -> {r.fix}" for r in results if r.status == "warn"]
            return {"action": "done", "step": "all", "text": FIRST_RUN, "warnings": warnings}
    if target.question:
        kind = "ask_user"
    else:
        kind = "run" if target.command and target.step not in USER_STEPS else "user_action"
    fix = target.fix if target.fix.startswith("cvtailor ") else target.fix[:1].upper() + target.fix[1:]  # a command keeps its case
    act = {"action": kind, "step": target.step, "text": f"{target.message}. {fix}".rstrip(". ")}
    if target.question:
        act["question"] = target.question
    if target.command:
        act["command"] = target.command
    act["then"] = "cvtailor setup"
    act["docs"] = setup_doc_link(target.step)
    return act


def as_json(results: list[Result]) -> str:
    return json.dumps([asdict(r) for r in results], ensure_ascii=False, indent=2)
