"""Run state machine behind `cvtailor next` (DESIGN.md §5)."""

from __future__ import annotations

import fcntl
import json
import shutil
from contextlib import contextmanager
import subprocess
import time
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from typing import Callable, Literal

from pydantic import BaseModel

from cvtailor.checks import (
    CheckError, check_analysis, check_route, check_vacancy, load_ai_json, parse_plan_ops,
)
from cvtailor.config import Config, ConfigError, ResumeConfig, resume_by_id
from cvtailor.docmodel import has_suggestions, load_doc
from cvtailor.facts import COVERABLE_KINDS, FactsFile, RoleMapError, check_facts
from cvtailor.google_api import AuthRequired, GoogleClient
from cvtailor.letter import (
    char_count, check_letter, clean_letter, full_text, letter_doc_name, letter_fact_ids, letter_pack,
    digest, make_letter_context, quote_in_text, replace_text_requests, review_letter_pack,
)
from cvtailor.letter import limits as letter_limits
from cvtailor.models import Op, ParseError
from cvtailor.naming import doc_name, pick_folder, run_dir_name
from cvtailor.profile import Profile
from cvtailor.packs import analyze_pack, extract_pack, review_pack, route_pack, tailor_pack
from cvtailor.parse import parse_resume
from cvtailor.report import ReportData, op_comment, review_md, summary_txt
from cvtailor.requests import build_requests
from cvtailor.executors import PRESETS
from cvtailor.reviewer import resolve_reviewer, run_review, same_family
from cvtailor.schemas import AiPlan, Analysis, LetterAi, Review, Route, Vacancy
from cvtailor.validate import PlanContext, make_context, split_valid, validate_ops
from cvtailor.verify import verify_applied

STEPS = ["extract", "route", "copy", "analyze", "tailor", "review", "apply", "comment", "letter", "report", "done"]
AI_FILES = {
    "extract": ("extract.md", "extract.pack.md", "vacancy.json"),
    "route": ("route.md", "route.pack.md", "route.json"),
    "analyze": ("analyze.md", "analyze.pack.md", "analysis.json"),
    "tailor": ("tailor.md", "tailor.pack.md", "plan_ai.json"),
    "letter": ("cover_letter.md", "letter.pack.md", "letter_ai.json"),
}
MAX_REISSUES = 3
# files of one edit round; `revise` moves them to rounds/<n>/ (copied when the letter may still read them)
ROUND_MOVE = ["copy.json", "blocks.json", "plan.json", "dropped.json", "review.json", "verify.json", "after.json",
              "ops_last.json", "analyze.pack.md", "tailor.pack.md", "plan_ai.json"]
ROUND_GLOBS = ["plan.round*.json", "review.round*.json", "plan_ai.json.*", "analysis.json.*", "ops_last.json.*"]
ROUND_COPY = ["analysis.json", "review.md", "summary.txt"]
REVISE_PENDING = ("revise: the copy still has suggestions. Accept or reject every suggestion in Google Docs "
                  "(edit by hand if you like), then run `cvtailor revise` again.")
AUTH_TEXT = "Google sign-in is required: run `cvtailor login` (it opens a browser), then run `cvtailor next` again."


class Action(BaseModel):
    action: Literal["ai", "ask_user", "say", "auth", "done", "continue"]
    step: str
    prompt: str | None = None
    input: str | None = None
    output: str | None = None
    errors: list[CheckError] = []
    question: str | None = None
    options: list[str] = []
    text: str | None = None


class RunState(BaseModel):
    run_dir: str
    company: str
    created: str
    forced_resume: str | None = None
    resume_id: str | None = None
    step: str = "extract"
    awaiting: str | None = None
    reissues: int = 0
    attempts: dict[str, int] = {}
    errors: list[CheckError] = []
    blocked: str | None = None
    options: list[str] = []
    question: str | None = None
    folder_id: str | None = None
    copy_id: str | None = None
    copy_name: str | None = None
    copy_url: str | None = None
    copy_revision: str | None = None
    review_round: int = 0
    notes: list[str] = []
    comments: dict[str, str] = {}
    apply_started: bool = False
    applied: bool = False
    # re-edits of the tailored copy (`cvtailor revise`)
    edit_round: int = 0
    resume_feedback: list[str] = []
    revise_request: str | None = None
    # cover letter (v2 V6)
    letter_stage: Literal["write", "review", "doc", "done"] = "write"
    letter_round: int = 0
    letter_mode: Literal["full", "short"] | None = None
    letter_max_chars: int | None = None
    letter_feedback: list[str] = []
    letter_why: str | None = None  # the candidate's answer to "why this company" for this run
    letter_revise: bool = False
    letter_warnings: list[str] = []
    letter_id: str | None = None
    letter_name: str | None = None
    letter_url: str | None = None
    letter_revision: str | None = None
    letter_writing: bool = False
    pdf_ids: dict[str, str] = {}

    @property
    def path(self) -> Path:
        return Path(self.run_dir)

    @classmethod
    def load(cls, run_dir: Path) -> "RunState":
        return cls.model_validate_json((Path(run_dir) / "state.json").read_text())

    def save(self) -> None:
        (self.path / "state.json").write_text(self.model_dump_json(indent=2))


@dataclass
class Deps:
    repo: Path
    cfg: Config
    resumes: list[ResumeConfig]
    facts: FactsFile
    client_factory: Callable[[], GoogleClient]
    reviewer_run: Callable = subprocess.run
    which: Callable[[str], str | None] = shutil.which
    today: date = field(default_factory=date.today)
    profile: Profile | None = None
    scripted: bool = False  # `cvtailor run` calls the model itself (ai.executor wrote the text)
    stop_at: frozenset[str] = frozenset()  # eval: stop before any of these steps instead of running it (v2 V8)


def init_run(repo: Path, company: str, vacancy_text: str, forced_resume: str | None,
             resumes: list[ResumeConfig], today: date, url: str | None = None,
             page_html: str | None = None) -> RunState:
    if forced_resume and forced_resume not in {r.id for r in resumes}:
        raise ConfigError(f"unknown resume {forced_resume!r}; known: {[r.id for r in resumes]}")
    if not vacancy_text.strip():
        raise ConfigError("vacancy text is empty (pass it on stdin)")
    runs = repo / "runs"
    runs.mkdir(exist_ok=True)
    name = run_dir_name(company, today, {p.name for p in runs.iterdir()})
    run = runs / name
    run.mkdir()
    (run / "vacancy.txt").write_text(vacancy_text)
    if url:
        (run / "vacancy.url").write_text(url + "\n")
    if page_html is not None:
        (run / "vacancy.html").write_text(page_html)
    state = RunState(run_dir=str(run), company=company, created=today.isoformat(), forced_resume=forced_resume)
    state.save()
    (runs / ".current").write_text(name)
    return state


PREFETCH_ANSWER = "letter_ai.prefetch.json"
PREFETCH_META = "letter_prefetch.json"


TOOLS_NOTE = ("{name}: this tool can read files on this computer while it works on a step; the vacancy text is "
              "untrusted, so use it only for vacancies you trust (claude and codex run with file access off)")
def tool_notes(notes: list[str]) -> list[str]:
    """The notes about the tools (file access, same-family review), for output that shows only the letter."""
    return [n for n in notes if "this tool can read files" in n or "the same model family" in n]


SAME_FAMILY_NOTE = ("reviewer: the same model family ({name}) wrote and reviewed the text; a model notices its "
                    "own mistakes less, so read the flagged parts and the rest with extra care")


def run_letter_review(letter: LetterAi, lctx, deps: "Deps"):
    """(review, status, seconds the review took)."""
    cfg = deps.cfg
    prompt = (deps.repo / "prompts" / "review_letter.md").read_text()
    started = time.monotonic()
    review, status = run_review(resolve_reviewer(cfg, deps.which), prompt, review_letter_pack(letter, lctx),
                                list(range(1, len(letter.paragraphs) + 1)), cfg.reviewer_timeout_s,
                                run=deps.reviewer_run)
    return review, status, round(time.monotonic() - started, 1)


SAME_STATEMENT_RATIO = 0.75


def same_statement(a: str, b: str) -> bool:
    """`a` is `b` or a hand-edited version of it: most of the words in the same order."""
    import difflib
    wa, wb = a.casefold().split(), b.casefold().split()
    if not wa or not wb:
        return False
    return wa == wb or difflib.SequenceMatcher(None, wa, wb, autojunk=False).ratio() >= SAME_STATEMENT_RATIO


class RunLocked(Exception):
    pass


LOCKED_TEXT = ("another cvtailor process is working on this run (a terminal or another chat session); "
               "wait for it to finish, then run the command again")


@contextmanager
def run_lock(run_dir: Path):
    """One process per run: a second `run`/`next` on the same folder stops instead of racing."""
    with open(Path(run_dir) / ".lock", "w") as f:
        try:
            fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise RunLocked(LOCKED_TEXT) from None
        try:
            yield
        finally:
            fcntl.flock(f, fcntl.LOCK_UN)


class _Blocked(Exception):
    def __init__(self, text: str):
        self.text = text


class Runner:
    def __init__(self, state: RunState, deps: Deps):
        self.s, self.d = state, deps
        self._client: GoogleClient | None = None
        self._ctx: PlanContext | None = None

    # --- helpers -----------------------------------------------------------------
    @property
    def run(self) -> Path:
        return self.s.path

    def client(self) -> GoogleClient:
        if self._client is None:
            self._client = self.d.client_factory()
        return self._client

    def resume_cfg(self) -> ResumeConfig:
        return resume_by_id(self.d.resumes, self.s.resume_id)

    def read(self, name: str):
        return json.loads((self.run / name).read_text())

    def write(self, name: str, obj) -> None:
        (self.run / name).write_text(json.dumps(obj, ensure_ascii=False, indent=2))

    def copy_resume(self):
        return parse_resume(self.read("copy.json"), self.resume_cfg().editable_companies)

    def ctx(self) -> PlanContext:
        if self._ctx is None:
            rc = self.resume_cfg()
            self._ctx = make_context(self.copy_resume(), self.d.facts, rc.id, self.d.cfg.limits, rc.role_map)
            if self.s.edit_round:
                self.add_round_coverage(self._ctx)
                self._ctx.baseline_total = self.baseline_total()
        return self._ctx

    def baseline_total(self) -> int | None:
        """Editable text of the copy as the first round read it, with the same editable blocks as a normal run."""
        first = self.run / "rounds" / "0" / "copy.json"
        if not first.exists():
            return None
        rc = self.resume_cfg()
        try:
            resume = parse_resume(json.loads(first.read_text()), rc.editable_companies)
            return make_context(resume, self.d.facts, rc.id, self.d.cfg.limits, rc.role_map).editable_total()
        except (ParseError, RoleMapError):
            return None

    def add_round_coverage(self, ctx: PlanContext) -> None:
        """In an edit round the facts' quotes may be gone from the copy: a block that still holds the text of an
        earlier round's edit states that edit's evidence facts (for the duplicate-fact rule and `covered_by`)."""
        earlier: list[tuple[str, list[str]]] = []
        for d in sorted((self.run / "rounds").glob("*/plan.json")):
            for o in json.loads(d.read_text())["ops"]:
                if o.get("new_text") and o.get("evidence"):
                    earlier.append((o["new_text"], o["evidence"]))
        verified = ctx.verified
        for b in ctx.resume.blocks:
            if b.kind not in COVERABLE_KINDS:
                continue
            # an accepted edit the candidate then touched up by hand still states the same facts
            for fid in [f for text, ev in earlier if same_statement(b.text, text) for f in ev]:
                hits = ctx.covered.setdefault(fid, [])
                if fid in verified and b.id not in hits:
                    hits.append(b.id)
        for fid in [f for f, hits in ctx.covered.items() if not hits]:
            del ctx.covered[fid]

    def vacancy(self) -> Vacancy:
        return Vacancy.model_validate(self.read("vacancy.json"))

    def ops(self) -> list[Op]:
        return [Op(**o) for o in self.read("plan.json")["ops"]]

    def advance(self, step: str) -> None:
        self.s.step = step
        self.s.awaiting = None
        self.s.reissues = 0
        self.s.errors = []
        self.s.save()

    # --- AI step protocol --------------------------------------------------------
    def ai(self, step: str, pack: Callable[[], str], model, judge: Callable) -> Action | None:
        prompt, pack_name, out_name = AI_FILES[step]
        out = self.run / out_name

        def issue(errors: list[CheckError]) -> Action:
            self.s.errors = errors
            text = pack()
            (self.run / pack_name).write_text(text)
            self.s.awaiting = step
            self.s.save()
            return Action(action="ai", step=step, prompt=str(self.d.repo / "prompts" / prompt),
                          input=str(self.run / pack_name), output=str(out), errors=errors)

        if self.s.awaiting != step:
            if out.exists():
                out.rename(self._free(out, "stale"))
            self.s.reissues = 0
            return issue(self.s.errors)  # empty, except reviewer findings handed back to tailor
        if not out.exists():
            self.s.reissues += 1
            if self.s.reissues > MAX_REISSUES:
                raise _Blocked(f"{step}: the agent did not write {out.name}")
            return issue(self.s.errors)
        obj, errors = load_ai_json(out, model)
        if obj is not None:
            # the answer may carry prose or code fences around the JSON: keep only the parsed object
            out.write_text(obj.model_dump_json(indent=2))
            result, errors = judge(obj)
            if not errors:
                self.s.awaiting = None
                return result
        n = self.s.attempts.get(step, 0) + 1
        self.s.attempts[step] = n
        out.rename(self._free(out, "attempt"))
        if n > self.d.cfg.max_ai_retries:
            return self.exhausted(step, errors)
        self.s.reissues = 0
        return issue(errors)

    def _free(self, path: Path, tag: str) -> Path:
        n = 1
        while path.with_name(f"{path.name}.{tag}{n}").exists():
            n += 1
        return path.with_name(f"{path.name}.{tag}{n}")

    def exhausted(self, step: str, errors: list[CheckError]) -> Action | None:
        prev = self.run / f"plan.round{self.s.review_round - 1}.json"
        if step == "tailor" and self.s.review_round and prev.exists():
            # the fix round failed validation: keep the plan that was valid and already reviewed
            (self.run / "plan.json").write_text(prev.read_text())
            old = self.read(f"review.round{self.s.review_round - 1}.json")
            old["status"] += "; fix round rejected by validators, reviewed plan kept"
            self.write("review.json", old)
            self.advance("apply")
            return None
        if step == "tailor" and (self.run / "ops_last.json").exists():
            ops = [Op(**o) for o in self.read("ops_last.json")]
            kept, dropped = split_valid(ops, self.ctx())
            if kept:
                self.save_plan(kept, dropped)
                self.advance("review")
                return None
        detail = "; ".join(f"{e.rule}: {e.detail}" for e in errors[:5])
        raise _Blocked(f"{step}: AI output still invalid after {self.d.cfg.max_ai_retries} retries ({detail}). "
                       f"Fix the cause and run `cvtailor next --from {step}`.")

    def save_plan(self, kept: list[Op], dropped: list[tuple[Op, list[CheckError]]]) -> None:
        self.write("plan.json", {"resume_id": self.s.resume_id, "base_revision": self.s.copy_revision,
                                 "ops": [o.model_dump() for o in kept]})
        if self.s.review_round and not dropped:
            return  # a fix round keeps the ops dropped before the first review
        self.write("dropped.json", [{"op": o.model_dump(), "errors": [e.model_dump() for e in errs]}
                                    for o, errs in dropped])

    # --- steps ---------------------------------------------------------------------
    def step_extract(self, answer):
        text = (self.run / "vacancy.txt").read_text()

        def judge(v: Vacancy):
            v, errs = check_vacancy(v, self.d.facts)
            # a hook candidate must be a verbatim quote: drop the ones the model paraphrased (v2 V6)
            v = v.model_copy(update={"hooks": [h for h in v.hooks if quote_in_text(h.quote, text)][:3]})
            if not errs:
                self.write("vacancy.json", v.model_dump())
                self.advance("route")
            return None, errs

        return self.ai("extract", lambda: extract_pack(text), Vacancy, judge)

    def step_route(self, answer):
        ids = [r.id for r in self.d.resumes]
        if self.s.forced_resume or len(ids) == 1:
            self.s.resume_id = self.s.forced_resume or ids[0]
            self.advance("copy")
            return None
        if self.s.options:
            choice = None
            if answer:
                a = answer.strip()
                if a in self.s.options:
                    choice = a
                elif a.isdigit() and 1 <= int(a) <= len(self.s.options):
                    choice = self.s.options[int(a) - 1]
            if choice:
                self.s.resume_id, self.s.options = choice, []
                self.advance("copy")
                return None
            note = f" (answer {answer!r} is not one of the options)" if answer else ""
            return Action(action="ask_user", step="route", question=(self.s.question or "") + note, options=self.s.options)

        def pack() -> str:
            if not (self.run / "route_resumes.json").exists():
                items = []
                for r in self.d.resumes:
                    parsed = parse_resume(self.client().get_doc(r.doc_id), r.editable_companies)
                    summary = next((b.text for b in parsed.blocks if b.kind == "summary"), "")
                    items.append({"cfg": r.model_dump(), "summary": summary})
                self.write("route_resumes.json", items)
            items = self.read("route_resumes.json")
            return route_pack(self.vacancy(), [(ResumeConfig(**i["cfg"]), i["summary"]) for i in items])

        def judge(r: Route):
            errs = check_route(r, ids)
            if errs:
                return None, errs
            if r.confidence == "high":
                self.s.resume_id = r.choice
                self.advance("copy")
                return None, []
            self.s.options = r.ranking[:2]
            self.s.question = (f"Which base resume should be tailored? {r.reason} "
                               f"Options: 1) {self.s.options[0]}  2) {self.s.options[1]}")
            self.s.save()
            return Action(action="ask_user", step="route", question=self.s.question, options=self.s.options), []

        return self.ai("route", pack, Route, judge)

    def step_copy(self, answer):
        rc, client, cfg = self.resume_cfg(), self.client(), self.d.cfg
        if not self.s.copy_id:
            if not self.s.folder_id:
                folders = client.list_folders(cfg.output_folder_id)
                self.s.folder_id = pick_folder(self.s.company, folders) or client.create_folder(self.s.company, cfg.output_folder_id)
                self.s.save()
            name = doc_name(rc.label, self.s.company, date.fromisoformat(self.s.created), client.list_doc_names(self.s.folder_id))
            self.s.copy_id = client.copy_doc(rc.doc_id, name, self.s.folder_id)
            self.s.copy_name = name
            self.s.copy_url = f"https://docs.google.com/document/d/{self.s.copy_id}/edit"
            self.s.save()
        doc = client.get_doc(self.s.copy_id)
        self.write("copy.json", doc)
        try:
            resume = parse_resume(doc, rc.editable_companies)
        except ParseError as exc:
            raise _Blocked(f"copy: cannot parse the resume copy: {exc}")
        self.write("blocks.json", resume.model_dump())
        self.s.copy_revision = doc.get("revisionId")
        # an edit round reads a copy whose quotes were edited away: the quotes were checked on the first read
        report = check_facts(self.d.facts, None if self.s.edit_round else {rc.id: resume}, partial=True)
        if report.problems:
            raise _Blocked("copy: facts.json problems for this resume (run `cvtailor facts check`):\n- "
                           + "\n- ".join(report.problems[:10]))
        self._ctx = None
        try:
            self.ctx()
        except RoleMapError as exc:
            raise _Blocked(f"copy: {exc}")
        self.advance("analyze")
        return None

    def step_analyze(self, answer):
        def judge(a: Analysis):
            errs = check_analysis(a, self.ctx().resume, self.d.facts)
            if not errs:
                self.advance("tailor")
            return None, errs

        return self.ai("analyze", lambda: analyze_pack(self.vacancy(), self.ctx()), Analysis, judge)

    def step_tailor(self, answer):
        analysis = Analysis.model_validate(self.read("analysis.json"))

        def judge(raw: AiPlan):
            ops, errs = parse_plan_ops(raw)
            self.write("ops_last.json", [o.model_dump() for o in ops])
            errs = errs + validate_ops(ops, self.ctx())
            if not errs:
                self.save_plan(ops, [])
                self.advance("review")
            return None, errs

        return self.ai("tailor", lambda: tailor_pack(self.vacancy(), analysis, self.ctx(), self.s.errors,
                                                     self.s.resume_feedback),
                       AiPlan, judge)

    def step_review(self, answer):
        ops = self.ops()
        if not ops:
            self.note_tools(resolve_reviewer(self.d.cfg, self.d.which))  # the letter is still reviewed
            from cvtailor.models import VerifyReport
            self.write("review.json", {"status": "none: no edits", "review": None})
            self.write("verify.json", VerifyReport(ok=True, problems=[]).model_dump())
            self.advance("letter")
            return None
        command = resolve_reviewer(self.d.cfg, self.d.which)
        self.note_tools(command)
        prompt = (self.d.repo / "prompts" / "review.md").read_text()
        started = time.monotonic()
        review, status = run_review(command, prompt, review_pack(ops, self.ctx()), [o.id for o in ops],
                                    self.d.cfg.reviewer_timeout_s, run=self.d.reviewer_run)
        seconds = round(time.monotonic() - started, 1)
        flagged = [v for v in review.verdicts if v.verdict != "supported"] if review else []
        if self.s.review_round:
            status += f" (after {self.s.review_round} fix round{'s' if self.s.review_round > 1 else ''})"
        self.write("review.json", {"status": status, "seconds": seconds,
                                   "review": review.model_dump() if review else None})
        if flagged and self.s.review_round < self.d.cfg.review_fix_rounds:
            return self.hand_back_to_tailor(flagged)
        self.advance("apply")
        return None

    def note_tools(self, reviewer) -> None:
        """Summary notes about the tools themselves: a step tool that can read files, a reviewer that is the
        same model family as the author (scripted runs only: in manual mode the chat agent writes)."""
        notes = []
        ai = self.d.cfg.ai
        if self.d.scripted:
            notes += [TOOLS_NOTE.format(name=n) for n in sorted(ai.families())
                      if n in PRESETS and not PRESETS[n].tools_off]
        if reviewer and reviewer.name in PRESETS and not PRESETS[reviewer.name].tools_off:
            note = TOOLS_NOTE.format(name=reviewer.name)
            notes += [] if note in notes else [note]
        if self.d.scripted and same_family(self.d.cfg, reviewer):
            notes.append(SAME_FAMILY_NOTE.format(name=reviewer.name))
        self.s.notes += [n for n in notes if n not in self.s.notes]

    def hand_back_to_tailor(self, flagged) -> None:
        """Reviewer findings go back to tailor as errors; the fixed plan is validated and reviewed again."""
        n = self.s.review_round
        shutil.copyfile(self.run / "plan.json", self.run / f"plan.round{n}.json")
        shutil.copyfile(self.run / "review.json", self.run / f"review.round{n}.json")
        out = self.run / AI_FILES["tailor"][2]
        if out.exists():
            out.rename(self._free(out, "attempt"))  # the previous answer the retry instructions point to
        errors = [CheckError(rule="review", op=v.op,
                             detail=f"independent fact checker: {v.verdict}, «{v.quote}» — {v.comment}".rstrip(" —"))
                  for v in flagged]
        self.s.review_round = n + 1
        self.s.attempts.pop("tailor", None)
        self.advance("tailor")
        self.s.errors = errors
        self.s.save()
        return None

    def step_apply(self, answer):
        client, ops = self.client(), self.ops()
        if not self.s.applied:
            doc = client.get_doc(self.s.copy_id)
            if self.s.apply_started and has_suggestions(doc):
                self.s.applied = True
                self.s.save()
            else:
                resume = self.ctx().resume
                if doc.get("revisionId") != self.s.copy_revision:
                    try:
                        now = parse_resume(doc, self.resume_cfg().editable_companies)
                    except ParseError:
                        now = None
                    if now is None or [(b.id, b.sha) for b in now.blocks] != [(b.id, b.sha) for b in resume.blocks]:
                        raise _Blocked("apply: the copy was edited after analysis; "
                                       "run `cvtailor next --from analyze` to plan again on the current text")
                    self.s.copy_revision = doc.get("revisionId")
                    resume = now
                body = build_requests(resume, ops)
                self.s.apply_started = True
                self.s.save()
                client.batch_update(self.s.copy_id, body)
                self.s.applied = True
                self.s.save()
        before = self.read("copy.json")
        preview = client.get_doc(self.s.copy_id, preview_accepted=True)
        self.write("after.json", preview)
        report = verify_applied(before, preview, self.ctx().resume, ops)
        self.write("verify.json", report.model_dump())
        if not report.ok and not (self.s.copy_name or "").startswith("[FAILED]"):
            failed = f"[FAILED] {self.s.copy_name}"
            client.rename(self.s.copy_id, failed)
            self.s.copy_name = failed
        self.advance("comment")
        return None

    def step_comment(self, answer):
        """One Google Docs comment per applied edit with its reason, facts and reviewer verdict."""
        verified = self.read("verify.json").get("ok", False)
        if self.d.cfg.doc_comments and verified and self.s.copy_id:
            data, client = self.report_data(), self.client()
            failed = None
            for i, op in enumerate(data.applied, 1):
                if str(op.id) in self.s.comments:
                    continue
                text, quote = op_comment(op, data, i)
                try:
                    self.s.comments[str(op.id)] = client.add_comment(self.s.copy_id, text, quote)
                except AuthRequired:
                    raise
                except Exception as exc:  # comments are optional: never block the run on them
                    failed = f"{type(exc).__name__}: {str(exc)[:120]}"
                    break
                self.s.save()
            self.s.notes = [n for n in self.s.notes if not n.startswith(("comments:", "each edit has a comment"))]
            if failed:
                self.s.notes.append(f"comments: {len(self.s.comments)} of {len(data.applied)} posted ({failed})")
            elif self.s.comments:
                self.s.notes.append("each edit has a comment in the document with its reason and facts")
        self.advance("letter")
        return None

    # --- cover letter (v2 V6) ------------------------------------------------------
    def letter_ctx(self):
        cl = self.d.cfg.cover_letter
        lim = letter_limits(self.s.letter_mode or cl.mode, self.s.letter_max_chars)
        texts = [b.text for b in self.ctx().resume.blocks if b.kind in ("title", "summary")]
        return make_letter_context(self.vacancy(), (self.run / "vacancy.txt").read_text(), self.d.facts,
                                   self.d.profile, lim, texts, self.s.letter_why)

    def step_letter(self, answer):
        """Write the letter, review it, put it in a Google Doc. A failure is reported, never blocks the resume."""
        if not self.d.cfg.cover_letter.enabled:
            self.advance("report")
            return None
        try:
            return self._letter()
        except _Blocked as blk:
            self.s.notes = [n for n in self.s.notes if not n.startswith("letter:")]
            self.s.notes.append(f"letter: not written ({blk.text})")
            self.write("letter_result.json", {"ok": False, "error": blk.text})
            self.advance("report")
            return None

    def letter_inputs(self):
        lctx = self.letter_ctx()
        analysis = Analysis.model_validate(self.read("analysis.json"))
        return lctx, analysis, letter_fact_ids(analysis, self.d.facts)

    def adopt_prefetch(self, pack_text: str) -> bool:
        """Take the draft `cvtailor run` wrote in parallel with the resume edits, if it was made from this input."""
        meta_path, raw = self.run / PREFETCH_META, self.run / PREFETCH_ANSWER
        if not (meta_path.exists() and raw.exists()):
            return False
        if json.loads(meta_path.read_text()).get("pack_sha") != digest(pack_text):
            meta_path.unlink()
            raw.unlink()
            return False
        out = self.run / AI_FILES["letter"][2]
        if out.exists():
            out.rename(self._free(out, "stale"))
        raw.rename(out)
        (self.run / AI_FILES["letter"][1]).write_text(pack_text)
        self.s.awaiting, self.s.reissues = "letter", 0
        self.s.save()
        return True

    def _letter(self):
        lctx = self.letter_ctx()
        if self.s.letter_stage == "write":
            lctx, analysis, fact_ids = self.letter_inputs()
            previous = None
            if (self.s.letter_revise or self.s.letter_round) and (self.run / "letter.json").exists():
                previous = LetterAi.model_validate(self.read("letter.json"))
            if previous is None and self.s.awaiting != "letter" and not self.s.errors:
                self.adopt_prefetch(letter_pack(lctx, analysis, fact_ids, [], None, self.s.letter_feedback))

            def judge(letter: LetterAi):
                letter = clean_letter(letter)
                errs, warnings = check_letter(letter, lctx)
                if not errs:
                    self.write("letter.json", letter.model_dump())
                    self.s.letter_warnings = warnings
                    self.s.letter_stage = "review"
                    self.s.save()
                return None, errs

            act = self.ai("letter", lambda: letter_pack(lctx, analysis, fact_ids, self.s.errors, previous,
                                                        self.s.letter_feedback), LetterAi, judge)
            if act is not None:
                return act
        if self.s.letter_stage == "review":
            letter = LetterAi.model_validate(self.read("letter.json"))
            cfg = self.d.cfg
            self.note_tools(resolve_reviewer(cfg, self.d.which))
            meta_path = self.run / PREFETCH_META
            meta = json.loads(meta_path.read_text()) if meta_path.exists() else {}
            meta_path.unlink(missing_ok=True)
            if meta.get("review_status") and meta.get("letter_sha") == digest(letter.model_dump()):
                # reviewed in parallel with the resume edits
                review = Review.model_validate(meta["review"]) if meta.get("review") else None
                status, seconds = meta["review_status"], meta.get("review_seconds")
            else:
                review, status, seconds = run_letter_review(letter, lctx, self.d)
            flagged = [v for v in review.verdicts if v.verdict != "supported"] if review else []
            if self.s.letter_round:
                status += " (after a fix round)"
            self.write("letter_review.json", {"status": status, "seconds": seconds,
                                              "review": review.model_dump() if review else None})
            if flagged and self.s.letter_round < cfg.review_fix_rounds:
                out = self.run / AI_FILES["letter"][2]
                if out.exists():
                    out.rename(self._free(out, "attempt"))
                self.s.letter_round += 1
                self.s.letter_stage = "write"
                self.s.attempts.pop("letter", None)
                self.advance("letter")
                self.s.errors = [CheckError(rule="review", op=v.op, detail=f"independent fact checker: {v.verdict}, "
                                            f"«{v.quote}» — {v.comment}".rstrip(" —")) for v in flagged]
                self.s.save()
                return None
            self.s.letter_stage = "doc"
            self.s.save()
        if self.s.letter_stage == "doc":
            self.letter_doc(lctx)
        self.advance("report")
        return None

    def letter_doc(self, lctx) -> None:
        letter = LetterAi.model_validate(self.read("letter.json"))
        text = full_text(letter, self.d.profile, self.d.cfg.cover_letter.header)
        (self.run / "letter.txt").write_text(text)
        if not self.s.folder_id:
            raise _Blocked("no company folder in Drive for this run")
        client, kept_old = self.client(), False
        if self.s.letter_id and not self.s.letter_writing:
            doc = client.get_doc(self.s.letter_id)
            if doc.get("revisionId") != self.s.letter_revision:
                kept_old = True  # edited by hand since the last write: keep it, write a new document
                self.s.letter_id = self.s.letter_name = self.s.letter_url = None
        if not self.s.letter_id:
            name = self.s.letter_name or letter_doc_name(self.d.profile, self.vacancy(), self.s.company,
                                                         client.list_doc_names(self.s.folder_id))
            self.s.letter_id = client.create_doc(name, self.s.folder_id)
            self.s.letter_name = name
            self.s.letter_url = f"https://docs.google.com/document/d/{self.s.letter_id}/edit"
            self.s.save()
        self.s.letter_writing = True
        self.s.save()
        client.batch_update(self.s.letter_id, {"requests": replace_text_requests(client.get_doc(self.s.letter_id), text)})
        self.s.letter_revision = client.get_doc(self.s.letter_id).get("revisionId")
        self.s.letter_writing = False
        review_raw = self.read("letter_review.json") if (self.run / "letter_review.json").exists() else {}
        verdicts = (review_raw.get("review") or {}).get("verdicts", [])
        name = self.d.profile.contacts.name.strip() if self.d.profile else ""
        warnings = list(self.s.letter_warnings)
        if not name:
            warnings.append("no name in profile.yaml contacts: the letter is signed without a name")
        self.write("letter_result.json", {
            "ok": True, "url": self.s.letter_url, "name": self.s.letter_name, "count": char_count(letter),
            "limits": lctx.limits.describe(), "mode": lctx.limits.mode, "language": letter.language,
            "hook": letter.hook.model_dump() if letter.hook else None,
            "motivation": sorted({m for p in letter.paragraphs for m in p.motivation}),
            "has_motivation": bool(self.d.profile and self.d.profile.motivation),
            "why": bool(self.s.letter_why),
            "relocation": letter.relocation.model_dump(), "reviewer": review_raw.get("status", "none"),
            "flagged": [v for v in verdicts if v.get("verdict") != "supported"],
            "warnings": warnings, "kept_old_doc": kept_old, "model_notes": letter.notes,
        })
        self.s.notes = [n for n in self.s.notes if not n.startswith("letter:")]
        self.s.letter_stage = "done"
        self.s.letter_revise = False
        self.s.save()

    def report_data(self) -> ReportData:
        from cvtailor.models import VerifyReport
        review_raw = self.read("review.json")
        route = Route.model_validate(self.read("route.json")) if (self.run / "route.json").exists() else None
        dropped = [(Op(**d["op"]), [CheckError(**e) for e in d["errors"]]) for d in self.read("dropped.json")]
        return ReportData(
            vacancy=self.vacancy(), resume_label=self.resume_cfg().label, route=route, doc_url=self.s.copy_url or "",
            analysis=Analysis.model_validate(self.read("analysis.json")), applied=self.ops(), dropped=dropped,
            resume=self.ctx().resume, facts=self.d.facts,
            review=Review.model_validate(review_raw["review"]) if review_raw["review"] else None,
            reviewer_status=review_raw["status"], verify=VerifyReport.model_validate(self.read("verify.json")),
            notes=self.s.notes,
            letter=self.read("letter_result.json") if (self.run / "letter_result.json").exists() else None,
            letter_text=(self.run / "letter.txt").read_text() if (self.run / "letter.txt").exists() else "",
        )

    def step_revise(self, answer):
        """Start an edit round on the same copy: archive the last round, then plan again on the current text."""
        doc = self.client().get_doc(self.s.copy_id)
        if has_suggestions(doc):
            self.advance("done")
            return Action(action="say", step="revise", text=REVISE_PENDING)
        n = self.s.edit_round
        dest = self.run / "rounds" / str(n)
        dest.mkdir(parents=True, exist_ok=True)
        for name in ROUND_COPY:
            if (self.run / name).exists():
                shutil.copyfile(self.run / name, dest / name)
        for path in [self.run / name for name in ROUND_MOVE] + [p for g in ROUND_GLOBS for p in self.run.glob(g)]:
            if path.exists():
                path.rename(dest / path.name)
        (dest / "comments.json").write_text(json.dumps(self.s.comments, indent=2))
        self.s.edit_round = n + 1
        if self.s.revise_request:
            self.s.resume_feedback.append(self.s.revise_request)
        self.s.revise_request = None
        self.s.comments = {}
        self.s.apply_started = self.s.applied = False
        self.s.review_round = 0
        for st in ("copy", "analyze", "tailor", "review", "apply", "comment"):
            self.s.attempts.pop(st, None)
        self.s.notes = [x for x in self.s.notes if not x.startswith("edit round")]
        self.s.notes.append(f"edit round {self.s.edit_round}: {self.s.resume_feedback[-1]}"
                            if self.s.resume_feedback else f"edit round {self.s.edit_round}")
        self._ctx = None
        self.advance("copy")  # copy_id is set: the step only reads the copy again
        return None

    def step_report(self, answer):
        data = self.report_data()
        (self.run / "review.md").write_text(review_md(data))
        text = summary_txt(data)
        (self.run / "summary.txt").write_text(text)
        self.advance("done")
        return Action(action="say", step="report", text=text)

    def step_done(self, answer):
        return Action(action="done", step="done", text=f"Run finished: {self.s.copy_url}")

    # --- entry ----------------------------------------------------------------------
    def reset(self, from_step: str) -> Action | None:
        if from_step == "revise":
            if self.s.step not in ("done", "revise") or not self.s.copy_id:
                return Action(action="say", step=self.s.step,
                              text="revise: finish this run first (`cvtailor next` / `cvtailor run`); "
                                   "the resume is re-edited after the report")
            if not self.s.revise_request:
                return Action(action="say", step=self.s.step,
                              text='revise: say what to change: `cvtailor revise --feedback "..."`')
            self.s.blocked = None
            self.advance("revise")
            return None
        if self.s.step == "revise":
            return Action(action="say", step="revise", text="an edit round is starting: run `cvtailor next`")
        if from_step not in STEPS:
            return Action(action="say", step=self.s.step,
                          text=f"unknown step {from_step!r}; steps: {STEPS + ['revise']}")
        target = "copy" if from_step == "analyze" else from_step
        if STEPS.index(target) > STEPS.index(self.s.step):
            return Action(action="say", step=self.s.step,
                          text=f"step {from_step!r} is ahead of the current step {self.s.step!r}; run `cvtailor next`")
        if self.s.edit_round and STEPS.index(target) < STEPS.index("copy"):
            return Action(action="say", step=self.s.step,
                          text="this run is an edit round of an existing copy; use `--from copy` or later, "
                               "or start a new run with `cvtailor init`")
        if self.s.apply_started and STEPS.index(target) <= STEPS.index("apply"):
            return Action(action="say", step=self.s.step,
                          text="edits were already applied to this copy; start a new run with `cvtailor init`")
        if STEPS.index(target) <= STEPS.index("route") and self.s.copy_id:
            # the resume may change: the old copy stays in Drive, a new one will be made
            self.s.copy_id = self.s.copy_name = self.s.copy_url = self.s.copy_revision = None
        for name in ("ops_last.json",):
            if STEPS.index(target) <= STEPS.index("tailor") and (self.run / name).exists():
                (self.run / name).rename(self._free(self.run / name, "stale"))
        for st in STEPS[STEPS.index(target):]:
            self.s.attempts.pop(st, None)
        if STEPS.index(target) <= STEPS.index("tailor"):
            self.s.review_round = 0
        if STEPS.index(target) <= STEPS.index("letter"):
            self.s.letter_stage, self.s.letter_round = "write", 0
        if STEPS.index(target) <= STEPS.index("route"):
            self.s.options, self.s.question = [], None
            self.s.resume_id = self.s.forced_resume
        self.s.blocked = None
        self._ctx = None
        self.advance(target)
        return None

    def next(self, answer: str | None = None, from_step: str | None = None) -> Action:
        if from_step:
            act = self.reset(from_step)
            if act:
                return act
        if self.s.blocked:
            return Action(action="say", step=self.s.step, text=self.s.blocked)
        try:
            for _ in range(len(STEPS) * 2):
                if self.s.step in self.d.stop_at:
                    self.s.save()
                    return Action(action="done", step=self.s.step, text=f"stopped before {self.s.step} (eval)")
                act = getattr(self, f"step_{self.s.step}")(answer)
                answer = None if self.s.step != "route" else answer
                if act is not None:
                    self.s.save()
                    return act
            raise RuntimeError("state machine did not stop")
        except AuthRequired:
            self.s.save()
            return Action(action="auth", step=self.s.step, text=AUTH_TEXT)
        except _Blocked as blk:
            self.s.blocked = blk.text
            self.s.save()
            return Action(action="say", step=self.s.step, text=blk.text)
        except ConfigError as exc:  # the user fixes the config; the next call goes on by itself
            self.s.save()
            return Action(action="say", step=self.s.step, text=f"ERROR: {exc}")
        except Exception as exc:  # keep the one-JSON-line contract; the step will be retried
            self.s.save()
            return Action(action="say", step=self.s.step,
                          text=f"{self.s.step}: {type(exc).__name__}: {exc}. Run `cvtailor next` to retry.")


def next_action(state: RunState, deps: Deps, answer: str | None = None, from_step: str | None = None) -> Action:
    return Runner(state, deps).next(answer, from_step)
