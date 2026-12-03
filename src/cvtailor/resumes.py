"""Base resumes in resumes.yaml: layout check and adding a resume from its link (v2 V9)."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path

import yaml

from cvtailor.models import ParsedResume, ParseError
from cvtailor.naming import slug
from cvtailor.parse import parse_resume

BULLET_CHARS = ("-", "•", "*", "–", "—", "·")
# What each parser error means in Google Docs terms; matched by the start of the message.
HINTS = (
    ("document has pending suggestions", "accept or reject every suggestion (Tools > Review suggested edits)"),
    ("more than one TITLE", "keep one paragraph in the Title style (your name); set the others to Normal text"),
    ("more than one SUBTITLE", "keep one paragraph in the Subtitle style (your headline); set the others to "
                               "Normal text"),
    ("SUMMARY must have exactly one paragraph", "write the SUMMARY as one paragraph"),
    ("TECHNICAL SKILLS line without", "write each skills line as 'Category: skill, skill, skill'"),
    ("missing section", "add the section as a Heading 1 named exactly SUMMARY, TECHNICAL SKILLS or EXPERIENCE "
                        "(Format > Paragraph styles > Heading 1)"),
)


@dataclass
class Layout:
    problems: list[str] = field(default_factory=list)  # the resume cannot be used
    warnings: list[str] = field(default_factory=list)  # it can, but some of it will not be edited
    summary: str = ""
    parsed: ParsedResume | None = None


def doc_id_from(link: str) -> str | None:
    """The document id from a Google Docs link (…/document/d/<id>/edit) or a bare id; None if there is none."""
    link = link.strip()
    m = re.search(r"/document/(?:u/\d+/)?d/([\w-]+)", link) or re.fullmatch(r"([\w-]{20,})", link)
    return m.group(1) if m else None


def check_layout(doc: dict, editable_companies: list[str] | dict[str, int] | None = None) -> Layout:
    """Parse the resume and say, in Google Docs terms, what keeps it from being edited."""
    try:
        parsed = parse_resume(doc, editable_companies or [])
    except ParseError as exc:
        hint = next((h for start, h in HINTS if str(exc).startswith(start)), "")
        return Layout(problems=[f"{exc}" + (f" -> {hint}" if hint else "")])
    out = Layout(parsed=parsed)
    exp = [b for b in parsed.blocks if b.id.startswith("exp.")]
    companies = list(dict.fromkeys(b.company for b in exp if b.company))
    roles = list(dict.fromkeys((b.company, b.role) for b in exp if b.role))
    bullets = [b for b in exp if b.kind == "bullet"]
    if not companies:
        out.warnings.append("EXPERIENCE has no companies -> make each company line a Heading 2")
    for c in companies:
        if not any(rc == c for rc, _ in roles):
            out.warnings.append(f"company {c!r} has no roles -> make each role line under it a Heading 3")
    typed = [b.text for b in exp if b.kind != "bullet" and b.text.lstrip().startswith(BULLET_CHARS)]
    if typed:
        out.warnings.append(f"{len(typed)} lines look like bullets but are not a list, first: {typed[0][:60]!r} "
                            "-> select them and use Format > Bullets & numbering")
    elif roles and not bullets:
        out.warnings.append("no bulleted lists under the roles -> put the achievements in a bulleted list")
    if not any(b.kind == "title" for b in parsed.blocks):
        out.warnings.append("no Subtitle paragraph: the headline under your name is not edited")
    out.summary = f"{len(companies)} companies, {len(roles)} roles, {len(bullets)} bullets"
    return out


def headline(parsed: ParsedResume | None) -> str:
    """The Subtitle text (the headline under the name), or ''."""
    return next((b.text.strip() for b in (parsed.blocks if parsed else []) if b.kind == "title"), "")


def _placeholder(entry: dict) -> bool:
    return str(entry.get("doc_id", "")).startswith("<")


def read_entries(path: Path) -> list[dict]:
    return (yaml.safe_load(path.read_text()) or []) if path.exists() else []


def add_entry(path: Path, entry: dict, backup) -> str:
    """Append one resume to resumes.yaml, keeping the file's comments. A file with only the example's
    placeholders is replaced. `backup(path)` saves the old file first. Says what it did."""
    block = yaml.safe_dump([entry], allow_unicode=True, sort_keys=False)
    entries = read_entries(path)
    if not path.exists():
        path.write_text("# Base resumes: one entry per resume. Add more with `cvtailor resumes add <link>`.\n\n"
                        + block)
        return "created resumes.yaml"
    saved = backup(path).name
    if entries and all(_placeholder(e) for e in entries):
        path.write_text("# Base resumes: one entry per resume. Add more with `cvtailor resumes add <link>`.\n\n"
                        + block)
        return f"replaced the example entries in resumes.yaml; the old file is {saved}"
    text = path.read_text()
    path.write_text(text + ("" if text.endswith("\n") else "\n") + "\n" + block)
    return f"added to resumes.yaml; the old file is {saved}"


def new_entry(doc_id: str, parsed: ParsedResume | None, label: str | None, resume_id: str | None,
              focus: str | None) -> dict:
    head = headline(parsed)
    label = (label or head.split("|")[0]).strip()
    if not label:
        raise ValueError("the document has no Subtitle to name the resume by: pass --label, e.g. --label 'Senior SDET'")
    return {"id": resume_id or slug(label), "label": label, "doc_id": doc_id,
            "target_role": (focus or head or label).strip()}
