"""Reviewing facts.json from the command line: stats, a compact listing per role, and verify / reject / edit (v2 V9).

Changes work on the file's own JSON, so fields outside the schema (`employer_description`, `education`) stay as
they are. Every change is checked with the schema and `check_facts` before it is written.
"""

from __future__ import annotations

import json
from collections import Counter
from datetime import datetime
from pathlib import Path

from cvtailor.facts import FactsError, check_facts, load_facts


class EditError(ValueError):
    pass


def read(path: Path) -> dict:
    return json.loads(path.read_text())


def write(path: Path, data: dict) -> str | None:
    """Validate and write; returns the backup's name when one was made. The first change of a day saves the file as
    <name>.bak-<date>, so a review session can be undone without a copy per command."""
    load_facts(data)  # raises FactsError on a schema problem, before anything is written
    copy = path.with_name(f"{path.name}.bak-{datetime.now():%Y%m%d}")
    made = None
    if not copy.exists():
        copy.write_bytes(path.read_bytes())
        made = copy.name
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n")
    return made


def _ids(data: dict, ids: list[str]) -> None:
    known = {f["id"] for f in data["facts"]}
    unknown = [i for i in ids if i not in known]
    if unknown:
        raise EditError(f"unknown fact ids: {', '.join(unknown)}")


def verify(data: dict, ids: list[str], value: bool = True) -> int:
    _ids(data, ids)
    changed = 0
    for f in data["facts"]:
        if f["id"] in ids and f.get("verified") is not value:
            f["verified"] = value
            changed += 1
    return changed


def reject(data: dict, ids: list[str]) -> list[str]:
    """Delete the facts and their evidence links. A skill whose only evidence was deleted goes too (it would have
    nothing to back it); returns those skill names."""
    _ids(data, ids)
    gone = set(ids)
    data["facts"] = [f for f in data["facts"] if f["id"] not in gone]
    dropped = []
    kept = []
    for s in data.get("skills", []):
        had = bool(s.get("evidence"))
        s["evidence"] = [e for e in s.get("evidence", []) if e not in gone]
        if had and not s["evidence"] and not s.get("basic"):
            dropped.append(s["name"])
        else:
            kept.append(s)
    data["skills"] = kept
    if dropped:  # a fact may still list a dropped skill
        for f in data["facts"]:
            f["skills"] = [x for x in f.get("skills", []) if x not in dropped]
    return dropped


def edit_claim(data: dict, fact_id: str, claim: str) -> None:
    """Replace the claim. Refused when the new text has a number the fact's metrics do not hold."""
    _ids(data, [fact_id])
    claim = claim.strip()
    if not claim:
        raise EditError("the claim is empty")
    fact = next(f for f in data["facts"] if f["id"] == fact_id)
    old = fact["claim"]
    fact["claim"] = claim
    problems = [p for p in check_facts(load_facts(data), None).problems if p.startswith(f"{fact_id}: number")]
    if problems:
        fact["claim"] = old
        raise EditError(f"{problems[0]}: keep the numbers of the old claim, or add the metric to the fact by hand")


def stats(data: dict) -> list[str]:
    facts = data["facts"]
    total, done = Counter(f["role_id"] for f in facts), Counter(f["role_id"] for f in facts if f.get("verified"))
    lines = [f"{sum(done.values())} of {len(facts)} facts verified, {len(data.get('skills', []))} skills"]
    for r in data["roles"]:
        n = total.get(r["id"], 0)
        lines.append(f"  {r['id']:<36} {done.get(r['id'], 0):>3} of {n:<3} verified"
                     + ("" if n and done.get(r["id"], 0) == n else "  <- to review" if n else "  (no facts)"))
    return lines


def review(data: dict, role: str | None = None, unverified: bool = False) -> list[str]:
    """Facts grouped by role, one line each: id, mark, type, claim, metrics, where a resume already says it."""
    roles = data["roles"]
    if role:
        roles = [r for r in roles if r["id"] == role]
        if not roles:
            raise EditError(f"unknown role {role!r}; roles: {', '.join(r['id'] for r in data['roles'])}")
    lines = []
    for r in roles:
        facts = [f for f in data["facts"] if f["role_id"] == r["id"] and not (unverified and f.get("verified"))]
        if not facts:
            continue
        dates = f"{r.get('start') or '?'} - {r.get('end') or 'now'}"
        lines.append(f"## {r['id']}: {r.get('title', '')}, {r.get('employer', '')} ({dates})")
        for f in facts:
            mark = "ok" if f.get("verified") else "--"
            used = ", ".join(u["resume_id"] for u in f.get("used_in", [])) or "no resume"
            metrics = "; ".join(f"{m['value']} = {m['meaning']}" for m in f.get("metrics", []))
            lines.append(f"{f['id']} [{mark}] {f['type']}: {f['claim']}")
            details = [f"in: {used}"] + ([f"metrics: {metrics}"] if metrics else []) + \
                      ([f"note: {f['notes']}"] if f.get("notes") else [])
            lines.append("    " + " | ".join(details))
    return lines or ["nothing to show" + (" (all verified)" if unverified else "")]


__all__ = ["EditError", "FactsError", "edit_claim", "read", "reject", "review", "stats", "verify", "write"]
