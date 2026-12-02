"""Eval judge for resume edits (v2 V8): how much a tailor plan helps the resume answer the vacancy.

The reviewer checks that edits are true; the judge grades whether they are useful. It is calibrated on deliberately
spoiled plans: one edit of a good plan is replaced by a vague, keyword-stuffed, off-target or unchanged text, or loses
its numbers, and a usable judge scores that edit low while it keeps scoring the rest as before.

    eval/results/<stamp>/runs/tailor/<variant>/<case>/r<k>/judge.json          `cvtailor eval judge`
    eval/results/<stamp>/judge-calibration.jsonl, judge-calibration-calls.jsonl, judge-calibration.md
                                                                                 `cvtailor eval calibrate-judge`
"""

from __future__ import annotations

import json
import random
import re
import statistics
import subprocess
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Callable

from cvtailor.parse import ParsedResume, parse_resume
from cvtailor.reviewer import PRESETS, USAGE_FIELDS, ReviewerSpec, _preset, run_json
from cvtailor.schemas import Judgment
from cvtailor.state import RunState

JUDGES = ("codex", "claude", "antigravity")
CORRUPTIONS = ("vague", "lost_specifics", "keyword_stuffing", "off_target", "no_change")
VAGUE = "Worked on testing tasks and collaborated with the team to improve product quality."
BAD_SCORE = 1  # a spoiled edit counts as caught when it scores at most this


def judge_spec(name: str = "codex", model: str | None = None) -> ReviewerSpec:
    if name not in JUDGES or name not in PRESETS:
        raise ValueError(f"judge must be one of {JUDGES}")
    return _preset(name, model)


def tailor_runs(results: Path) -> list[Path]:
    return sorted(p for p in results.glob("runs/tailor/*/*/r*") if (p / "plan.json").exists())


def load_run(run: Path) -> tuple[dict, list[dict], ParsedResume, dict]:
    """Vacancy, plan ops, the resume copy the plan was made for, and the analysis of a tailor run folder."""
    state = RunState.load(run)
    if (run / "resume_cfg.json").exists():
        cfg = json.loads((run / "resume_cfg.json").read_text())
    else:  # results made before resume_cfg.json
        cfg = {i["cfg"]["id"]: i["cfg"] for i in json.loads((run / "route_resumes.json").read_text())}.get(
            state.resume_id, {})
    editable = cfg.get("editable_companies", [])
    resume = parse_resume(json.loads((run / "copy.json").read_text()), editable)
    ops = json.loads((run / "plan.json").read_text()).get("ops", [])
    analysis = json.loads((run / "analysis.json").read_text()) if (run / "analysis.json").exists() else {}
    return json.loads((run / "vacancy.json").read_text()), ops, resume, analysis


def _text(resume: ParsedResume, block_id: str | None) -> str | None:
    try:
        return resume.get(block_id).text if block_id else None
    except KeyError:
        return None


def judge_pack(vacancy: dict, ops: list[dict], resume: ParsedResume) -> str:
    items = []
    for o in ops:
        before = _text(resume, o.get("block"))
        after = o.get("new_text")
        if o["op"] == "replace_skills" and before and ": " in before:
            after = before[: before.index(": ") + 2] + (o.get("new_value") or "")
        item = {"op": o["id"], "kind": o["op"], "block": o.get("block") or o.get("after"), "before": before,
                "after": after}
        if o["op"] == "insert_after":
            item.update(before=None, anchor=_text(resume, o.get("after")))
        items.append(item)
    head = {k: vacancy.get(k) for k in ("title", "must_have", "nice_to_have", "responsibilities")}
    return (f"# Vacancy\n\n```json\n{json.dumps(head, ensure_ascii=False, indent=1)}\n```\n\n"
            f"# Edits\n\n```json\n{json.dumps(items, ensure_ascii=False, indent=1)}\n```\n")


def run_judge(vacancy: dict, ops: list[dict], resume: ParsedResume, spec: ReviewerSpec, prompt: str, timeout_s: int,
              run: Callable = subprocess.run) -> tuple[Judgment | None, str, dict]:
    judgment, status, usage = run_json(spec, prompt, judge_pack(vacancy, ops, resume), Judgment, timeout_s, run)
    if judgment is not None:
        ids = {o["id"] for o in ops}
        judgment = judgment.model_copy(update={"ops": [j for j in judgment.ops if j.op in ids]})
    return judgment, status, usage


def usage_line(usages: list[dict]) -> str:
    """Calls and the tokens the judge tool reported for them."""
    line = f"Judge calls: {len(usages)}"
    reported = [u for u in usages if u.get("input_tokens") is not None]
    if not reported:
        return line + "; the tool reported no token use."
    total = {f: sum(u.get(f) or 0 for u in reported) for f in USAGE_FIELDS}
    line += (f"; tokens reported for {len(reported)}: input {total['input_tokens']:,} (cached "
             f"{total['cache_read_tokens']:,}), output {total['output_tokens']:,}; per call about "
             f"{total['input_tokens'] // len(reported):,} in and {total['output_tokens'] // len(reported):,} out")
    if total["cost_usd"]:
        line += f"; cost ${total['cost_usd']:.2f}"
    return line + "."


def metrics(judgment: Judgment | None) -> dict:
    if judgment is None or not judgment.ops:
        return {"judge_ops": None, "judge_harmful": None, "judge_plan": None if judgment is None else judgment.plan_score}
    scores = [j.score for j in judgment.ops]
    return {"judge_ops": round(statistics.mean(scores), 2), "judge_harmful": sum(s == 0 for s in scores),
            "judge_plan": judgment.plan_score}


# --- spoiled plans ---------------------------------------------------------------------------------------------

def _target(ops: list[dict], resume: ParsedResume, need_digit: bool = False) -> dict | None:
    cands = [o for o in ops if o["op"] == "replace" and o.get("new_text") and _text(resume, o.get("block"))
             and (o.get("block", "").startswith(("exp.", "summary")))]
    if need_digit:
        cands = [o for o in cands if re.search(r"\d", o["new_text"])]
    bullets = [o for o in cands if o["block"].startswith("exp.")]  # a bullet first: the summary is a different form
    return max(bullets or cands, key=lambda o: len(o["new_text"])) if cands else None


def _strip_numbers(text: str) -> str:
    t = re.sub(r"\bfrom\s+(about\s+)?[\d.,]+%?(\s+\w+)?\s+to\s+(under\s+|about\s+)?[\d.,]+%?(\s+(minutes|hours|"
               r"seconds|days|ms|percent))?", "significantly", text)
    t = re.sub(r"\b(about\s+|over\s+|under\s+)?\d[\d.,]*\+?%?\s*", "", t)
    return re.sub(r"\s{2,}", " ", t).replace(" ,", ",").replace(" .", ".").strip()


def spoil(kind: str, vacancy: dict, ops: list[dict], resume: ParsedResume, analysis: dict,
          rng: random.Random) -> tuple[list[dict], int] | None:
    """A copy of `ops` with one edit spoiled the `kind` way, and that edit's id; None if the plan has no edit for it."""
    target = _target(ops, resume, need_digit=kind == "lost_specifics")
    if target is None:
        return None
    before = _text(resume, target["block"]) or ""
    new = target["new_text"]
    if kind == "vague":
        new = VAGUE
    elif kind == "lost_specifics":
        new = _strip_numbers(new)
        if new == target["new_text"]:
            return None
    elif kind == "keyword_stuffing":
        words = [m.split("(")[0].strip(" .") for m in vacancy.get("must_have", [])][:5]
        new = new.rstrip(". ") + "; experienced in " + ", ".join(words) + "."
    elif kind == "off_target":
        if not target["block"].startswith("exp."):
            return None  # another bullet in place of the summary is a different form, not just another topic
        scores = {r.get("block_id"): r.get("score", 3) for r in analysis.get("relevance", [])}
        others = [b for b in resume.blocks if b.kind == "bullet" and b.id != target["block"]]
        if not others:
            return None
        low = min(scores.get(b.id, 3) for b in others)
        new = rng.choice([b for b in others if scores.get(b.id, 3) == low]).text
    elif kind == "no_change":
        new = before
    else:
        raise ValueError(f"unknown spoil kind {kind!r}")
    return [dict(o, new_text=new) if o is target else o for o in ops], target["id"]


# --- commands --------------------------------------------------------------------------------------------------

def judge_results(results: Path, spec: ReviewerSpec, prompt: str, timeout_s: int, jobs: int = 4,
                  run: Callable = subprocess.run, log: Callable[[str], None] = lambda m: None) -> dict[Path, dict]:
    """Judge every tailor run of an eval results folder; writes judge.json next to each plan."""
    def one(path: Path) -> tuple[Path, dict]:
        vacancy, ops, resume, _ = load_run(path)
        if not ops:
            return path, {"judge_ops": None, "judge_harmful": None, "judge_plan": None, "judge": "none: no edits",
                          "judge_usage": None}
        judgment, status, usage = run_judge(vacancy, ops, resume, spec, prompt, timeout_s, run)
        (path / "judge.json").write_text(json.dumps(
            {"status": status, "usage": usage, "judgment": judgment.model_dump() if judgment else None},
            ensure_ascii=False, indent=1))
        log(f"judge {path.parent.parent.name} {path.parent.name} {path.name}: {status}")
        return path, {**metrics(judgment), "judge": status, "judge_usage": usage}
    with ThreadPoolExecutor(max(1, jobs)) as ex:
        return dict(ex.map(one, tailor_runs(results)))


def calibrate(results: Path, spec: ReviewerSpec, prompt: str, timeout_s: int, jobs: int = 4,
              run: Callable = subprocess.run, log: Callable[[str], None] = lambda m: None,
              all_spoils: bool = False) -> tuple[list[dict], list[dict]]:
    """Judge each good plan and its spoiled copies: one row per spoiled edit (and per original edit), and one
    record per judge call. By default a plan gets one spoil, of the kind used least so far that fits it, so every
    kind is covered at about a fifth of the calls; `all_spoils` gives every plan every kind that fits."""
    tasks, used = [], dict.fromkeys(CORRUPTIONS, 0)
    for path in tailor_runs(results):
        vacancy, ops, resume, analysis = load_run(path)
        if not ops:
            continue
        rng = random.Random(f"{path.parent.name}/{path.name}")
        tasks.append((path, "original", ops, None, vacancy, resume))
        spoiled = {k: spoil(k, vacancy, ops, resume, analysis, rng) for k in CORRUPTIONS}
        fits = [k for k in CORRUPTIONS if spoiled[k]]
        if not all_spoils and fits:
            fits = [min(fits, key=lambda k: used[k])]  # min keeps the first of equals: CORRUPTIONS order
        for kind in fits:
            used[kind] += 1
            tasks.append((path, kind, spoiled[kind][0], spoiled[kind][1], vacancy, resume))

    def one(task):
        path, kind, ops, target, vacancy, resume = task
        judgment, status, usage = run_judge(vacancy, ops, resume, spec, prompt, timeout_s, run)
        log(f"calibrate {path.parent.name} {path.name} {kind}: {status}")
        return path, kind, target, judgment, status, usage

    with ThreadPoolExecutor(max(1, jobs)) as ex:
        done = list(ex.map(one, tasks))
    calls = [{"run": str(p), "kind": kind, "status": status, "usage": usage}
             for p, kind, _, _, status, usage in done]
    originals = {p: j for p, kind, _, j, _, _ in done if kind == "original"}
    rows = []
    for path, kind, target, judgment, status, _ in done:
        if kind == "original":
            if judgment is not None:
                rows += [{"run": str(path), "kind": "original", "op": j.op, "score": j.score, "issue": j.issue,
                          "comment": j.comment} for j in judgment.ops]
            continue
        got = next((j for j in judgment.ops if j.op == target), None) if judgment else None
        base = next((j for j in originals[path].ops if j.op == target), None) if originals.get(path) else None
        rows.append({"run": str(path), "kind": kind, "op": target, "status": status,
                     "score": got.score if got else None, "issue": got.issue if got else None,
                     "comment": got.comment if got else None,
                     "original_score": base.score if base else None})
    return rows, calls


def calibration_md(rows: list[dict], calls: list[dict] | None = None) -> str:
    lines = ["# Judge calibration", "",
             f"A spoiled edit is caught when it scores at most {BAD_SCORE}; `lower` means below the same edit's score "
             "in the original plan; `issue` is how often the judge named the spoil kind.", "",
             "| kind | n | caught | lower | issue named | mean score |", "|---|---|---|---|---|---|"]
    for kind in CORRUPTIONS:
        rs = [r for r in rows if r["kind"] == kind and r.get("score") is not None]
        if not rs:
            continue
        pairs = [r for r in rs if r.get("original_score") is not None]
        lines.append(f"| {kind} | {len(rs)} | {sum(r['score'] <= BAD_SCORE for r in rs) / len(rs):.2f} | "
                     + (f"{sum(r['score'] < r['original_score'] for r in pairs) / len(pairs):.2f}" if pairs else "")
                     + f" | {sum(r['issue'] == kind for r in rs) / len(rs):.2f} | "
                     f"{statistics.mean(r['score'] for r in rs):.2f} |")
    orig = [r for r in rows if r["kind"] == "original"]
    if orig:
        lines += ["", f"Original edits: {len(orig)}, mean score {statistics.mean(r['score'] for r in orig):.2f}, "
                      f"false alarms (score 0) {sum(r['score'] == 0 for r in orig) / len(orig):.2f}."]
    failed = [r for r in rows if r["kind"] != "original" and r.get("score") is None]
    if failed:
        lines += ["", f"Not judged: {len(failed)} spoiled plans (" + "; ".join(sorted({r.get('status', '')[:60]
                                                                                       for r in failed})) + ")."]
    if calls:
        lines += ["", usage_line([c["usage"] for c in calls])]
    return "\n".join(lines) + "\n"
