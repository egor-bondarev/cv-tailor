"""Eval set and model experiments (v2 V8).

A case is a frozen run: the vacancy, the resume copy as the run read it, the resume summaries for routing, and
the run's own `extract` and `analyze` outputs as reference inputs. A step is evaluated on those inputs only, so a
different model for one step does not change what the other steps see. Nothing touches Google: an offline
client serves the frozen copy, and `apply` is never run.

    eval/<set>/<case>/  vacancy.txt  copy.json  route_resumes.json  vacancy.json  analysis.json
                        case.json (source run, resume)  labels.yaml (class, expected resume, expected gaps)
    eval/<set>/candidate/  facts.json  profile.yaml  resumes.yaml  resumes/<id>.txt   (optional: a fictional
                        candidate; its facts and profile replace the configured ones, its resumes are rendered
                        with `docbuilder.from_text` instead of read from Google)
    eval/results/<stamp>/  results.jsonl  summary.md  runs/<step>/<executor>-<model>/<case>/r<k>/
"""

from __future__ import annotations

import dataclasses
import difflib
import json
import shutil
import statistics
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Callable

import yaml

from cvtailor.ai import AI_STEPS, AiSettings, CallRecord, call_model
from cvtailor.config import ConfigError, ResumeConfig
from cvtailor.docbuilder import from_text
from cvtailor.facts import load_facts
from cvtailor.parse import parse_resume
from cvtailor.profile import load_profile
from cvtailor.state import Deps, RunState, next_action

EVAL_STEPS = ("extract", "route", "analyze", "tailor", "letter")
CLASSES = ("core", "adjacent", "far", "TODO")
FROZEN = ("vacancy.txt", "copy.json", "route_resumes.json", "vacancy.json", "analysis.json")
# where the step under test starts, and the step the run reaches when it is done
_AFTER_REVIEW = frozenset({"apply", "comment", "letter", "report", "done"})  # a plan with no ops skips to letter
STOP_AFTER = {"extract": frozenset({"route"}), "route": frozenset({"copy"}), "analyze": frozenset({"tailor"}),
              "tailor": _AFTER_REVIEW, "letter": frozenset({"report", "done"})}
COPY_ID, FOLDER_ID = "eval-copy", "eval-folder"


class EvalError(ConfigError):
    pass


# --- cases -----------------------------------------------------------------------------------------------

@dataclass
class Case:
    name: str
    path: Path
    resume_id: str
    company: str
    labels: dict
    resume_cfg: dict | None = None

    @property
    def cls(self) -> str:
        return str(self.labels.get("class", "TODO"))

    def has(self, name: str) -> bool:
        return (self.path / name).exists()


def _source(run: Path, name: str) -> Path:
    """A file as the run's first edit round saw it (`revise` moves earlier rounds to rounds/0)."""
    first = run / "rounds" / "0" / name
    return first if first.exists() else run / name


def add_case(run: Path, set_dir: Path, name: str | None = None, resumes: list[ResumeConfig] | None = None) -> Case:
    """Freeze a finished run into a case. Labels are drafted from the run and must be checked by the user."""
    state = RunState.load(run)
    if not state.resume_id or not _source(run, "copy.json").exists():
        raise EvalError(f"{run.name}: the run has no resume copy yet (finish it with `cvtailor run`)")
    for need in ("vacancy.json", "analysis.json"):
        if not _source(run, need).exists():
            raise EvalError(f"{run.name}: no {need}: the run did not get past `analyze`")
    dest = set_dir / (name or run.name)
    if dest.exists():
        raise EvalError(f"case {dest.name} already exists in {set_dir}")
    dest.mkdir(parents=True)
    for f in FROZEN:
        src = _source(run, f)
        if src.exists():
            shutil.copyfile(src, dest / f)
    meta = {"source_run": run.name, "resume_id": state.resume_id, "company": state.company}
    cfg = next((r for r in resumes or [] if r.id == state.resume_id), None)
    if cfg is not None:
        meta["resume_cfg"] = cfg.model_dump()  # for runs without routing summaries (one resume or --resume)
    elif not (dest / "route_resumes.json").exists():
        shutil.rmtree(dest)
        raise EvalError(f"{run.name}: no routing summaries in the run and resume {state.resume_id!r} is not in "
                        "resumes.yaml: the case could not run")
    (dest / "case.json").write_text(json.dumps(meta, indent=2))
    analysis = json.loads((dest / "analysis.json").read_text())
    gaps = [r["text"] for r in analysis.get("requirements", []) if r.get("kind") == "must" and r["status"] == "gap"]
    labels = {
        "draft": True,  # set to false after checking every field below
        "class": "TODO",  # core | adjacent | far
        "expected_resume": [state.resume_id],  # resume ids that are a right choice
        "expected_gaps": gaps,  # must-haves the candidate's facts do not back
        "notes": "",
    }
    (dest / "labels.yaml").write_text(
        "# Drafted from the run; check every field, then set draft: false.\n"
        + yaml.safe_dump(labels, allow_unicode=True, sort_keys=False))
    return load_case(dest)


CANDIDATE = "candidate"


def candidate_resumes(set_dir: Path) -> list[tuple[ResumeConfig, dict]]:
    """The set's own fictional resumes as documents, or [] when the set has no candidate."""
    path = set_dir / CANDIDATE / "resumes.yaml"
    if not path.exists():
        return []
    try:
        cfgs = [ResumeConfig.model_validate(r) for r in yaml.safe_load(path.read_text()) or []]
    except ValueError as exc:
        raise EvalError(f"{path}: {exc}") from None
    out = []
    for c in cfgs:
        src = set_dir / CANDIDATE / "resumes" / f"{c.id}.txt"
        if not src.exists():
            raise EvalError(f"no resume text for {c.id!r}: {src}")
        out.append((c, from_text(src.read_text(), doc_id=c.doc_id)))
    return out


def with_candidate(set_dir: Path, base: Deps) -> Deps:
    """`base` with the facts and profile of the set's candidate, when it has them."""
    folder = set_dir / CANDIDATE
    changes: dict = {}
    if (folder / "facts.json").exists():
        changes["facts"] = load_facts(folder / "facts.json")
    if (folder / "profile.yaml").exists():
        changes["profile"] = load_profile(folder / "profile.yaml")
    return dataclasses.replace(base, **changes) if changes else base


def _candidate_snapshot(set_dir: Path, dest: Path, resume_id: str | None) -> dict | None:
    """Write the copy and routing summaries of a candidate resume to `dest`; returns its config."""
    resumes = candidate_resumes(set_dir)
    if not resumes:
        return None
    by_id = {c.id: (c, d) for c, d in resumes}
    if resume_id is None:
        resume_id = resumes[0][0].id
    if resume_id not in by_id:
        raise EvalError(f"unknown resume {resume_id!r}; the candidate has {sorted(by_id)}")
    items = []
    for c, d in resumes:
        summary = next(b.text for b in parse_resume(d, c.editable_companies).blocks if b.kind == "summary")
        items.append({"cfg": c.model_dump(), "summary": summary})
    dest.mkdir(parents=True)
    (dest / "copy.json").write_text(json.dumps(by_id[resume_id][1], indent=1))
    (dest / "route_resumes.json").write_text(json.dumps(items, indent=1))
    return by_id[resume_id][0].model_dump()


def add_vacancy_case(text: str, company: str, set_dir: Path, name: str, cls: str = "TODO",
                     resume_id: str | None = None) -> Case:
    """A case from a vacancy text alone (no run): the resume snapshot is rendered from the set's candidate, or
    else taken from a case of the same resume in the set. Its reference `extract` and `analyze` outputs are built
    by `build_reference`."""
    if not text.strip():
        raise EvalError("the vacancy text is empty")
    if cls not in CLASSES:
        raise EvalError(f"class must be one of {CLASSES[:3]}")
    dest = set_dir / name
    if dest.exists():
        raise EvalError(f"case {name} already exists in {set_dir}")
    cfg = _candidate_snapshot(set_dir, dest, resume_id)
    if cfg is not None:
        return _write_vacancy_case(dest, text, company, cls, cfg["id"],
                                   {"source_run": None, "resume_from": CANDIDATE, "resume_cfg": cfg})
    donors = [c for c in load_cases(set_dir) if c.has("copy.json")]
    if resume_id is None:
        counts: dict[str, int] = {}
        for c in donors:
            counts[c.resume_id] = counts.get(c.resume_id, 0) + 1
        resume_id = max(sorted(counts), key=counts.get) if counts else None
    donor = next((c for c in donors if c.resume_id == resume_id), None)
    if donor is None:
        raise EvalError(f"no case of resume {resume_id!r} in {set_dir} to take the resume snapshot from")
    dest.mkdir(parents=True)
    for f in ("copy.json", "route_resumes.json"):
        if donor.has(f):
            shutil.copyfile(donor.path / f, dest / f)
    meta = {"source_run": None, "resume_from": donor.name}
    if donor.resume_cfg:
        meta["resume_cfg"] = donor.resume_cfg
    return _write_vacancy_case(dest, text, company, cls, resume_id, meta)


def _write_vacancy_case(dest: Path, text: str, company: str, cls: str, resume_id: str, meta: dict) -> Case:
    (dest / "vacancy.txt").write_text(text)
    meta = {**meta, "resume_id": resume_id, "company": company}
    (dest / "case.json").write_text(json.dumps(meta, indent=2))
    labels = {"draft": True, "class": cls,
              # far: no base resume is right, so routing is not scored; list ids if one would be
              "expected_resume": [] if cls == "far" else [resume_id],
              "expected_gaps": [], "notes": ""}
    (dest / "labels.yaml").write_text("# Built from a vacancy text; check every field, then set draft: false.\n"
                                      + yaml.safe_dump(labels, allow_unicode=True, sort_keys=False))
    return load_case(dest)


def build_reference(case: Case, base: Deps, settings: AiSettings, work: Path,
                    call: Callable[..., CallRecord] = call_model) -> dict:
    """Reference `extract` and `analyze` outputs for a case built from a vacancy text, with the given models.
    The analysis gaps go to `expected_gaps` as a draft (the labels stay a draft)."""
    out: dict = {}
    for step, produced in (("extract", "vacancy.json"), ("analyze", "analysis.json")):
        row = run_step(case, step, settings, base, work / step, call)
        out[step] = row
        if not row.get("done") or not (work / step / produced).exists():
            raise EvalError(f"{case.name}: reference {step} failed: {row.get('error') or 'no output'}")
        shutil.copyfile(work / step / produced, case.path / produced)
    analysis = json.loads((case.path / "analysis.json").read_text())
    labels = yaml.safe_load((case.path / "labels.yaml").read_text()) or {}
    if not labels.get("expected_gaps"):
        labels["expected_gaps"] = [r["text"] for r in analysis.get("requirements", [])
                                   if r.get("kind") == "must" and r.get("status") == "gap"]
        (case.path / "labels.yaml").write_text("# Gaps drafted from the reference analysis; check them, then set "
                                               "draft: false.\n" + yaml.safe_dump(labels, allow_unicode=True,
                                                                                    sort_keys=False))
    return out


def load_case(path: Path) -> Case:
    meta = json.loads((path / "case.json").read_text())
    labels = yaml.safe_load((path / "labels.yaml").read_text()) if (path / "labels.yaml").exists() else {}
    labels = labels or {}
    if labels.get("class", "TODO") not in CLASSES:
        raise EvalError(f"{path.name}/labels.yaml: class must be one of core, adjacent, far")
    return Case(path.name, path, meta["resume_id"], meta.get("company", path.name), labels, meta.get("resume_cfg"))


def load_cases(set_dir: Path, names: list[str] | None = None) -> list[Case]:
    if not set_dir.is_dir():
        raise EvalError(f"no eval set at {set_dir}: add cases with `cvtailor eval add --from runs/<run>`")
    cases = [load_case(p) for p in sorted(set_dir.iterdir()) if (p / "case.json").exists()]
    if names:
        missing = set(names) - {c.name for c in cases}
        if missing:
            raise EvalError(f"unknown cases: {sorted(missing)}")
        cases = [c for c in cases if c.name in names]
    if not cases:
        raise EvalError(f"no cases in {set_dir}")
    return cases


# --- offline run of one step ------------------------------------------------------------------------------

class OfflineClient:
    """Serves the frozen copy; keeps the letter document in memory. Nothing reaches Google."""

    def __init__(self, copy_doc: dict):
        self.docs = {COPY_ID: copy_doc}
        self.letter_text = ""

    def get_doc(self, doc_id, preview_accepted=False):
        return self.docs[doc_id]

    def list_doc_names(self, folder_id):
        return set()

    def list_folders(self, parent_id):
        return []

    def create_doc(self, name, parent_id):
        self.docs["eval-letter"] = {"documentId": "eval-letter",
                                    "body": {"content": [{"endIndex": 1, "paragraph": {"elements": []}}]}}
        return "eval-letter"

    def batch_update(self, doc_id, body):
        for r in body.get("requests", []):
            if "insertText" in r:
                self.letter_text = r["insertText"]["text"]

    def add_comment(self, file_id, text, quote=None):
        return "eval-comment"


def resumes_of(case: Case) -> list[ResumeConfig]:
    """Resume configs as the run had them (from the routing summaries), so no resumes.yaml is needed."""
    if case.has("route_resumes.json"):
        items = json.loads((case.path / "route_resumes.json").read_text())
        configs = [ResumeConfig(**i["cfg"]) for i in items]
        if any(c.id == case.resume_id for c in configs):
            return configs
    if case.resume_cfg:
        return [ResumeConfig(**case.resume_cfg)]
    raise EvalError(f"{case.name}: no configuration for resume {case.resume_id!r}; the case cannot run")


def prepare(case: Case, step: str, run_dir: Path) -> RunState:
    """A run folder that starts at `step`, with the frozen reference outputs of the steps before it."""
    run_dir.mkdir(parents=True, exist_ok=True)
    order = EVAL_STEPS.index(step)
    for f in ("vacancy.txt", "copy.json", "route_resumes.json"):
        if case.has(f):
            shutil.copyfile(case.path / f, run_dir / f)
    for need, after in (("vacancy.json", "extract"), ("analysis.json", "analyze")):
        if order > EVAL_STEPS.index(after):
            if not case.has(need):
                raise EvalError(f"{case.name}: no reference {need}; build it with `cvtailor eval add --vacancy`")
            shutil.copyfile(case.path / need, run_dir / need)
    state = RunState(run_dir=str(run_dir), company=case.company, created=datetime.now().date().isoformat(),
                     step=step, folder_id=FOLDER_ID, copy_id=COPY_ID, copy_name="eval copy")
    if step != "route":
        state.resume_id = state.forced_resume = case.resume_id
        cfg = next(c for c in resumes_of(case) if c.id == case.resume_id)
        (run_dir / "resume_cfg.json").write_text(cfg.model_dump_json(indent=1))  # for the eval judge
    state.save()
    return state


CALL_RETRIES = (30, 90)  # pauses before calling again after a failed model call (rate limits are transient)


def run_step(case: Case, step: str, settings: AiSettings, base: Deps, run_dir: Path,
             call: Callable[..., CallRecord] = call_model, sleep: Callable[[float], None] = time.sleep) -> dict:
    """Run one step of one case to its end; returns the result row (metrics included)."""
    state = prepare(case, step, run_dir)
    copy_doc = json.loads((case.path / "copy.json").read_text())
    cfg = base.cfg.model_copy(update={"ai": settings, "cover_letter": base.cfg.cover_letter.model_copy(
        update={"enabled": True})})
    deps = Deps(repo=base.repo, cfg=cfg, resumes=resumes_of(case),
                facts=base.facts, client_factory=lambda: OfflineClient(copy_doc), reviewer_run=base.reviewer_run,
                which=base.which, profile=base.profile, scripted=True, stop_at=STOP_AFTER[step])
    records: list[CallRecord] = []
    started = time.monotonic()
    stop, last = STOP_AFTER[step], None
    for _ in range(30):
        st = RunState.load(run_dir)
        if st.step in stop or st.blocked:
            break
        last = next_action(st, deps)
        if last.action == "ai":
            for pause in (*CALL_RETRIES, None):
                rec = call(last.step, Path(last.prompt), Path(last.input), Path(last.output), bool(last.errors),
                           settings)
                with (run_dir / "ai_calls.jsonl").open("a") as f:
                    f.write(rec.model_dump_json() + "\n")
                if rec.ok or pause is None:
                    break
                sleep(pause)
            records.append(rec)
            if not rec.ok:
                break
            continue
        break  # a message, or routing asking the user: its ranking is what gets scored
    st = RunState.load(run_dir)
    row = {"case": case.name, "class": case.cls, "step": step, "executor": settings.executor_for(step),
           "model": settings.model_for(step) or "default", "draft_labels": bool(case.labels.get("draft", True)),
           "seconds": round(time.monotonic() - started, 1), "calls": len(records),
           "model_seconds": round(sum(r.seconds for r in records), 1),
           "cost_usd": round(sum(r.cost_usd or 0 for r in records), 4) if any(r.cost_usd for r in records) else None,
           "input_tokens": sum(r.input_tokens or 0 for r in records),
           "output_tokens": sum(r.output_tokens or 0 for r in records),
           "retries": st.attempts.get(step, 0),
           # routing that asks the user is finished too: its ranking is the answer
           "done": (st.step in stop or (step == "route" and bool(st.options))) and not st.blocked,
           "error": (st.blocked or next((r.error for r in records if not r.ok), "")
                     or (last.text if last is not None and last.action == "say" and st.step not in stop else "")) or ""}
    row.update(METRICS[step](case, run_dir, st))
    # answers the validators sent back: every call but the first and the reviewer fix rounds (the state's
    # attempt counter restarts when reviewer findings go back to the model)
    if records:
        row["retries"] = max(0, len(records) - 1 - int(row.get("fix_rounds") or 0))
    return row


# --- metrics per step ----------------------------------------------------------------------------------

def _read(run_dir: Path, name: str):
    p = run_dir / name
    return json.loads(p.read_text()) if p.exists() else None


def _same(a: str, b: str) -> bool:
    wa, wb = a.casefold().split(), b.casefold().split()
    return bool(wa and wb) and difflib.SequenceMatcher(None, wa, wb, autojunk=False).ratio() >= 0.6


def _extract(case: Case, run: Path, st: RunState) -> dict:
    v = _read(run, "vacancy.json") or {}
    return {"must_have": len(v.get("must_have", [])), "hooks": len(v.get("hooks", []))}


def _route(case: Case, run: Path, st: RunState) -> dict:
    r = _read(run, "route.json") or {}
    expected = case.labels.get("expected_resume", [case.resume_id])
    choice = r.get("choice")
    if not expected:  # no base resume fits (a far vacancy): only the confidence tells something
        return {"choice": choice, "confidence": r.get("confidence"), "route_correct": None, "expected_in_top2": None}
    return {"choice": choice, "confidence": r.get("confidence"), "route_correct": choice in expected if choice else None,
            "expected_in_top2": any(x in expected for x in r.get("ranking", [])[:2]) if r else None}


def _analyze(case: Case, run: Path, st: RunState) -> dict:
    a = _read(run, "analysis.json") or {}
    must = [r for r in a.get("requirements", []) if r.get("kind") == "must"]
    gaps = [r["text"] for r in must if r.get("status") == "gap"]
    out = {"must": len(must), "gaps": len(gaps), "backed": sum(r.get("status") in ("covered", "in_facts") for r in must)}
    expected = case.labels.get("expected_gaps")
    if expected is not None and a:
        hit_pred = sum(any(_same(g, e) for e in expected) for g in gaps)
        hit_exp = sum(any(_same(e, g) for g in gaps) for e in expected)
        out["gap_precision"] = round(hit_pred / len(gaps), 2) if gaps else (1.0 if not expected else 0.0)
        out["gap_recall"] = round(hit_exp / len(expected), 2) if expected else 1.0
    return out


def _reviewed(status: str) -> bool | None:
    """Whether the second model reviewed the output: a failed or missing review ("none: timeout …") must not
    count as a review that found nothing. None: there was nothing to review (a plan with no edits)."""
    if status == "none: no edits":
        return None
    return bool(status) and not status.startswith("none")


def _tailor(case: Case, run: Path, st: RunState) -> dict:
    plan = _read(run, "plan.json") or {}
    dropped = _read(run, "dropped.json") or []
    raw = _read(run, "review.json") or {}
    verdicts = [v["verdict"] for v in (raw.get("review") or {}).get("verdicts", [])]
    status = raw.get("status", "")
    reviewed = _reviewed(status)
    counts = ({"supported": verdicts.count("supported"), "partial": verdicts.count("partial"),
               "unsupported": verdicts.count("unsupported")} if reviewed is not False
              else {"supported": None, "partial": None, "unsupported": None})
    return {"ops": len(plan.get("ops", [])), "dropped": len(dropped), "fix_rounds": st.review_round, **counts,
            "reviewed": reviewed, "reviewer": status}


def _letter(case: Case, run: Path, st: RunState) -> dict:
    r = _read(run, "letter_result.json") or {}
    if not r.get("ok"):
        return {"letter_ok": False}
    hook = r.get("hook") or {}
    status = r.get("reviewer") or ""
    reviewed = _reviewed(status)
    return {"letter_ok": True, "chars": r.get("count"), "hook": hook.get("strength") or "none",
            "flagged": len(r.get("flagged") or []) if reviewed else None, "fix_rounds": st.letter_round,
            "reviewed": reviewed, "reviewer": status}


METRICS = {"extract": _extract, "route": _route, "analyze": _analyze, "tailor": _tailor, "letter": _letter}


# --- matrix and summary --------------------------------------------------------------------------------

@dataclass
class Variant:
    step: str
    settings: AiSettings

    @property
    def label(self) -> str:
        return f"{self.settings.executor_for(self.step)}-{self.settings.model_for(self.step) or 'default'}"


def variants(steps: list[str], models: list[str], executor: str | None, base: AiSettings) -> list[Variant]:
    """One variant per step and model. `default` keeps the configured model of the step (the tool's own default
    when the executor is switched). Only the step under test runs, so the other steps' settings do not matter."""
    out = []
    for step in steps:
        if step not in EVAL_STEPS:
            raise EvalError(f"unknown step {step!r}; steps: {list(EVAL_STEPS)}")
        for model in models or ["default"]:
            s = base.model_copy(deep=True)
            switched = bool(executor) and executor != s.executor_for(step)
            if switched:
                s.executors = {**s.executors, step: executor}
            if model != "default":
                s.models = {**(s.models or {}), step: model}
            elif switched and s.models is not None:
                s.models = {k: v for k, v in s.models.items() if k != step}
            out.append(Variant(step, s))
    return out


def run_matrix(cases: list[Case], plan: list[Variant], repeat: int, base: Deps, out: Path, jobs: int = 1,
               call: Callable[..., CallRecord] = call_model, log: Callable[[str], None] = lambda m: None) -> list[dict]:
    out.mkdir(parents=True, exist_ok=True)
    tasks = [(v, c, k) for v in plan for c in cases for k in range(1, repeat + 1)
             if not (v.step == "route" and not c.has("route_resumes.json"))]
    for c in cases:
        if any(v.step == "route" for v in plan) and not c.has("route_resumes.json"):
            log(f"route {c.name}: skipped (the run had one resume or a fixed --resume: nothing to choose from)")

    def one(task) -> dict:
        v, c, k = task
        run_dir = out / "runs" / v.step / v.label / c.name / f"r{k}"
        if run_dir.exists():
            shutil.rmtree(run_dir)
        try:
            row = run_step(c, v.step, v.settings, base, run_dir, call)
        except Exception as exc:  # one broken case must not stop the matrix
            row = {"case": c.name, "class": c.cls, "step": v.step, "executor": v.settings.executor_for(v.step),
                   "model": v.settings.model_for(v.step) or "default", "done": False,
                   "error": f"{type(exc).__name__}: {exc}"}
        row["variant"], row["repeat"] = v.label, k
        log(f"{v.step} {v.label} {c.name} r{k}: {'ok' if row.get('done') else 'FAILED ' + row.get('error', '')[:80]}")
        return row

    with ThreadPoolExecutor(max_workers=max(1, jobs)) as pool:
        rows = list(pool.map(one, tasks))
    with (out / "results.jsonl").open("w") as f:
        for r in rows:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")
    return rows


def load_rows(results: Path) -> list[dict]:
    path = results / "results.jsonl" if results.is_dir() else results
    if not path.exists():
        raise EvalError(f"no results at {path}")
    return [json.loads(line) for line in path.read_text().splitlines() if line.strip()]


KEY_METRICS = {
    "extract": ["must_have", "hooks"],
    "route": ["route_correct", "expected_in_top2"],
    "analyze": ["gap_precision", "gap_recall", "gaps"],
    "tailor": ["ops", "dropped", "partial", "unsupported", "fix_rounds"],
    "letter": ["letter_ok", "chars", "flagged", "fix_rounds"],
}


def _mean(values: list) -> float | None:
    nums = [float(v) for v in values if v is not None and not isinstance(v, str)]
    return round(statistics.mean(nums), 2) if nums else None


def _spread(values: list) -> float | None:
    nums = [float(v) for v in values if v is not None and not isinstance(v, str)]
    return round(statistics.pstdev(nums), 2) if len(nums) > 1 else None


def aggregate(rows: list[dict]) -> dict[tuple[str, str], dict]:
    groups: dict[tuple[str, str], list[dict]] = {}
    for r in rows:
        groups.setdefault((r["step"], r["variant"]), []).append(r)
    out = {}
    for (step, variant), rs in sorted(groups.items()):
        agg = {"n": len(rs), "done": _mean([r.get("done") for r in rs]), "retries": _mean([r.get("retries") for r in rs]),
               "seconds": _mean([r.get("model_seconds") for r in rs]),
               "cost_usd": round(sum(r.get("cost_usd") or 0 for r in rs), 3) if any(r.get("cost_usd") for r in rs)
               else None}
        for m in KEY_METRICS.get(step, []):
            agg[m] = _mean([r.get(m) for r in rs])
            if m in ("partial", "unsupported", "gap_recall", "gap_precision", "flagged"):
                agg[m + "_sd"] = _spread([r.get(m) for r in rs])
        if step == "tailor" and any(r.get("judge") for r in rs):  # after `cvtailor eval judge`
            for m in ("judge_ops", "judge_harmful", "judge_plan"):
                agg[m] = _mean([r.get(m) for r in rs])
        if step in ("tailor", "letter"):  # reviewer verdicts are averaged over reviewed runs only
            agg["unreviewed"] = sum(r.get("reviewed") is False for r in rs)
        far = [r for r in rs if r.get("class") == "far"]
        if step == "tailor" and far:
            agg["far_unsupported"] = sum(r.get("unsupported") or 0 for r in far)
        if any(r.get("draft_labels") for r in rs) and step in ("route", "analyze"):
            agg["draft_labels"] = sum(bool(r.get("draft_labels")) for r in rs)
        out[(step, variant)] = agg
    return out


def summary_md(rows: list[dict], baseline: list[dict] | None = None) -> str:
    """One table per step: a row per model variant; with a baseline, the change of each metric in brackets."""
    agg = aggregate(rows)
    base = aggregate(baseline) if baseline else {}
    lines = ["# Eval summary", ""]
    cases = sorted({r["case"] for r in rows})
    lines += [f"Cases: {len(cases)}. Rows: {len(rows)}. Mean of repeats; `_sd` is the spread between runs.", ""]
    for step in EVAL_STEPS:
        keys = [k for k in agg if k[0] == step]
        if not keys:
            continue
        cols = list(dict.fromkeys(c for k in keys for c in agg[k]))
        lines += [f"## {step}", "", "| variant | " + " | ".join(cols) + " |", "|---" * (len(cols) + 1) + "|"]
        for k in keys:
            cells = []
            for c in cols:
                v = agg[k].get(c)
                b = base.get(k, {}).get(c)
                cell = "" if v is None else str(v)
                if b is not None and isinstance(v, (int, float)) and isinstance(b, (int, float)) and v != b:
                    cell += f" ({v - b:+.2f})"
                cells.append(cell)
            lines.append(f"| {k[1]} | " + " | ".join(cells) + " |")
        lines.append("")
    failed = [r for r in rows if not r.get("done")]
    if failed:
        lines += ["## Not finished", ""] + [f"- {r['step']} {r['variant']} {r['case']} r{r.get('repeat')}: "
                                            f"{r.get('error', '')[:160]}" for r in failed] + [""]
    unreviewed = [r for r in rows if r.get("done") and r.get("reviewed") is False]
    if unreviewed:
        lines += ["## Not reviewed (left out of the reviewer metrics)", ""] + [
            f"- {r['step']} {r['variant']} {r['case']} r{r.get('repeat')}: {r.get('reviewer', '')[:160]}"
            for r in unreviewed] + [""]
    drafts = sorted({r["case"] for r in rows if r.get("draft_labels")})
    if drafts:
        lines += [f"Labels still drafted from the run (check them): {', '.join(drafts)}.", ""]
    return "\n".join(lines)


def results_dir(root: Path) -> Path:
    return root / datetime.now().strftime("%Y-%m-%d_%H%M%S")


__all__ = ["AI_STEPS", "Case", "EvalError", "OfflineClient", "add_case", "aggregate", "load_case", "load_cases",
           "load_rows", "results_dir", "run_matrix", "run_step", "summary_md", "variants"]
