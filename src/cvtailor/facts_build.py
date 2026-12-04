"""Draft facts.json with a model from the connected resumes and, optionally, a master CV file (v2 V9).

The prompt is the one people paste by hand (prompts/build_facts.md), with the output narrowed to one JSON object.
The answer is a draft: every fact is unverified, and links the program can check are cleaned before writing
(quotes that are not in the resume, skills missing from the skills list, evidence ids that are not facts). Claims
are never changed: what the check still finds goes to the report for the person to fix.
"""

from __future__ import annotations

import subprocess
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

from cvtailor.config import Config
from cvtailor.executors import SYSTEM_PROMPT
from cvtailor.facts import FactsFile, check_facts, load_facts, quote_found
from cvtailor.models import ParsedResume
from cvtailor.reviewer import ReviewerSpec, run_json

PROMPT_START = "## Prompt (copy from here)"
STEP = "tailor"  # facts are built by the model that writes the edits: the strongest one in the config
SCRIPTED = """
### Output in this run
You are called by a program, not a person: answer with exactly one JSON object and nothing else. It is the
`facts.json` content described above, written compactly (no indentation), with one more top-level key, `report`:
the `facts_report.md` text as a string. Every fact has `"verified": false`. The inputs are in the message below:
`MASTER_CV` (may be absent: then the resumes are the only source) and each resume under its `resume_id`.
"""


@dataclass
class Built:
    data: dict | None = None  # the facts.json content, cleaned
    report: str = ""
    status: str = ""
    usage: dict = field(default_factory=dict)
    cleaned: list[str] = field(default_factory=list)  # what the cleaning removed
    problems: list[str] = field(default_factory=list)  # what is left for the person
    warnings: list[str] = field(default_factory=list)  # what edits cannot use until the person backs it


def prompt(repo: Path) -> str:
    text = (repo / "prompts" / "build_facts.md").read_text()
    return text[text.index(PROMPT_START) + len(PROMPT_START):].strip() + "\n" + SCRIPTED


def resume_text(parsed: ParsedResume) -> str:
    """The resume as the block texts in order: quotes taken from it are substrings of a block."""
    return "\n".join(b.text for b in parsed.blocks)


def read_extra(path: Path) -> str:
    if path.suffix.lower() == ".pdf":
        from cvtailor.layout import pdf_pages
        return "\n".join(pdf_pages(path.read_bytes()))
    return path.read_text()


def pack(resumes: dict[str, ParsedResume], master: str | None) -> str:
    parts = ["## MASTER_CV\n\n" + (master.strip() if master else "(none: use the resumes as the only source)")]
    for rid, parsed in resumes.items():
        parts.append(f"## RESUME resume_id={rid}\n\n{resume_text(parsed)}")
    return "\n\n".join(parts)


def clean(data: dict, resumes: dict[str, ParsedResume]) -> list[str]:
    """Remove links the program can disprove; never touch a claim. Returns what was removed."""
    out = []
    texts = {rid: [b.text for b in p.blocks] for rid, p in resumes.items()}
    skill_names = {s["name"] for s in data.get("skills", [])} | {a for s in data.get("skills", [])
                                                                 for a in s.get("aliases", [])}
    for f in data.get("facts", []):
        f["verified"] = False
        kept = [u for u in f.get("used_in", [])
                if any(quote_found(u.get("quote", ""), t) for t in texts.get(u.get("resume_id"), []))]
        if len(kept) < len(f.get("used_in", [])):
            out.append(f"{f['id']}: {len(f['used_in']) - len(kept)} quotes not found in the resume")
            f["used_in"] = kept
        unknown = [s for s in f.get("skills", []) if s not in skill_names]
        if unknown:
            out.append(f"{f['id']}: skills not in the skills list: {', '.join(unknown)}")
            f["skills"] = [s for s in f["skills"] if s in skill_names]
    ids = {f["id"] for f in data.get("facts", [])}
    for s in data.get("skills", []):
        bad = [e for e in s.get("evidence", []) if e not in ids]
        if bad:
            out.append(f"skill {s['name']!r}: evidence that is not a fact: {', '.join(bad)}")
            s["evidence"] = [e for e in s["evidence"] if e in ids]
    return out


def executor(cfg: Config) -> tuple[ReviewerSpec, str]:
    """The tool and model of the writing step, and the system prompt when the command does not set it itself."""
    ai = cfg.ai
    spec = ReviewerSpec(ai.executor_for(STEP), ai.command_for(STEP), ai.output_kind(STEP))
    return spec, "" if ai.passes_system_prompt(STEP) else SYSTEM_PROMPT + "\n\n"


def build(repo: Path, cfg: Config, resumes: dict[str, ParsedResume], master: str | None, timeout_s: int,
          run: Callable = subprocess.run) -> Built:
    spec, system = executor(cfg)
    obj, status, usage = run_json(spec, system + prompt(repo), pack(resumes, master), FactsFile, timeout_s, run)
    built = Built(status=status, usage=usage)
    if obj is None:
        return built
    data = obj.model_dump()
    built.report = str(data.pop("report", "") or "")
    built.cleaned = clean(data, resumes)
    report = check_facts(load_facts(data), resumes)
    built.problems = report.problems
    built.warnings = [w for w in report.warnings if "facts not verified" not in w]  # a fresh draft: all are
    built.data = data
    return built
