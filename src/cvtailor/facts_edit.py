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


def edit_claim(data: dict, fact_id: str, claim: str) -> list[str]:
    """Replace the claim; returns warnings, such as a number the fact's metrics do not hold (edits cannot use it)."""
    _ids(data, [fact_id])
    claim = claim.strip()
    if not claim:
        raise EditError("the claim is empty")
    fact = next(f for f in data["facts"] if f["id"] == fact_id)
    fact["claim"] = claim
    return [w for w in check_facts(load_facts(data), None).warnings if w.startswith(f"{fact_id}: number")]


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


# --- links, metrics and skills: what `facts check` warns about, fixed without editing JSON by hand ------------

LINK_MIN_SHARE = 0.8  # an approximate quote must share this much of its text with one paragraph


def find_paragraph(blocks, quote: str) -> str:
    """The exact text a quote stands for: the quote itself when a paragraph holds it (typography aside), otherwise
    the paragraph it matches best. Refused when no paragraph matches clearly, so a link never lands on a neighbour."""
    from difflib import SequenceMatcher

    from cvtailor.facts import quote_found
    quote = quote.strip()
    if not quote:
        raise EditError("the quote is empty")
    exact = [b.text for b in blocks if quote_found(quote, b.text)]
    if exact:
        return quote if any(quote in t for t in exact) else exact[0]
    words = _words(quote)
    if not words:
        raise EditError("the quote has no words")
    scored = []
    for b in blocks:  # by words in order: letters scattered over a long paragraph would match anything
        m = SequenceMatcher(None, words, _words(b.text), autojunk=False)
        scored.append((sum(x.size for x in m.get_matching_blocks()) / len(words), b.text))
    scored.sort(key=lambda s: -s[0])
    best = scored[0] if scored else (0.0, "")
    runner_up = scored[1][0] if len(scored) > 1 else 0.0
    if best[0] < LINK_MIN_SHARE or best[0] - runner_up < 0.1:
        near = "; ".join(repr(t[:70]) for _, t in scored[:2])
        raise EditError(f"no paragraph matches the quote clearly; the closest: {near}")
    return best[1]


def _words(text: str) -> list[str]:
    import re
    return re.findall(r"\w+%?", text.casefold())


def link(data: dict, fact_id: str, resume_id: str, quote: str) -> bool:
    """Add a used_in link (`quote` is already the exact text); False when the fact already has it."""
    _ids(data, [fact_id])
    fact = next(f for f in data["facts"] if f["id"] == fact_id)
    entry = {"resume_id": resume_id, "quote": quote}
    if entry in fact.setdefault("used_in", []):
        return False
    fact["used_in"].append(entry)
    return True


def unlink(data: dict, fact_id: str, resume_id: str, quote: str | None = None) -> int:
    """Remove the fact's links to a resume (only the one with this quote, when given); returns how many."""
    _ids(data, [fact_id])
    fact = next(f for f in data["facts"] if f["id"] == fact_id)
    keep = [u for u in fact.get("used_in", [])
            if u["resume_id"] != resume_id or (quote is not None and u["quote"] != quote)]
    gone = len(fact.get("used_in", [])) - len(keep)
    if not gone:
        raise EditError(f"{fact_id} has no such link to {resume_id}")
    fact["used_in"] = keep
    return gone


def add_metric(data: dict, fact_id: str, value: str, meaning: str) -> None:
    """Add a metric whose numbers the fact already states, in its claim or one of its quotes."""
    from cvtailor.facts import numbers_in
    _ids(data, [fact_id])
    fact = next(f for f in data["facts"] if f["id"] == fact_id)
    value, meaning = value.strip(), meaning.strip()
    if not value or not meaning:
        raise EditError("a metric needs a value and its meaning")
    nums = numbers_in(value)
    if not nums:
        raise EditError(f"{value!r} has no number: a metric is a number with its unit")
    stated = " ".join([fact["claim"], *(u["quote"] for u in fact.get("used_in", []))])
    from cvtailor.numbers import num_key, number_tokens, same_numbers
    said = same_numbers(number_tokens(stated))
    missing = [n for n in nums if num_key(n) not in said]
    if missing:
        raise EditError(f"{', '.join(missing)} is not in the claim or the quotes of {fact_id}: "
                        f"put it in the claim first (cvtailor facts edit {fact_id} --claim '…')")
    if any(m["value"] == value for m in fact.get("metrics", [])):
        raise EditError(f"{fact_id} already has the metric {value!r}")
    fact.setdefault("metrics", []).append({"value": value, "meaning": meaning})


def remove_metric(data: dict, fact_id: str, value: str) -> None:
    _ids(data, [fact_id])
    fact = next(f for f in data["facts"] if f["id"] == fact_id)
    keep = [m for m in fact.get("metrics", []) if m["value"] != value]
    if len(keep) == len(fact.get("metrics", [])):
        raise EditError(f"{fact_id} has no metric {value!r}; it has: "
                        f"{', '.join(repr(m['value']) for m in fact.get('metrics', [])) or 'none'}")
    fact["metrics"] = keep


def set_skill(data: dict, name: str, basic: bool | None = None, evidence: list[str] = (), remove: bool = False) -> str:
    """Change one skill: mark it basic (or not), add evidence facts, or remove it (and its mentions in facts)."""
    skill = next((s for s in data["skills"] if name.casefold() in
                  {n.casefold() for n in (s["name"], *s.get("aliases", []))}), None)
    if skill is None:
        raise EditError(f"no skill {name!r} in facts.json")
    if remove:
        data["skills"] = [s for s in data["skills"] if s is not skill]
        for f in data["facts"]:
            f["skills"] = [s for s in f.get("skills", []) if s != skill["name"]]
        return f"removed skill {skill['name']!r}"
    said = []
    if basic is not None:
        skill["basic"] = basic
        said.append("marked basic" if basic else "no longer basic")
    if evidence:
        _ids(data, list(evidence))
        new = [e for e in evidence if e not in skill.setdefault("evidence", [])]
        skill["evidence"] += new
        for f in data["facts"]:
            if f["id"] in new and skill["name"] not in f.setdefault("skills", []):
                f["skills"].append(skill["name"])
        said.append(f"evidence {', '.join(evidence)}")
    if not said:
        raise EditError("say what to change: --basic, --not-basic, --evidence or --remove")
    return f"skill {skill['name']!r}: " + ", ".join(said)
