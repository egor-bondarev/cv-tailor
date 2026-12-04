"""Private candidate profile for cover letters: contacts, motivation, relocation (v2 V6).

Contacts stay local: Python puts them in the letter header, they never go to a model.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

import yaml
from pydantic import BaseModel, ConfigDict, ValidationError, field_validator

from cvtailor.config import ConfigError

_ID = re.compile(r"^[a-z0-9][a-z0-9-]*$")


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Contacts(_Strict):
    name: str = ""
    email: str = ""
    phone: str = ""
    linkedin: str = ""


class Motivation(_Strict):
    id: str
    text: str

    @field_validator("id")
    @classmethod
    def _id(cls, v: str) -> str:
        if not _ID.match(v):
            raise ValueError("use lowercase letters, digits and hyphens")
        return v


class Relocation(_Strict):
    base: str
    text: str = "open to relocation"


class Profile(_Strict):
    contacts: Contacts = Contacts()
    motivation: list[Motivation] = []
    relocation: Relocation | None = None

    @field_validator("motivation")
    @classmethod
    def _unique(cls, items: list[Motivation]) -> list[Motivation]:
        seen = [m.id for m in items]
        dup = sorted({i for i in seen if seen.count(i) > 1})
        if dup:
            raise ValueError(f"duplicate motivation ids: {dup}")
        return items

    @property
    def motivation_ids(self) -> set[str]:
        return {m.id for m in self.motivation}

    def header(self) -> str:
        c = self.contacts
        details = " | ".join(x.strip() for x in (c.email, c.phone, c.linkedin) if x.strip())
        return "\n".join(x for x in (c.name.strip(), details) if x)


def load_profile(path: Path) -> Profile | None:
    """None when the file does not exist: the letter is then written from the vacancy and the facts only."""
    if not path.exists():
        return None
    try:
        return Profile.model_validate(yaml.safe_load(path.read_text()) or {})
    except ValidationError as exc:
        err = exc.errors()[0]
        raise ConfigError(f"{path.name}: {'.'.join(map(str, err['loc']))}: {err['msg']}") from None
    except yaml.YAMLError as exc:
        raise ConfigError(f"{path.name}: not valid YAML ({exc})") from None


# --- editing from the command line (v2 V9) -----------------------------------------------------------------------

def init_text(example: str) -> str:
    """profile.yaml for a new user: the example's comments, with its sample contacts, motivation and relocation
    taken out, so a letter is never signed with the example's name."""
    text = re.sub(r'(?m)^(  (?:name|email|phone|linkedin):).*$', r'\1 ""', example)
    text = re.sub(r"(?m)\A# Copy to profile\.yaml \(git-ignored\) and fill in\.", "# Your profile (git-ignored).", text)
    text = _replace_block(text, "motivation", "motivation: []\n")
    lines = _block_span(text, "relocation")
    if lines:
        start, end = lines
        rows = text.splitlines(keepends=True)
        text = "".join(rows[:start] + ["# " + r if r.strip() else r for r in rows[start:end]] + rows[end:])
    return text


def _block_span(text: str, key: str) -> tuple[int, int] | None:
    """Line range of a top-level key and its indented body (up to the next line at column 0 that is not blank)."""
    rows = text.splitlines(keepends=True)
    start = next((i for i, r in enumerate(rows) if re.match(rf"{key}\s*:", r)), None)
    if start is None:
        return None
    end = start + 1
    while end < len(rows) and (not rows[end].strip() or rows[end][0] in " \t"):
        end += 1
    while end > start + 1 and not rows[end - 1].strip():  # trailing blank lines belong to what follows
        end -= 1
    return start, end


def _replace_block(text: str, key: str, block: str) -> str:
    span = _block_span(text, key)
    rows = text.splitlines(keepends=True)
    if span is None:
        return text + ("" if not text or text.endswith("\n") else "\n") + block
    return "".join(rows[:span[0]] + [block] + rows[span[1]:])


def _render_motivation(items: list[dict]) -> str:
    if not items:
        return "motivation: []\n"
    return "motivation:\n" + "".join(
        f"  - id: {m['id']}\n    text: {json.dumps(m['text'], ensure_ascii=False)}\n" for m in items)


def set_motivation(text: str, items: list[dict]) -> str:
    """The file with its motivation list replaced; everything else, comments included, stays. Validated."""
    new = _replace_block(text, "motivation", _render_motivation(items))
    try:
        Profile.model_validate(yaml.safe_load(new) or {})
    except ValidationError as exc:
        err = exc.errors()[0]
        raise ConfigError(f"{'.'.join(map(str, err['loc']))}: {err['msg']}") from None
    return new


def set_name(text: str, name: str) -> str:
    """The file with `contacts.name` set; every other line, comments included, stays. Validated."""
    name = re.sub(r"\s+", " ", name).strip()
    if not name:
        raise ConfigError("the name is empty")
    line = f"  name: {json.dumps(name, ensure_ascii=False)}\n"
    span = _block_span(text, "contacts")
    rows = text.splitlines(keepends=True)
    if span is None:
        new = text + ("" if not text or text.endswith("\n") else "\n") + "contacts:\n" + line
    elif rows[span[0]].split(":", 1)[1].split("#")[0].strip():
        raise ConfigError("contacts is written on one line; write the name in the file by hand")
    else:
        at = next((i for i in range(span[0] + 1, span[1]) if re.match(r"\s+name\s*:", rows[i])), None)
        if at is None:
            rows.insert(span[0] + 1, line)
        else:
            rows[at] = line
        new = "".join(rows)
    try:
        Profile.model_validate(yaml.safe_load(new) or {})
    except ValidationError as exc:
        err = exc.errors()[0]
        raise ConfigError(f"{'.'.join(map(str, err['loc']))}: {err['msg']}") from None
    return new


def motivation_id(text: str) -> str:
    """An id from the first words of the text: `platform-for-engineers`."""
    words = re.findall(r"[a-z0-9]+", text.lower())
    return "-".join(words[:4]) or "item"
